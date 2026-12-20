"""纸边（页面外框）测角：画面重构的第一基准。

基准优先级：纸张外轮廓 outline -> 内容外接框 contentBox -> 用户手输 manual。
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from core.estimate.confidence import page_confidence
from core.mask import content_mask
from core.models import PageFrameEstimate

FRAME_MAX_DIM = 1200


def _edge_tilt(box: np.ndarray) -> float:
    """从 minAreaRect 的四个角取「最接近竖直」的边，返回其倾角（顺时针正）。"""
    if box is None or len(box) < 4:
        return 0.0
    best = None
    for i in range(4):
        x0, y0 = box[i]
        x1, y1 = box[(i + 1) % 4]
        dx, dy = float(x1 - x0), float(y1 - y0)
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            continue
        # 边相对竖直方向的偏差，归一化到 [-90, 90)
        dev = (math.degrees(math.atan2(dx, dy)) + 90.0) % 180.0 - 90.0
        if best is None or abs(dev) < abs(best):
            best = dev
    # 屏幕坐标 y 向下：atan2(dx, dy) 为正代表逆时针倾斜，顺时针口径取反
    return float(-(best or 0.0))


def _rect_info(contour: np.ndarray) -> tuple[np.ndarray, float, float, float]:
    rect = cv2.minAreaRect(contour)
    box = cv2.boxPoints(rect)
    area = float(rect[1][0] * rect[1][1])
    contour_area = float(cv2.contourArea(contour))
    rectangularity = contour_area / max(area, 1.0)
    return box, area, contour_area, rectangularity


def _corners_to_source(box: np.ndarray, scale: float
                       ) -> tuple[tuple[float, float], ...]:
    """把工作分辨率下的四角换算回源图坐标（供自动框选映射画布）。"""
    if box is None or len(box) < 4 or scale <= 0:
        return ()
    return tuple((round(float(x) / scale, 2), round(float(y) / scale, 2))
                 for x, y in box)


def estimate_page_frame(bgr: np.ndarray) -> PageFrameEstimate:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    h0, w0 = gray.shape[:2]
    scale = min(1.0, FRAME_MAX_DIM / float(max(h0, w0)))
    gray_small = cv2.resize(gray, (max(1, int(w0 * scale)), max(1, int(h0 * scale))),
                            interpolation=cv2.INTER_AREA) if scale < 0.999 else gray
    blur = cv2.GaussianBlur(gray_small, (5, 5), 0)
    otsu, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = max(float(otsu), 105.0)
    _, bright = cv2.threshold(blur, thr, 255, cv2.THRESH_BINARY)
    bright = cv2.morphologyEx(
        bright, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15)),
    )
    contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = gray_small.shape[:2]
    if not contours:
        return PageFrameEstimate(0.0, 0.0, 0.0, 0.0, "none", False,
                                 ("未能识别纸张边界，已保持原矫正。",))
    contour = max(contours, key=cv2.contourArea)
    area_ratio = float(cv2.contourArea(contour)) / float(h * w)
    box, rect_area, _, rectangularity = _rect_info(contour)
    touches = bool(
        box[:, 0].min() <= 2 or box[:, 1].min() <= 2
        or box[:, 0].max() >= w - 3 or box[:, 1].max() >= h - 3
    )
    tilt = _edge_tilt(box)
    conf = page_confidence(area_ratio, rectangularity, touches)
    valid = (0.35 <= area_ratio <= 0.92) and (conf >= 0.35) and not touches
    warnings: list[str] = []
    if not valid:
        if touches:
            warnings.append("纸张轮廓接触图像边界，画面重构不可用，已保持普通矫正。")
        elif area_ratio < 0.35 or area_ratio > 0.92:
            warnings.append("纸张面积占比异常，未能可靠识别纸边。")
        else:
            warnings.append("纸张轮廓不够规整，重构角仅供参考。")
    return PageFrameEstimate(
        angle_deg=round(-tilt, 3),
        skew_deg=round(tilt, 3),
        area_ratio=round(area_ratio, 4),
        confidence=conf,
        source="outline",
        valid=valid,
        warnings=tuple(warnings),
        corners=_corners_to_source(box, scale),
        touches_edge=touches,
        rectangularity=round(float(rectangularity), 4),
    )


def estimate_content_frame(bgr: np.ndarray) -> PageFrameEstimate:
    """轮廓不可信时，用墨迹外接框的 minAreaRect 估计主轴。"""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    h0, w0 = gray.shape[:2]
    scale = min(1.0, FRAME_MAX_DIM / float(max(h0, w0)))
    small = cv2.resize(gray, (max(1, int(w0 * scale)), max(1, int(h0 * scale))),
                       interpolation=cv2.INTER_AREA) if scale < 0.999 else gray
    mask = content_mask(small)
    pts = cv2.findNonZero(mask)
    if pts is None or len(pts) < 30:
        return PageFrameEstimate(0.0, 0.0, 0.0, 0.0, "none", False,
                                 ("未能识别纸张边界或内容框。",))
    rect = cv2.minAreaRect(pts)
    box = cv2.boxPoints(rect)
    tilt = _edge_tilt(box)
    area_ratio = float(rect[1][0] * rect[1][1]) / float(small.shape[0] * small.shape[1])
    valid = 0.10 <= area_ratio <= 0.97
    conf = round(min(0.65, page_confidence(max(area_ratio, 0.36), 0.85, False)), 4)
    return PageFrameEstimate(
        angle_deg=round(-tilt, 3),
        skew_deg=round(tilt, 3),
        area_ratio=round(area_ratio, 4),
        confidence=conf,
        source="contentBox",
        valid=valid,
        warnings=() if valid else ("内容外接框不足，重构角仅供参考。",),
        corners=_corners_to_source(box, scale),
        rectangularity=0.0,
    )
