"""角度归一化（对外口径：顺时针为正，单位度）。

手动微调是叠加在自动角上的**角度偏移**，视觉上以 360° 为周期：
360° 与 0° 等价、270° 与 -90° 等价。UI 输入框因此不能直接靠控件范围
截断（360 会被截成 45），必须先归一化再判断是否超出 ±45° 并在界面回显。
"""

from __future__ import annotations

import math

MANUAL_LIMIT_DEG = 45.0     # 手动微调允许范围（PRD 8 / MAN-05）


def wrap_angle(deg: float) -> float:
    """把任意角度归一化到 [-180, 180)：360→0、270→-90、180→-180。"""
    a = math.fmod(float(deg) + 180.0, 360.0)
    if a < 0.0:
        a += 360.0
    return a - 180.0


def normalize_manual_angle(deg: float,
                           limit: float = MANUAL_LIMIT_DEG) -> tuple[float, bool, bool]:
    """归一化手动角。

    返回 ``(角度, 是否发生归一, 是否超范围被截断)``：

    - ``360`` → ``(0.0, True, False)``
    - ``90``  → ``(45.0, True, True)``（等效角超出 ±45°，按边界处理并提示）
    - ``-3.7`` → ``(-3.7, False, False)``
    """
    wrapped = round(wrap_angle(deg), 2)
    changed = abs(wrapped - float(deg)) > 1e-9
    if abs(wrapped) > limit:
        return math.copysign(limit, wrapped), True, True
    return wrapped, changed, False
