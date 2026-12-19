from __future__ import annotations


import numpy as np

from core.estimate.text_angle import estimate_text_angle
from core.pipeline import analyze_image
from tests.synthetic import make_page_with_tilted_sheet, make_skewed_page


def _err(est, truth):
    # est.skew_deg 为内容倾斜角（顺时针正）；truth 为施加的顺时针旋转
    return abs(est.skew_deg - truth)


def test_angle_accuracy_common_angles():
    errors = []
    for truth in (-7.5, -3.0, -0.6, 0.0, 0.4, 2.0, 5.0):
        img = make_skewed_page(truth, n_cols=10, seed=21)
        est = estimate_text_angle(img)
        errors.append(_err(est, truth))
        assert est.method == "projection+structure"
    assert max(errors) < 0.35, errors
    assert sum(errors) / len(errors) < 0.2, errors


def test_sign_convention():
    img = make_skewed_page(3.0, n_cols=10, seed=22)
    est = estimate_text_angle(img)
    assert est.skew_deg > 2.0
    assert est.angle_deg < -2.0  # 矫正角与倾斜角反号


def test_blank_page_is_not_forced():
    blank = np.full((1200, 900, 3), 235, dtype=np.uint8)
    est = estimate_text_angle(blank)
    assert est.method == "blank"
    assert est.confidence == 0.0
    assert est.angle_deg == 0.0
    assert est.warnings


def test_large_angle_flagged():
    img = make_skewed_page(26.0, n_cols=14, seed=23)
    est = estimate_text_angle(img)
    # 超范围时给出真实角度用于提示，但必须拒绝自动应用（验收 D-02）
    assert est.out_of_range
    assert not est.applied
    assert est.confidence <= 0.3
    assert abs(est.skew_deg - 26.0) < 1.0, est


def test_tilted_sheet_vs_upright_text():
    img = make_page_with_tilted_sheet(-6.0)
    analysis = analyze_image(img)
    text = analysis.estimate
    page = analysis.page_frame
    assert abs(text.skew_deg) < 0.6, text
    assert abs(page.skew_deg + 6.0) < 0.8, page
    assert page.source == "outline"
    assert page.valid
    assert abs(page.skew_deg - text.skew_deg) >= 1.5
