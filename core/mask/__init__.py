"""墨迹掩膜总入口：光照归一 -> 自适应二值 -> 去长直线 -> 去噪 -> 纸面 ROI 约束。"""

from __future__ import annotations

import cv2
import numpy as np

from core.mask import illumination
from core.mask.binary import adaptive_ink, remove_specks
from core.mask.lines import remove_long_lines


def build_ink_mask(gray: np.ndarray, roi: np.ndarray | None = None,
                   remove_lines: bool = True) -> np.ndarray:
    norm = illumination.normalize(gray)
    mask = adaptive_ink(norm)
    if remove_lines:
        mask = remove_long_lines(mask)
    mask = remove_specks(mask)
    if roi is not None:
        mask = cv2.bitwise_and(mask, roi)
    return mask


def ink_ratio(mask: np.ndarray, roi: np.ndarray | None = None) -> float:
    denom = int(cv2.countNonZero(roi)) if roi is not None else mask.size
    if denom <= 0:
        return 0.0
    return float(cv2.countNonZero(mask)) / float(denom)


def content_mask(gray: np.ndarray) -> np.ndarray:
    """内容保护用掩膜：保留界行/版框（也算内容），只去孤立噪点。"""
    norm = illumination.normalize(gray)
    mask = adaptive_ink(norm, c=10)
    kernel = np.ones((2, 2), np.uint8)
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
