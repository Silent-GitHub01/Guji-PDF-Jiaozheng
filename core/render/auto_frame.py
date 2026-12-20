"""自动框选：按「整张纸页」外边界给出输出范围（只改变裁切范围，不动图像内容）。

口径：
- 纸面轮廓可靠时，取纸边四角映射到输出画布后的外接矩形，再向外留安全余量，
  保证纸张留白与纸边都落在输出内；
- 纸面铺满整幅扫描（轮廓贴边）时，整张纸就是整幅画面，直接取全画布，不裁切；
- 纸面检测不可靠时回退为「内容框 + 安全边距」，并返回提示，交由界面告知用户复核；
- 任何情况下都不修改像素，只写 ``DeskewPlan.selection``。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from core.geometry.matrix import apply_points
from core.models import DeskewPlan, PageAnalysis, Rect
from core.render.warp import canvas_geometry

SAFETY_RATIO = 0.015       # 纸边外扩余量（相对页框短边）
SAFETY_MIN_PX = 6.0
FALLBACK_RATIO = 0.04      # 回退到内容框时的安全边距（相对画布短边）
FALLBACK_MIN_PX = 16.0
FULL_FRAME_AREA = 0.90     # 亮区占比达到该值且贴边：视为纸面铺满整幅
MIN_OUTLINE_AREA = 0.30    # 纸面轮廓可用下限
MIN_RECTANGULARITY = 0.70  # 纸面轮廓接近矩形的下限
MIN_SIDE_PX = 8.0


@dataclass(frozen=True)
class AutoFrame:
    """自动框选结果。``rect`` 为输出画布坐标；``source`` 说明依据。"""

    rect: Rect | None
    source: str            # outline | fullframe | contentBox | none
    warnings: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.rect is not None

    @property
    def label(self) -> str:
        return {
            "outline": "纸页外边界",
            "fullframe": "整幅画面（纸面铺满扫描）",
            "contentBox": "内容框 + 安全边距（回退）",
            "none": "未识别",
        }.get(self.source, self.source)


def _mapped_rect(matrix, corners, canvas_w: int, canvas_h: int) -> Rect | None:
    """把源图四角映射到画布后取轴对齐外接矩形，并限制在画布内。"""
    pts = apply_points(matrix, np.asarray(corners, dtype=np.float64))
    x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
    x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
    x0 = max(0.0, min(float(canvas_w), x0))
    y0 = max(0.0, min(float(canvas_h), y0))
    x1 = max(0.0, min(float(canvas_w), x1))
    y1 = max(0.0, min(float(canvas_h), y1))
    if x1 - x0 < MIN_SIDE_PX or y1 - y0 < MIN_SIDE_PX:
        return None
    return Rect(round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2))


def _pad(rect: Rect, canvas_w: int, canvas_h: int,
         ratio: float, min_px: float) -> Rect:
    """向外扩安全余量（不裁纸边），再夹回画布。"""
    pad = max(float(min_px), float(ratio) * min(rect.w, rect.h))
    x0 = max(0.0, rect.x - pad)
    y0 = max(0.0, rect.y - pad)
    x1 = min(float(canvas_w), rect.x2 + pad)
    y1 = min(float(canvas_h), rect.y2 + pad)
    return Rect(round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2))


def auto_frame(analysis: PageAnalysis, plan: DeskewPlan,
               width: int, height: int) -> AutoFrame:
    """计算整张纸页的自动框选矩形（输出画布坐标）。

    使用与预览/导出相同的 ``canvas_geometry``，因此框选坐标可直接写入计划。
    """
    if width <= 0 or height <= 0:
        return AutoFrame(None, "none", ("页面尺寸无效，未执行自动框选。",))

    matrix, (canvas_w, canvas_h), _ = canvas_geometry(
        width, height, plan, analysis.content_bbox)

    paper = analysis.paper_frame or analysis.page_frame
    if paper is not None and paper.source == "outline" and len(paper.corners) == 4:
        if paper.touches_edge and paper.area_ratio >= FULL_FRAME_AREA:
            # 纸面与图像边界重合：整幅画面就是整张纸，保持不裁切
            return AutoFrame(Rect(0.0, 0.0, float(canvas_w), float(canvas_h)),
                             "fullframe")
        if (paper.area_ratio >= MIN_OUTLINE_AREA
                and paper.rectangularity >= MIN_RECTANGULARITY):
            rect = _mapped_rect(matrix, paper.corners, canvas_w, canvas_h)
            if rect is not None:
                return AutoFrame(_pad(rect, canvas_w, canvas_h,
                                      SAFETY_RATIO, SAFETY_MIN_PX), "outline")

    if analysis.content_bbox is not None:
        bx, by, bw, bh = analysis.content_bbox
        corners = ((bx, by), (bx + bw, by), (bx + bw, by + bh), (bx, by + bh))
        rect = _mapped_rect(matrix, corners, canvas_w, canvas_h)
        if rect is not None:
            return AutoFrame(
                _pad(rect, canvas_w, canvas_h, FALLBACK_RATIO, FALLBACK_MIN_PX),
                "contentBox",
                ("纸面外边界识别不可靠，已回退为「内容框 + 安全边距」，"
                 "可能未包含全部纸张留白，请复核后再导出。",),
            )

    return AutoFrame(None, "none",
                     ("未能识别纸面边界或内容框，输出范围保持不变。",))
