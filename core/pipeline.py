"""单页分析流水线：一次解码，复用于预览、重构与导出。"""

from __future__ import annotations

import time
from dataclasses import replace

import cv2
import numpy as np

from core.estimate.content import content_bbox, paper_stats
from core.estimate.layout import detect_double_page
from core.estimate.page_frame import estimate_content_frame, estimate_page_frame
from core.estimate.text_angle import estimate_text_angle
from core.mask import build_ink_mask
from core.mask.paper_roi import paper_roi
from core.models import AngleEstimate, PageAnalysis

DOUBLE_PAGE_WARNING = ("检测到疑似双页同扫（画面中部有中缝、两侧均为纸面）："
                       "整页只取一个角度会左右互相迁就，建议先拆分为两页再分别纠偏；"
                       "已暂停自动应用角度。")

def analyze_image(bgr: np.ndarray, path: str = "") -> PageAnalysis:
    t0 = time.perf_counter()
    timings: dict[str, float] = {}
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr

    t = time.perf_counter()
    estimate = estimate_text_angle(bgr)
    timings["text_ms"] = round((time.perf_counter() - t) * 1000, 1)

    t = time.perf_counter()
    frame = estimate_page_frame(bgr)
    # 原始纸面轮廓单独保留：画面重构可能回退到内容框，但「自动框选」需要纸页外边界
    paper_frame = frame
    if not frame.valid:
        fallback = estimate_content_frame(bgr)
        if fallback.valid:
            frame = fallback
    timings["page_ms"] = round((time.perf_counter() - t) * 1000, 1)

    t = time.perf_counter()
    bbox, _ = content_bbox(gray)
    timings["content_ms"] = round((time.perf_counter() - t) * 1000, 1)

    t = time.perf_counter()
    h, w = gray.shape[:2]
    scale = min(1.0, 900.0 / float(max(h, w)))
    if scale < 0.999:
        small_bgr = cv2.resize(bgr, (max(1, int(w * scale)), max(1, int(h * scale))),
                               interpolation=cv2.INTER_AREA)
        small_gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY) if small_bgr.ndim == 3 else small_bgr
    else:
        small_bgr, small_gray = bgr, gray
    roi = paper_roi(small_gray)
    ink = build_ink_mask(small_gray, roi)
    paper_bgr, sigma = paper_stats(small_bgr, roi, ink)
    # 供「画面重构」四角补纸色使用：稍少内缩的纸面掩膜
    fill_roi = paper_roi(small_gray, erode_ratio=0.002)
    timings["paper_ms"] = round((time.perf_counter() - t) * 1000, 1)

    t = time.perf_counter()
    is_double, gutter_pos = detect_double_page(small_gray)
    if is_double:
        estimate = _mark_double_page(estimate, gutter_pos)
    timings["layout_ms"] = round((time.perf_counter() - t) * 1000, 1)

    timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return PageAnalysis(
        estimate=estimate,
        page_frame=frame,
        content_bbox=bbox,
        paper_bgr=paper_bgr,
        paper_sigma=sigma,
        ink_ratio=estimate.ink_ratio,
        timings_ms=timings,
        paper_mask=fill_roi,
        paper_mask_scale=scale,
        paper_frame=paper_frame,
    )


def _mark_double_page(estimate: AngleEstimate, gutter_pos: float) -> AngleEstimate:
    """把双页同扫判定并入测角结果：复核黄标 + 拒绝自动应用（不静默取单一角度）。"""
    if estimate.layout != "single":
        return estimate
    note = f"{DOUBLE_PAGE_WARNING}（中缝约在画面 {gutter_pos:.0%} 处）"
    return replace(
        estimate,
        layout="double_page",
        needs_review=True,
        review_reasons=tuple(dict.fromkeys((*estimate.review_reasons, note))),
        warnings=tuple(dict.fromkeys((*estimate.warnings, note))),
    )


def reconstruct_available(analysis: PageAnalysis) -> bool:
    return bool(analysis.page_frame.valid and analysis.page_frame.source != "none")


def basis_difference(analysis: PageAnalysis) -> float:
    """纸边倾斜与文字倾斜的角度差（绝对值，0~90）。"""
    return abs(analysis.page_frame.skew_deg - analysis.estimate.skew_deg)
