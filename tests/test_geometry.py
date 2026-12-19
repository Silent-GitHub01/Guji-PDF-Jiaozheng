from __future__ import annotations


import numpy as np

from core.geometry.canvas import expanded_size
from core.geometry.crop_guard import content_warning, margin_rect
from core.geometry.matrix import (apply_points, corners_inside, plan_matrix,
                                  scale_matrix)
from core.models import CropMargins, Rect


def test_expanded_size_known_values():
    # 架构 §6.4 实测：1240x1754 在 3° 下 1331x1817
    assert expanded_size(1240, 1754, 3.0) == (1331, 1817)
    assert expanded_size(1240, 1754, 7.5) == (1459, 1901)
    assert expanded_size(1240, 1754, -12.0) == (1578, 1974)
    assert expanded_size(1240, 1754, 30.0) == (1951, 2140)
    assert expanded_size(1000, 2000, 0.0) == (1000, 2000)


def test_no_crop_invariant_all_angles():
    w, h = 1240, 1754
    for angle in np.arange(-30, 30.01, 0.37):
        out_w, out_h = expanded_size(w, h, float(angle))
        m = plan_matrix(w, h, float(angle))
        assert corners_inside(m, w, h, out_w, out_h, tol=0.01), angle
        # 源图包围盒的所有边采样点也必须在内
        pts = np.array([[x, 0] for x in range(0, w, 50)]
                       + [[x, h] for x in range(0, w, 50)]
                       + [[0, y] for y in range(0, h, 50)]
                       + [[w, y] for y in range(0, h, 50)], dtype=np.float64)
        out = apply_points(m, pts)
        assert out[:, 0].min() >= -0.01 and out[:, 0].max() <= out_w + 0.01
        assert out[:, 1].min() >= -0.01 and out[:, 1].max() <= out_h + 0.01


def test_manual_001_changes_matrix():
    m0 = plan_matrix(2480, 3508, 0.0)
    m1 = plan_matrix(2480, 3508, 0.01)
    assert not np.allclose(m0, m1)
    # 角点位移应约为 0.3~0.5px
    p0 = apply_points(m0, np.array([[2480, 3508]]))
    p1 = apply_points(m1, np.array([[2480, 3508]]))
    shift = float(np.linalg.norm(p0 - p1))
    assert 0.1 < shift < 1.5


def test_scale_matrix_consistency():
    w, h = 1200, 1600
    m = plan_matrix(w, h, 3.7)
    s = 0.5
    ms = scale_matrix(m, s)
    p = apply_points(m, np.array([[100, 200]]))[0] * s
    q = apply_points(ms, np.array([[100, 200]]))[0]
    assert np.allclose(p, q, atol=1e-6)


def test_crop_margins_guarded_to_canvas():
    rect = margin_rect(1000, 1200, CropMargins(10, 20, 30, 40))
    assert rect == Rect(10, 20, 960, 1140)
    rect2 = margin_rect(100, 100, CropMargins(500, 500, 500, 500))
    assert rect2.w >= 8 and rect2.h >= 8
    assert rect2.x >= 0 and rect2.y >= 0


def test_content_warning():
    rect = Rect(10, 10, 800, 800)
    assert content_warning(rect, (20, 20, 100, 100)) is None
    assert content_warning(rect, (5, 20, 100, 100)) is not None
    assert content_warning(rect, None) is None
