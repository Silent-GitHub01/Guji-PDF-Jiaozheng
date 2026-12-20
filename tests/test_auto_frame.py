"""自动框选回归：框住整张纸页（含纸张留白），不可靠时回退内容框并提示。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from core.geometry.matrix import apply_points
from core.models import DeskewPlan
from core.pipeline import analyze_image
from core.render.auto_frame import auto_frame
from core.render.warp import (canvas_geometry, context_from_analysis,
                              render_export)
from tests.synthetic import make_page, make_page_with_tilted_sheet, make_skewed_page


def _quad_points(matrix, bbox: tuple[float, float, float, float]) -> np.ndarray:
    x, y, w, h = bbox
    return apply_points(matrix, np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]]))


def _assert_inside(rect, cw: int, ch: int) -> None:
    assert rect.x >= 0 and rect.y >= 0
    assert rect.x2 <= cw + 1e-6 and rect.y2 <= ch + 1e-6


def test_auto_frame_boxes_whole_sheet_with_safety_margin():
    """纸边可靠时：框选整张纸页（含留白 + 安全余量），不是文字内容外接框。"""
    img = make_page_with_tilted_sheet(-6.0)
    analysis = analyze_image(img)
    h, w = img.shape[:2]
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)

    result = auto_frame(analysis, plan, w, h)
    assert result.ok and result.source == "outline"
    assert not result.warnings

    matrix, (cw, ch), _ = canvas_geometry(w, h, plan, analysis.content_bbox)
    paper = apply_points(matrix, analysis.paper_frame.corners)
    px0, py0 = paper.min(axis=0)
    px1, py1 = paper.max(axis=0)
    rect = result.rect
    _assert_inside(rect, cw, ch)

    # 纸边完整落在框内，且四周都留出安全余量（不裁纸边）
    assert rect.x <= px0 + 1e-6 and rect.y <= py0 + 1e-6
    assert rect.x2 >= px1 - 1e-6 and rect.y2 >= py1 - 1e-6
    assert px0 - rect.x >= 5.0 and py0 - rect.y >= 5.0
    assert rect.x2 - px1 >= 5.0 and rect.y2 - py1 >= 5.0

    # 明显大于内容外接框：纸张留白被包含进来
    content = _quad_points(matrix, analysis.content_bbox)
    cx0, cy0 = content.min(axis=0)
    cx1, cy1 = content.max(axis=0)
    assert rect.x < cx0 - 10 and rect.y < cy0 - 10
    assert rect.x2 > cx1 + 10 and rect.y2 > cy1 + 10


def test_auto_frame_output_range_contains_sheet():
    """框选只改变输出范围：导出尺寸与框一致（纸边已在框内，见上一个用例）。"""
    img = make_page_with_tilted_sheet(-6.0)
    analysis = analyze_image(img)
    h, w = img.shape[:2]
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)
    result = auto_frame(analysis, plan, w, h)

    exported = render_export(img, replace(plan, selection=result.rect),
                             context_from_analysis(analysis))
    out_w, out_h = exported.output_size
    assert abs(out_w - round(result.rect.w)) <= 2
    assert abs(out_h - round(result.rect.h)) <= 2


def test_auto_frame_full_sheet_when_paper_fills_scan():
    """纸面铺满整幅扫描（轮廓贴边）：整幅画面就是整张纸，保持不裁切。"""
    img = make_skewed_page(2.5, n_cols=10, seed=51)
    analysis = analyze_image(img)
    h, w = img.shape[:2]
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)

    assert analysis.paper_frame.touches_edge
    assert analysis.paper_frame.area_ratio >= 0.9
    result = auto_frame(analysis, plan, w, h)
    _, (cw, ch), _ = canvas_geometry(w, h, plan, analysis.content_bbox)
    assert result.source == "fullframe"
    assert result.rect.as_tuple() == (0.0, 0.0, float(cw), float(ch))


def test_auto_frame_falls_back_to_content_box_with_warning():
    """纸面检测不可靠：回退到内容框 + 安全边距，并给出可读提示。"""
    canvas = np.full((2200, 1600, 3), 28, dtype=np.uint8)
    page = make_page(620, 860, n_cols=8, seed=31)
    y0, x0 = (2200 - 860) // 2, (1600 - 620) // 2
    canvas[y0:y0 + 860, x0:x0 + 620] = page

    analysis = analyze_image(canvas)
    h, w = canvas.shape[:2]
    assert analysis.paper_frame.area_ratio < 0.30      # 纸面占比过小，判为不可靠
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)

    result = auto_frame(analysis, plan, w, h)
    assert result.source == "contentBox"
    assert result.ok and result.warnings
    assert "回退" in result.warnings[0]

    matrix, (cw, ch), _ = canvas_geometry(w, h, plan, analysis.content_bbox)
    content = _quad_points(matrix, analysis.content_bbox)
    cx0, cy0 = content.min(axis=0)
    cx1, cy1 = content.max(axis=0)
    rect = result.rect
    _assert_inside(rect, cw, ch)
    # 内容完整包含，并向外留出安全边距
    assert rect.x < cx0 - 8 and rect.y < cy0 - 8
    assert rect.x2 > cx1 + 8 and rect.y2 > cy1 + 8


def test_auto_frame_none_when_nothing_detected():
    blank = np.full((800, 600, 3), 100, dtype=np.uint8)
    analysis = analyze_image(blank)
    result = auto_frame(analysis, DeskewPlan(), 600, 800)
    assert not result.ok
    assert result.source == "none"
    assert result.warnings


def test_auto_frame_keeps_pixels_untouched():
    """自动框选只写计划，不修改源像素。"""
    img = make_page_with_tilted_sheet(-6.0)
    before = img.copy()
    analysis = analyze_image(img)
    h, w = img.shape[:2]
    auto_frame(analysis, DeskewPlan(), w, h)
    assert np.array_equal(before, img)
