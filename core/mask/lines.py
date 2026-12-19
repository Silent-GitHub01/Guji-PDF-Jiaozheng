"""长直线剔除：界行、边栏、表格线会主导投影，必须先扣除。"""

from __future__ import annotations

import cv2
import numpy as np


def remove_long_lines(mask: np.ndarray) -> np.ndarray:
    h, w = mask.shape[:2]
    length = max(15, int(w / 22))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, length))
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1))
    vertical = cv2.morphologyEx(mask, cv2.MORPH_OPEN, v_kernel)
    horizontal = cv2.morphologyEx(mask, cv2.MORPH_OPEN, h_kernel)
    lines = cv2.bitwise_or(vertical, horizontal)
    lines = cv2.dilate(lines, np.ones((3, 3), np.uint8))
    cleaned = cv2.bitwise_and(mask, cv2.bitwise_not(lines))
    return cleaned
