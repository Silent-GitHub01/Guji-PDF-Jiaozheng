"""画布扩展：只扩不缩，保证任意角度下原图四角都落在输出画布内。"""

from __future__ import annotations

import math


def expanded_size(width: int, height: int, angle_deg: float) -> tuple[int, int]:
    """旋转后无裁切画布尺寸。

    W' = ceil(W|cos| + H|sin|)，H' = ceil(W|sin| + H|cos|)。
    用 ``ceil(v - eps)`` 抵消浮点误差，避免 90° 等整角多出 1px。
    """
    a = math.radians(angle_deg)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    w = math.ceil(width * c + height * s - 1e-9)
    h = math.ceil(width * s + height * c - 1e-9)
    return max(1, int(w)), max(1, int(h))


def clamp_angle(angle_deg: float, limit: float = 45.0) -> float:
    return max(-limit, min(limit, angle_deg))
