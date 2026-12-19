"""纸面 ROI：排除扫描台黑边、书脊阴影与装订线。"""

from __future__ import annotations

import cv2
import numpy as np


def paper_roi(gray: np.ndarray, erode_ratio: float = 0.012) -> np.ndarray:
    h, w = gray.shape[:2]
    full = np.full((h, w), 255, dtype=np.uint8)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    thresh, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # 纸面一般是亮区；若整幅偏暗（深色台面满版），Otsu 仍会给出相对亮的一侧
    _, bright = cv2.threshold(blur, max(float(thresh), 80.0), 255, cv2.THRESH_BINARY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return full
    largest = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(largest))
    if area < 0.25 * h * w:
        return full
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.drawContours(mask, [largest], -1, 255, thickness=cv2.FILLED)
    short = min(h, w)
    erode_px = max(1, int(short * erode_ratio))
    mask = cv2.erode(mask, np.ones((erode_px * 2 + 1, erode_px * 2 + 1), np.uint8))
    if cv2.countNonZero(mask) < 0.15 * h * w:
        return full
    return mask
