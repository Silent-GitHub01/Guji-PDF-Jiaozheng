"""坐标映射辅助：输出画布 <-> 源图。"""

from __future__ import annotations

from core.geometry.matrix import apply_point, invert
from core.models import Rect


def src_to_out(m: "object", x: float, y: float) -> tuple[float, float]:
    return apply_point(m, x, y)


def out_to_src(m: "object", x: float, y: float) -> tuple[float, float]:
    return apply_point(invert(m), x, y)


def rect_out_to_src(m: "object", rect: Rect) -> Rect:
    inv = invert(m)
    from core.geometry.matrix import bbox_after
    x, y, w, h = bbox_after(inv, rect.x, rect.y, rect.w, rect.h)
    return Rect(x, y, w, h)


def rect_src_to_out(m: "object", rect: Rect) -> Rect:
    from core.geometry.matrix import bbox_after
    x, y, w, h = bbox_after(m, rect.x, rect.y, rect.w, rect.h)
    return Rect(x, y, w, h)
