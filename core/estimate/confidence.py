"""置信度：按架构 §6.3 的线性加权公式，输出 0~1 并给出可读原因。

列数策略（验收 D-01 / D-04）：
- 2~3 列：残页/稀疏版面，结构证据不足，置信度封顶到自动应用阈值以下；
- 4~5 列：可用但需人工复核（黄标）；
- 6 列：可用，仅给出多栏提示。
"""

from __future__ import annotations

import math

SPARSE_MAX_COLUMNS = 3        # 2~3 列视为稀疏残页，不自动应用
SPARSE_CONF_CAP = 0.36        # 低于自动应用阈值 0.4
REVIEW_COLUMNS = (4, 5)       # 4~5 列：黄标复核
MULTI_COLUMN_NOTE = 6         # 6 列：给出多栏提示


def _clip(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def text_confidence(prominence: float, n_columns: int, mad_deg: float,
                    ink_ratio: float, glyph_rel: float,
                    out_of_range: bool) -> float:
    c_prom = _clip((prominence - 1.25) / 1.2)
    c_cols = _clip((n_columns - 1) / 5.0)
    c_dense = _clip((0.14 - glyph_rel) / 0.06, 0.25, 1.0)
    c_cons = math.exp(-((mad_deg / 0.6) ** 2))
    c_ink = _clip(ink_ratio / 0.01)
    conf = (0.35 * c_prom + 0.45 * c_cols * c_dense + 0.2 * c_cons) * (0.6 + 0.4 * c_ink)
    conf = _clip(conf)
    if out_of_range:
        conf = min(conf, 0.25)
    elif n_columns <= SPARSE_MAX_COLUMNS:
        # 稀疏残页即使投影很尖也不能当可靠证据（c2/c3 曾以 0.63/0.73 自动应用）
        conf = min(conf, SPARSE_CONF_CAP)
    return round(conf, 4)


def column_policy(n_columns: int) -> tuple[float | None, bool, str | None]:
    """按检测到的文字列数给出 (置信度上限, 是否需复核, 提示语)。"""
    if n_columns <= 0:
        return None, False, None
    if n_columns <= 1:
        return 0.25, True, ("仅检测到 1 条文字列，无法据此确定整页角度，"
                            "已暂停自动应用，请手动输入角度。")
    if n_columns <= SPARSE_MAX_COLUMNS:
        return SPARSE_CONF_CAP, True, (
            f"仅检测到 {n_columns} 条文字列（稀疏残页），结构证据不足，"
            "已暂停自动应用角度，请复核后手动确认。")
    if n_columns in REVIEW_COLUMNS:
        return None, True, (
            f"检测到 {n_columns} 条文字列（版面较稀疏/多栏），"
            "整页角度可能不适用于所有栏，建议复核后导出。")
    if n_columns == MULTI_COLUMN_NOTE:
        return None, False, (
            f"检测到 {n_columns} 条文字列（稀疏/多栏版面），"
            "建议抽查各栏角度是否一致。")
    return None, False, None


def page_confidence(area_ratio: float, rectangularity: float,
                    touches_border: bool) -> float:
    """纸边置信度：面积占比合理、轮廓接近矩形、不贴边时更高。"""
    if area_ratio < 0.30 or area_ratio > 0.98:
        return 0.1
    c_area = _clip((area_ratio - 0.30) / 0.45)
    c_rect = _clip((rectangularity - 0.75) / 0.2)
    conf = 0.6 * c_rect + 0.4 * c_area
    if touches_border:
        conf *= 0.6
    return round(_clip(conf), 4)
