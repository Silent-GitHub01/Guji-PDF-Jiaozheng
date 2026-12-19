"""版面与方向异常检测（**只提示，不自动翻转/拆分**）。

检测三类问题（对应 PRD E5 / E10、验收 D-05 / D-06）：

1. **双页同扫**：书脊/中缝处出现窄而深的亮度低谷，两侧都是亮纸面，
   建议先拆分再逐页纠偏，避免对整幅取单一角度。
2. **横放 90°**：竖排文字被转成横向行后，行投影方差会显著高于列投影方差，
   且画面为横向（宽 > 高）。
3. **倒置 180°**：180° 旋转不会改变行列投影与边距，只能靠字形本身判断。
   这里用「正立字形先验」（``GLYPH_PRIOR``：常用宋体类字模的 10×10 归一化
   平均字形）与当前页字格模板做相关性对比：正立时相关性高于其 180° 翻转版，
   倒置时正好相反。先验与具体字体不完全匹配时差值趋近 0，因此该判据倾向于
   「漏报而不误报」——阈值取负值，仅用于给出可疑提示。

本模块不做任何像素改动，也不依赖 Qt。
"""

from __future__ import annotations

import cv2
import numpy as np

# ---- 判定阈值（集中管理，便于按验收口径调整） -------------------------------
GUTTER_LONG_SIDE = 600          # 亮度剖面工作分辨率
GUTTER_MAX_RATIO = 0.55         # 中缝亮度 / 两侧纸面亮度 低于此值判为疑似中缝
GUTTER_CENTER_RANGE = (0.40, 0.60)   # 中缝应大致在画面中部
GUTTER_MIN_PAPER = 100.0        # 两侧必须是较亮的纸面

SIDEWAYS_MIN_ASPECT = 1.15      # 横向画面（宽/高）
SIDEWAYS_ROW_COL_RATIO = 1.5    # 行投影方差 / 列投影方差

UPSIDE_DOWN_MAX_MARGIN = -0.08  # 字形先验相关性差值低于此值判为疑似倒置
UPSIDE_DOWN_MIN_GLYPHS = 50     # 字格样本数下限，太少时不做判断

# 10×10 归一化平均字形先验（宋体类字模正立页统计；每格为墨量占比）
GLYPH_PRIOR = np.array([
    0.010019, 0.009878, 0.008049, 0.007198, 0.008471, 0.008069, 0.008248, 0.010544, 0.011917, 0.008659,
    0.008978, 0.010745, 0.010410, 0.010072, 0.010295, 0.009659, 0.009300, 0.011377, 0.012191, 0.008866,
    0.005720, 0.009341, 0.010459, 0.010637, 0.011281, 0.010825, 0.010509, 0.011511, 0.011470, 0.006879,
    0.004623, 0.007841, 0.009942, 0.011154, 0.012202, 0.012741, 0.012884, 0.012253, 0.010534, 0.005719,
    0.004971, 0.007254, 0.009492, 0.011322, 0.013672, 0.014679, 0.014042, 0.012893, 0.010729, 0.005576,
    0.004674, 0.006716, 0.008176, 0.010742, 0.014157, 0.014644, 0.012571, 0.011898, 0.010730, 0.006213,
    0.004823, 0.006807, 0.008207, 0.010316, 0.012605, 0.012780, 0.011319, 0.010978, 0.010591, 0.007120,
    0.005686, 0.008371, 0.010088, 0.010363, 0.010324, 0.011062, 0.011295, 0.012166, 0.011803, 0.008866,
    0.008972, 0.011825, 0.011554, 0.009777, 0.008660, 0.009601, 0.011034, 0.013462, 0.014388, 0.011761,
    0.011663, 0.010661, 0.007792, 0.006921, 0.007217, 0.007447, 0.008606, 0.011704, 0.013842, 0.010919,
], dtype=np.float64).reshape(10, 10)


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a = a.ravel() - a.mean()
    b = b.ravel() - b.mean()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float((a * b).sum() / denom) if denom > 1e-9 else 0.0


def _glyph_template(mask: np.ndarray, cells: int = 10
                    ) -> tuple[np.ndarray | None, int]:
    """把每个字格归一化到 ``cells×cells`` 后求平均，返回 (模板, 样本数)。"""
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    acc = np.zeros((cells, cells), np.float64)
    count = 0
    h_img, w_img = mask.shape[:2]
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < 25 or h < 7 or w < 5:
            continue
        # 排除过大的连通块（整列粘连、印章、版框）与非方形字格
        if h > h_img * 0.4 or w > w_img * 0.4:
            continue
        aspect = w / float(h)
        if aspect < 0.5 or aspect > 2.0:
            continue
        patch = cv2.resize(mask[y:y + h, x:x + w].astype(np.float32),
                           (cells, cells), interpolation=cv2.INTER_AREA)
        total = float(patch.sum())
        if total < 1.0:
            continue
        acc += patch / total
        count += 1
    if count < UPSIDE_DOWN_MIN_GLYPHS:
        return None, count
    return acc / count, count


def upside_down_score(mask: np.ndarray) -> tuple[float | None, int]:
    """字形方向得分：>0 偏正立，<0 偏倒置；样本不足返回 (None, n)。"""
    template, count = _glyph_template(mask)
    if template is None:
        return None, count
    return _corr(template, GLYPH_PRIOR) - _corr(template, GLYPH_PRIOR[::-1, ::-1]), count


