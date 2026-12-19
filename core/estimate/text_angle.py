"""竖排文字基线自动测角。

算法（架构 §6.2）：
1. 灰度缩放到 1500px 长边；
2. 纸面 ROI + 墨迹掩膜（光照归一、自适应二值、去长直线）；
3. 下采样到 640px，先做 ±45°（2° 步长）全局粗搜，确认主峰位置；
4. 主峰在 ±20° 内时按 ±15°（0.25° 步长）精搜，贴边时扩到 ±20°；
   主峰超出 ±20° 时只精修到峰值并标记 ``out_of_range``（**拒绝自动应用**，
   提示手动输入，绝不把边界内的次要峰当结果返回）；
5. 字块级结构校验（列带数、列方向一致性、字块高度比），给出置信度；
6. 列数策略与方向异常（横放/倒置）判定，输出复核提示。

符号：内部 ``theta`` 为 OpenCV 旋转参数（逆时针为正）；对外换算成
「顺时针为正」的 skew，矫正角 = -skew。
"""

from __future__ import annotations

import math
import time

import cv2
import numpy as np

from core.estimate.confidence import column_policy, text_confidence
from core.estimate.layout import detect_orientation
from core.mask import build_ink_mask, ink_ratio as mask_ink_ratio
from core.mask.paper_roi import paper_roi
from core.models import AngleEstimate

WORK_MAX_DIM = 1500
SEARCH_MAX_DIM = 640
AUTO_MAX_DEG = 20.0         # 自动测角/自动应用上限（PRD E9）
WIDE_RANGE_DEG = 45.0       # 全局粗搜范围，用于发现 >20° 的真实主峰
WIDE_STEP_DEG = 2.0
REFINE_SPAN_DEG = 3.0       # 超范围时在主峰附近精修的半宽
REFINE_STEP_DEG = 0.25


def _resize_keep(gray: np.ndarray, long_side: int) -> tuple[np.ndarray, float]:
    h, w = gray.shape[:2]
    scale = min(1.0, float(long_side) / float(max(h, w)))
    if scale >= 0.999:
        return gray, 1.0
    out = cv2.resize(gray, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                     interpolation=cv2.INTER_AREA)
    return out, scale


def _prepare_small(mask: np.ndarray, long_side: int = SEARCH_MAX_DIM) -> np.ndarray:
    h, w = mask.shape[:2]
    scale = min(1.0, float(long_side) / float(max(h, w)))
    if scale < 0.999:
        small = cv2.resize(mask, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                           interpolation=cv2.INTER_AREA)
    else:
        small = mask
    return np.where(small >= 40, 255, 0).astype(np.uint8)


