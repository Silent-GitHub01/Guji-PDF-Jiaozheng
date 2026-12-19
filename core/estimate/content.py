"""内容包围盒与纸色采样（供不裁切守卫、画面重构紧贴、四角补色使用）。"""

from __future__ import annotations

import cv2
import numpy as np

from core.mask import content_mask
from core.mask.paper_roi import paper_roi


def content_bbox(gray: np.ndarray, max_dim: int = 1000
                 ) -> tuple[tuple[float, float, float, float] | None, float]:
    """返回 (源图坐标 bbox, 工作缩放比)。bbox 为 (x, y, w, h)。

    只统计纸面 ROI 内的墨迹，避免把扫描台黑边当成「内容」，
    否则画面重构的紧贴画布会被黑边撑满。
    """
    h0, w0 = gray.shape[:2]
    scale = min(1.0, float(max_dim) / float(max(h0, w0)))
    if scale < 0.999:
        small = cv2.resize(gray, (max(1, int(w0 * scale)), max(1, int(h0 * scale))),
                           interpolation=cv2.INTER_AREA)
    else:
        small = gray
    mask = content_mask(small)
    # 内缩后取样：避开纸张边缘的高反差梯度（会被自适应阈值误判为墨迹），
    # 只保留纸面内部真正的内容（文字/版框/批注）。
    roi = paper_roi(small, erode_ratio=0.01)
    if cv2.countNonZero(roi) < 0.97 * small.shape[0] * small.shape[1]:
        mask = cv2.bitwise_and(mask, roi)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None, scale
    min_area = max(6, int(small.size * 0.000004))
    xs0, ys0, xs1, ys1 = [], [], [], []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < min_area:
            continue
        xs0.append(x)
        ys0.append(y)
        xs1.append(x + w)
        ys1.append(y + h)
    if not xs0:
        return None, scale
    x = min(xs0) / scale
    y = min(ys0) / scale
    x2 = max(xs1) / scale
    y2 = max(ys1) / scale
    x = max(0.0, min(x, w0 - 1))
    y = max(0.0, min(y, h0 - 1))
    x2 = max(x + 1, min(x2, float(w0)))
    y2 = max(y + 1, min(y2, float(h0)))
    return (round(x, 2), round(y, 2), round(x2 - x, 2), round(y2 - y, 2)), scale


def paper_stats(bgr: np.ndarray, roi: np.ndarray | None,
                ink: np.ndarray | None) -> tuple[tuple[int, int, int], float]:
    """纸色中位色与纸面灰度标准差。

    取样范围：纸面 ROI 内、非墨迹像素；不足时退化为四周 6% 边框。
    """
    h, w = bgr.shape[:2]
    sample_mask = np.zeros((h, w), dtype=np.uint8)
    if roi is not None:
        sample_mask = roi.copy()
    else:
        sample_mask[:] = 255
    if ink is not None:
        sample_mask = cv2.bitwise_and(sample_mask, cv2.bitwise_not(ink))
    if cv2.countNonZero(sample_mask) < 0.01 * h * w:
        sample_mask = np.zeros((h, w), dtype=np.uint8)
        bw = max(2, int(min(h, w) * 0.06))
        sample_mask[:bw, :] = 255
        sample_mask[-bw:, :] = 255
        sample_mask[:, :bw] = 255
        sample_mask[:, -bw:] = 255
        if ink is not None:
            sample_mask = cv2.bitwise_and(sample_mask, cv2.bitwise_not(ink))
    idx = sample_mask > 0
    if not np.any(idx):
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        med = float(np.median(gray))
        return (int(med), int(med), int(med)), 0.0
    pixels = bgr[idx]
    # 大图取样上限，保证预览/导出都很快
    if len(pixels) > 200000:
        step = len(pixels) // 200000 + 1
        pixels = pixels[::step]
    color = np.median(pixels, axis=0)
    gray_pixels = (pixels[:, 0] * 0.114 + pixels[:, 1] * 0.587 + pixels[:, 2] * 0.299)
    sigma = float(np.std(gray_pixels))
    return (int(round(color[0])), int(round(color[1])), int(round(color[2]))), round(min(sigma, 12.0), 3)