def _column_brightness(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    h, w = gray.shape[:2]
    scale = min(1.0, float(GUTTER_LONG_SIDE) / float(max(h, w)))
    if scale < 0.999:
        small = cv2.resize(gray, (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                           interpolation=cv2.INTER_AREA)
    else:
        small = gray
    hh, ww = small.shape[:2]
    band = small[int(hh * 0.15):max(int(hh * 0.15) + 1, int(hh * 0.85)), :]
    col = np.median(band, axis=0).astype(np.float32)
    # 平滑掉文字列造成的明暗抖动，只保留大尺度结构
    kernel = max(3, ww // 60)
    col = cv2.blur(col.reshape(1, -1), (kernel, 1)).ravel()
    return col, small


def _two_paper_sides(small: np.ndarray, gutter_x: int) -> bool:
    """中缝两侧应各有一块面积相当的大纸面（区分「中缝」与「中央的一条深色文字列」）。"""
    h, w = small.shape[:2]
    paper = float(np.percentile(small, 75))
    binary = (small >= max(60.0, paper * 0.62)).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, _, stats, cents = cv2.connectedComponentsWithStats(binary, connectivity=8)
    total = float(small.size)
    left_area = right_area = 0
    for i in range(1, n):
        area = int(stats[i, 4])
        if area < 0.06 * total:
            continue
        cx = float(cents[i][0])
        if cx < gutter_x * 0.9:
            left_area = max(left_area, area)
        elif cx > gutter_x * 1.1:
            right_area = max(right_area, area)
    if left_area <= 0 or right_area <= 0:
        return False
    return min(left_area, right_area) / float(max(left_area, right_area)) >= 0.5


def detect_double_page(gray: np.ndarray) -> tuple[bool, float]:
    """返回 (是否疑似双页同扫, 中缝相对位置 0~1)。"""
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    if min(gray.shape[:2]) < 80:
        return False, 0.5
    col, small = _column_brightness(gray)
    ww = len(col)
    if ww < 40:
        return False, 0.5
    lo, hi = int(ww * 0.35), int(ww * 0.65)
    if hi - lo < 5:
        return False, 0.5
    gx = int(np.argmin(col[lo:hi])) + lo
    half = max(3, int(ww * 0.02))
    center = float(col[max(0, gx - half):min(ww, gx + half + 1)].min())
    left_end = gx - int(ww * 0.06)
    right_start = gx + int(ww * 0.06)
    pos = gx / max(1, ww - 1)
    if left_end <= int(ww * 0.10) or right_start >= int(ww * 0.90):
        return False, pos
    left = float(np.median(col[int(ww * 0.12):left_end]))
    right = float(np.median(col[right_start:int(ww * 0.88)]))
    flank = (left + right) / 2.0
    if flank < GUTTER_MIN_PAPER:
        return False, pos
    ratio = center / max(flank, 1.0)
    hit = (ratio <= GUTTER_MAX_RATIO
           and GUTTER_CENTER_RANGE[0] <= pos <= GUTTER_CENTER_RANGE[1]
           and _two_paper_sides(small, gx))
    return hit, pos


def _rotate_mask(mask: np.ndarray, theta_deg: float) -> np.ndarray:
    h, w = mask.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -float(theta_deg), 1.0)
    return cv2.warpAffine(mask, m, (w, h), flags=cv2.INTER_NEAREST,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def detect_orientation(mask_small: np.ndarray, theta_deg: float,
                       page_shape: tuple[int, int]) -> tuple[str, str | None]:
    """返回 (方向判定, 提示语)。判定为 ``single`` / ``sideways`` / ``upside_down``。

    ``mask_small`` 为 640px 量级的墨迹掩膜，``theta_deg`` 为已估计的矫正角
    （内部逆时针正），``page_shape`` 为原图 (h, w)。
    """
    h, w = mask_small.shape[:2]
    if h < 20 or w < 20 or int(cv2.countNonZero(mask_small)) < 500:
        return "single", None

    page_h, page_w = page_shape
    aspect = page_w / float(max(1, page_h))
    proj_col = mask_small.sum(axis=0, dtype=np.float64)
    proj_row = mask_small.sum(axis=1, dtype=np.float64)
    col_var = proj_col.var() / max(proj_col.mean() ** 2, 1e-9)
    row_var = proj_row.var() / max(proj_row.mean() ** 2, 1e-9)
    if (aspect >= SIDEWAYS_MIN_ASPECT
            and row_var / max(col_var, 1e-9) >= SIDEWAYS_ROW_COL_RATIO):
        return "sideways", ("画面为横向且文字呈横行排布，疑似横放 90°（方向异常）；"
                            "为避免误转，已暂停自动应用角度，请先核对页面方向。")

    if abs(theta_deg) <= 20.0:
        rot = _rotate_mask(mask_small, theta_deg)
        score, count = upside_down_score(rot)
        if score is not None and score < UPSIDE_DOWN_MAX_MARGIN:
            return "upside_down", ("字格朝向与正立字形先验相反，疑似倒置 180°（方向异常）；"
                                   "已暂停自动应用角度，请核对方向后再处理（不会自动翻转）。")
    return "single", None
