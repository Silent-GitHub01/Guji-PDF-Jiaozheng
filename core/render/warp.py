"""单次仿射渲染：预览与导出共用同一条画布管线。

- ``render_canvas`` 输出未裁切的画布 + 裁切矩形，供预览叠加遮罩；
- ``render_export`` 在画布上按矩形切片（不重采样），保证所见即所得；
- 手动角、自动角（或重构角）在进入本模块前已合成为一个 ``total_angle``，
  全流程只做一次 ``warpAffine``。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import cv2
import numpy as np

from core.geometry.canvas import expanded_size
from core.geometry.crop_guard import content_warning, intersect, margin_rect
from core.geometry.matrix import (bbox_after, plan_matrix, scale_matrix,
                                  translate_matrix)
from core.models import DeskewPlan, PageAnalysis, Rect, RenderResult
from core.render.fill import blend_fill


@dataclass
class RenderContext:
    paper_bgr: tuple[int, int, int] = (245, 240, 228)
    paper_sigma: float = 2.0
    content_bbox: tuple[float, float, float, float] | None = None
    seed: int = 0
    paper_mask: object | None = None
    paper_mask_scale: float = 1.0


@dataclass
class CanvasRender:
    image: np.ndarray
    canvas_matrix: np.ndarray           # 源图 -> 未裁切画布（全分辨率）
    canvas_size: tuple[int, int]        # 全分辨率画布尺寸
    crop_rect: Rect                     # 画布坐标，导出范围
    scale: float
    warnings: tuple[str, ...] = ()
    content_bbox_canvas: tuple[float, float, float, float] | None = None


def context_from_analysis(analysis: PageAnalysis) -> RenderContext:
    # 纸纹种子只由页面自身特征决定（与文件路径、批次顺序、时间无关），
    # 保证同一页重复导出逐字节一致（AC-11 / 验收 D-13）。
    token = f"{analysis.paper_bgr}|{analysis.paper_sigma:.6f}".encode("utf-8")
    seed = int.from_bytes(hashlib.sha1(token).digest()[:8], "big")
    return RenderContext(
        paper_bgr=analysis.paper_bgr,
        paper_sigma=analysis.paper_sigma,
        content_bbox=analysis.content_bbox,
        seed=seed,
        paper_mask=analysis.paper_mask,
        paper_mask_scale=analysis.paper_mask_scale,
    )


def _tighten_reconstruction(m: np.ndarray, out_size: tuple[int, int],
                            plan: DeskewPlan, bbox_src: tuple[float, float, float, float]
                            ) -> tuple[np.ndarray, tuple[int, int], list[str]]:
    warnings: list[str] = []
    bx, by, bw, bh = bbox_src
    x, y, w, h = bbox_after(m, bx, by, bw, bh)
    pad = 1.0
    x0, y0 = x - pad, y - pad
    x1, y1 = x + w + pad, y + h + pad
    margin = max(0.0, min(0.05, plan.reconstruct_margin))
    if margin > 0:
        mx = (x1 - x0) * margin
        my = (y1 - y0) * margin
        x0, y0, x1, y1 = x0 - mx, y0 - my, x1 + mx, y1 + my
    new_w = max(1, int(np.ceil(x1 - x0)))
    new_h = max(1, int(np.ceil(y1 - y0)))
    t = translate_matrix(-x0, -y0)
    m_new = t @ m
    # 全分辨率下限保护：紧贴后仍需容纳内容框（四舍五入最多 1px）
    if new_w < 8 or new_h < 8:
        warnings.append("重构画布过小，已回退为普通矫正。")
        return m, out_size, warnings
    return m_new, (new_w, new_h), warnings


def canvas_geometry(width: int, height: int, plan: DeskewPlan,
                    content_bbox: tuple[float, float, float, float] | None
                    ) -> tuple[np.ndarray, tuple[int, int], list[str]]:
    """规划画布几何（不渲染像素），供预览、导出与框选迁移共用。"""
    angle = plan.total_angle_deg
    m = plan_matrix(width, height, angle)
    out_w, out_h = expanded_size(width, height, angle)
    warnings: list[str] = []
    if plan.reconstruction and not plan.reconstruct_manual:
        if content_bbox is not None:
            m, (out_w, out_h), extra = _tighten_reconstruction(
                m, (out_w, out_h), plan, content_bbox)
            warnings.extend(extra)
        else:
            warnings.append("未能识别内容外接框，已保持普通矫正（摆正+外扩）。")
    return m, (out_w, out_h), warnings


def render_canvas(bgr: np.ndarray, plan: DeskewPlan, ctx: RenderContext,
                  scale: float = 1.0, preview: bool = False) -> CanvasRender:
    h, w = bgr.shape[:2]
    m, (out_w, out_h), warnings = canvas_geometry(w, h, plan, ctx.content_bbox)

    content_canvas = None
    if ctx.content_bbox is not None:
        content_canvas = bbox_after(m, *ctx.content_bbox)

    s = max(0.01, float(scale))
    m_s = scale_matrix(m, s) if abs(s - 1.0) > 1e-9 else m
    out_w_s = max(1, int(round(out_w * s)))
    out_h_s = max(1, int(round(out_h * s)))

    fill_color = ctx.paper_bgr if plan.fill != "white" else (255, 255, 255)
    interp = cv2.INTER_CUBIC if (not preview and abs(s - 1.0) < 1e-9) else cv2.INTER_LINEAR
    warped = cv2.warpAffine(
        bgr, m_s[:2], (out_w_s, out_h_s), flags=interp,
        borderMode=cv2.BORDER_CONSTANT, borderValue=tuple(int(v) for v in fill_color),
    )
    ones = np.full((h, w), 255, dtype=np.uint8)
    alpha = cv2.warpAffine(
        ones, m_s[:2], (out_w_s, out_h_s), flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=0,
    )
    # 画面重构 A 方案：纸面之外的扫描台背景/四角斜空白统一补纸色，
    # 纸面内像素保持原样（alpha 取源覆盖与纸面掩膜的交集）。
    if (plan.reconstruction and not plan.reconstruct_manual
            and ctx.paper_mask is not None):
        pm = np.asarray(ctx.paper_mask)
        sm = max(1e-6, float(ctx.paper_mask_scale or 1.0))
        m_mask = m_s @ np.array([[1.0 / sm, 0, 0], [0, 1.0 / sm, 0], [0, 0, 1]])
        paper_alpha = cv2.warpAffine(
            pm, m_mask[:2], (out_w_s, out_h_s), flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT, borderValue=0,
        )
        alpha = np.minimum(alpha, paper_alpha)
    image = blend_fill(warped, alpha, tuple(int(v) for v in fill_color),
                       ctx.paper_sigma, ctx.seed)

    rect = margin_rect(out_w, out_h, plan.crop_margins)
    if plan.selection is not None:
        sec = Rect(plan.selection.x, plan.selection.y, plan.selection.w, plan.selection.h)
        cropped = intersect(rect, sec)
        if cropped is not None:
            rect = cropped
    warn = content_warning(rect, content_canvas)
    if warn:
        warnings.append(warn)

    # 预览坐标下的裁切矩形（UI 直接绘制）
    crop_scaled = Rect(rect.x * s, rect.y * s, rect.w * s, rect.h * s)
    return CanvasRender(
        image=image,
        canvas_matrix=m,
        canvas_size=(out_w, out_h),
        crop_rect=crop_scaled,
        scale=s,
        warnings=tuple(w for w in warnings if w),
        content_bbox_canvas=content_canvas,
    )


def canvas_to_export(canvas: CanvasRender, plan: DeskewPlan) -> RenderResult:
    img = canvas.image
    h, w = img.shape[:2]
    r = canvas.crop_rect
    x0 = max(0, min(w - 8, int(np.floor(r.x))))
    y0 = max(0, min(h - 8, int(np.floor(r.y))))
    x1 = max(x0 + 8, min(w, int(np.ceil(r.x2))))
    y1 = max(y0 + 8, min(h, int(np.ceil(r.y2))))
    out = np.ascontiguousarray(img[y0:y1, x0:x1])
    m = translate_matrix(-x0, -y0) @ canvas.canvas_matrix
    return RenderResult(
        image=out,
        matrix=m,
        output_size=(int(out.shape[1]), int(out.shape[0])),
        warnings=canvas.warnings,
    )


def render_export(bgr: np.ndarray, plan: DeskewPlan, ctx: RenderContext) -> RenderResult:
    canvas = render_canvas(bgr, plan, ctx, scale=1.0, preview=False)
    return canvas_to_export(canvas, plan)


def preview_scale(out_w: int, out_h: int, max_long_side: int = 1400) -> float:
    long_side = max(out_w, out_h, 1)
    return min(1.0, float(max_long_side) / float(long_side))