def _score_at(small: np.ndarray, theta: float) -> float:
    h, w = small.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -theta, 1.0)
    rot = cv2.warpAffine(small, m, (w, h), flags=cv2.INTER_NEAREST,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    x0, x1 = int(w * 0.03), int(math.ceil(w * 0.97))
    proj = rot[:, x0:x1].sum(axis=0, dtype=np.float64)
    total = float(proj.sum())
    if total <= 1.0:
        return 0.0
    return float(proj.var() / total)


def _parabolic_peak(angles: np.ndarray, scores: np.ndarray, idx: int,
                    step: float) -> tuple[float, float]:
    i = max(1, min(len(scores) - 2, idx))
    s0, s1, s2 = float(scores[i - 1]), float(scores[i]), float(scores[i + 1])
    denom = s0 - 2 * s1 + s2
    delta = 0.0
    if abs(denom) > 1e-12:
        delta = 0.5 * (s0 - s2) / denom
        delta = max(-1.0, min(1.0, delta))
    return float(angles[i] + delta * step), s1


def _search(small: np.ndarray, angle_range: float, step: float
            ) -> tuple[float, float, np.ndarray, np.ndarray]:
    angles = np.arange(-angle_range, angle_range + step * 0.5, step, dtype=np.float64)
    scores = np.array([_score_at(small, float(a)) for a in angles], dtype=np.float64)
    idx = int(np.argmax(scores))
    theta, _ = _parabolic_peak(angles, scores, idx, step)
    return theta, float(scores[idx]), angles, scores


def _search_near(small: np.ndarray, center: float, half_span: float,
                 step: float) -> tuple[float, float]:
    """在给定角附近做细搜（用于超范围主峰的精修，结果仍不自动应用）。"""
    angles = np.arange(center - half_span, center + half_span + step * 0.5,
                       step, dtype=np.float64)
    scores = np.array([_score_at(small, float(a)) for a in angles], dtype=np.float64)
    idx = int(np.argmax(scores))
    theta, _ = _parabolic_peak(angles, scores, idx, step)
    return theta, float(scores[idx])


def _column_bands(rot: np.ndarray) -> list[tuple[int, int]]:
    proj = rot.sum(axis=0, dtype=np.float64)
    if proj.max() <= 1:
        return []
    thr = max(0.18 * float(proj.max()), 0.8 * float(proj.mean()))
    above = proj > thr
    bands: list[tuple[int, int]] = []
    start = None
    for i, flag in enumerate(above):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            bands.append((start, i))
            start = None
    if start is not None:
        bands.append((start, len(above)))
    # 合并过窄的碎片带，避免界行残留把列数放大
    if not bands:
        return bands
    widths = sorted(b - a for a, b in bands)
    median_w = widths[len(widths) // 2]
    merged: list[tuple[int, int]] = []
    for a, b in bands:
        if merged and (b - a) < max(2, median_w * 0.35) and a - merged[-1][1] <= 3:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _structure_check(rot: np.ndarray) -> tuple[int, float, float, float]:
    """返回 (列带数, 列方向 MAD, 字块高度比, 列方向中位数)。"""
    bands = _column_bands(rot)
    ys, xs = np.nonzero(rot)
    if len(ys) == 0:
        return 0, 99.0, 1.0, 0.0
    content_h = float(ys.max() - ys.min() + 1)
    angles: list[float] = []
    heights: list[float] = []
    for a, b in bands:
        sub = rot[:, a:b]
        n, labels, stats, cents = cv2.connectedComponentsWithStats(sub, connectivity=8)
        pts = []
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if area < 6 or h < 2:
                continue
            if w > (b - a) * 0.95 and h < 3:
                continue
            pts.append((cents[i][0] + a, cents[i][1]))
            heights.append(float(h))
        if len(pts) < 3:
            continue
        arr = np.asarray(pts, dtype=np.float64)
        arr -= arr.mean(axis=0)
        try:
            _, _, vh = np.linalg.svd(arr, full_matrices=False)
        except np.linalg.LinAlgError:
            continue
        vx, vy = float(vh[0, 0]), float(vh[0, 1])
        if vy < 0:
            vx, vy = -vx, -vy
        if abs(vy) < 1e-9:
            continue
        ang = math.degrees(math.atan2(vx, vy))
        if abs(ang) > 45:
            ang = ang - 90 if ang > 45 else ang + 90
        angles.append(ang)
    if not angles:
        return len(bands), 99.0, 1.0, 0.0
    med = float(np.median(angles))
    mad = float(np.median(np.abs(np.asarray(angles) - med)))
    glyph_rel = (float(np.median(heights)) / content_h) if heights and content_h > 0 else 1.0
    return len(bands), mad, glyph_rel, med


def estimate_text_angle(bgr: np.ndarray, *, max_dim: int = WORK_MAX_DIM,
                        angle_range_deg: float = 15.0,
                        coarse_step_deg: float = 0.25) -> AngleEstimate:
    t0 = time.perf_counter()
    timings: dict[str, float] = {}
    if bgr.ndim == 3:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    else:
        gray = bgr
    work, _ = _resize_keep(gray, max_dim)

    t = time.perf_counter()
    roi = paper_roi(work)
    mask = build_ink_mask(work, roi)
    timings["mask_ms"] = round((time.perf_counter() - t) * 1000, 1)
    ratio = mask_ink_ratio(mask, roi)
    if ratio < 0.0015:
        timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return AngleEstimate(
            angle_deg=0.0, skew_deg=0.0, confidence=0.0, method="blank",
            ink_ratio=ratio,
            warnings=("未检测到文字基线。该页可能是空白页或污损严重，已保留原方向。",),
            timings_ms=timings,
        )

    t = time.perf_counter()
    small = _prepare_small(mask)
    # ① 全局粗搜：必须先确认主峰真实位置，否则 ±20° 边界内的次要峰
    #    会在 +30° 这类样本上被当成结果（验收 D-02 的根因）。
    theta_wide, score_wide, _, scores_wide = _search(small, WIDE_RANGE_DEG, WIDE_STEP_DEG)
    out_of_range = abs(theta_wide) > AUTO_MAX_DEG
    if out_of_range:
        # ② 超范围：只精修主峰用于提示，绝不回退到范围内的伪峰
        theta, best_score = _search_near(small, theta_wide, REFINE_SPAN_DEG,
                                         REFINE_STEP_DEG)
        median_score = float(np.median(scores_wide)) if len(scores_wide) else 1.0
    else:
        theta, best_score, _, scores = _search(small, angle_range_deg, coarse_step_deg)
        if abs(theta) >= angle_range_deg - coarse_step_deg * 1.2:
            theta2, best2, _, _ = _search(small, AUTO_MAX_DEG, 0.5)
            if abs(theta2) > abs(theta) + 0.05:
                theta, best_score = theta2, best2
            if abs(theta) >= AUTO_MAX_DEG - 0.6:
                out_of_range = True
        median_score = float(np.median(scores)) if len(scores) else 1.0
    timings["search_ms"] = round((time.perf_counter() - t) * 1000, 1)

    # 投影显著性：超范围分支没有整条曲线，用粗搜曲线中位数作基线
    prominence = best_score / max(median_score, 1e-9)

    t = time.perf_counter()
    h, w = mask.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -theta, 1.0)
    rot = cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_NEAREST,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    n_cols, mad, glyph_rel, _ = _structure_check(rot)
    timings["structure_ms"] = round((time.perf_counter() - t) * 1000, 1)

    t = time.perf_counter()
    layout, direction_note = detect_orientation(small, theta, (h, w))
    timings["layout_ms"] = round((time.perf_counter() - t) * 1000, 1)

    col_cap, col_review, col_note = column_policy(n_cols)
    conf = text_confidence(prominence, n_cols, mad, ratio, glyph_rel, out_of_range)
    if col_cap is not None:
        conf = min(conf, col_cap)

    skew = -theta
    warnings: list[str] = []
    review_reasons: list[str] = []
    if out_of_range:
        warnings.append(
            f"内容倾斜角约 {skew:+.2f}°，超出自动测角 ±20° 范围："
            "已拒绝自动应用，请手动输入角度（不会按错误角度硬转）。")
        review_reasons.append("倾斜角超出 ±20°，需手动确认")
    if col_note:
        warnings.append(col_note)
        if col_review:
            review_reasons.append(col_note)
    if direction_note:
        warnings.append(direction_note)
        review_reasons.append(direction_note)
    if mad > 0.9 and n_cols >= 2:
        warnings.append("列方向一致性偏低；若为多栏/图文混排，整页角度可能不适用于所有栏。")
    if conf < 0.4 and not out_of_range:
        warnings.append("文字基线特征不足，已标为低置信度，请复核后再导出。")

    # 内部 theta 为逆时针正；对外 skew 为顺时针正
    timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return AngleEstimate(
        angle_deg=round(theta, 3),
        skew_deg=round(skew, 3),
        confidence=conf,
        method="projection+structure",
        n_columns=n_cols,
        mad_deg=round(mad, 3),
        prominence=round(prominence, 3),
        ink_ratio=round(ratio, 5),
        glyph_rel=round(glyph_rel, 4),
        out_of_range=out_of_range,
        layout=layout,
        needs_review=bool(col_review or out_of_range or layout != "single"),
        review_reasons=tuple(dict.fromkeys(review_reasons)),
        warnings=tuple(warnings),
        timings_ms=timings,
    )
