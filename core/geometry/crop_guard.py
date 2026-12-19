"""裁切守卫：裁切量只允许落在画布内，并提示是否切到内容。"""

from __future__ import annotations

import math

from core.models import CropMargins, Rect

MIN_OUTPUT_SIDE = 8


def margin_rect(out_w: int, out_h: int, margins: CropMargins | None) -> Rect:
    """把四边 insets 转成合法输出矩形（仅限制在画布内）。"""
    left = max(0.0, float(margins.left if margins else 0.0))
    top = max(0.0, float(margins.top if margins else 0.0))
    right = max(0.0, float(margins.right if margins else 0.0))
    bottom = max(0.0, float(margins.bottom if margins else 0.0))
    left = min(left, out_w - MIN_OUTPUT_SIDE)
    top = min(top, out_h - MIN_OUTPUT_SIDE)
    right = min(right, out_w - left - MIN_OUTPUT_SIDE)
    bottom = min(bottom, out_h - top - MIN_OUTPUT_SIDE)
    return Rect(left, top, max(MIN_OUTPUT_SIDE, out_w - left - right),
                max(MIN_OUTPUT_SIDE, out_h - top - bottom))


def content_warning(rect: Rect, content_bbox: tuple[float, float, float, float] | None
                    ) -> str | None:
    """裁切框是否切到检测内容；只提示不阻止（PRD 6.3）。"""
    if content_bbox is None:
        return None
    cx, cy, cw, ch = content_bbox
    if cw <= 0 or ch <= 0:
        return None
    content = Rect(cx, cy, cw, ch)
    if not rect.contains(content, tol=0.5):
        return "裁切区域可能切到页面内容，请确认（内容保护提示）"
    return None


def crop_max_px(out_w: int, out_h: int, ratio: float = 0.2) -> int:
    return max(0, int(math.floor(min(out_w, out_h) * ratio)))


def intersect(a: Rect, b: Rect) -> Rect | None:
    x0 = max(a.x, b.x)
    y0 = max(a.y, b.y)
    x1 = min(a.x2, b.x2)
    y1 = min(a.y2, b.y2)
    if x1 - x0 < MIN_OUTPUT_SIDE or y1 - y0 < MIN_OUTPUT_SIDE:
        return None
    return Rect(x0, y0, x1 - x0, y1 - y0)
