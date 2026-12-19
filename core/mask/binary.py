"""自适应二值：在归一化灰度上取墨迹掩膜。"""

from __future__ import annotations

import cv2
import numpy as np


def adaptive_ink(norm_gray: np.ndarray, c: int = 12) -> np.ndarray:
    h, w = norm_gray.shape[:2]
    short = min(h, w)
    block = int(short / 40) | 1
    block = max(15, min(block, 101))
    return cv2.adaptiveThreshold(
        norm_gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV, block, c,
    )


def remove_specks(mask: np.ndarray) -> np.ndarray:
    kernel = np.ones((2, 2), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
