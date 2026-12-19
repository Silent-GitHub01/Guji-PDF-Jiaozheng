"""光照归一：闭运算估计纸面背景，再做除法归一化。"""

from __future__ import annotations

import cv2
import numpy as np


def estimate_background(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape[:2]
    short = min(h, w)
    k = max(3, int(short / 40) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel)
    sigma = max(3.0, short / 100.0)
    bg = cv2.GaussianBlur(bg, (0, 0), sigma)
    return bg


def normalize(gray: np.ndarray) -> np.ndarray:
    """把局部纸面拉到 ~255，压制书脊阴影与光照不均。"""
    bg = estimate_background(gray)
    bg = np.maximum(bg, 1)
    return cv2.divide(gray, bg, scale=255.0)
