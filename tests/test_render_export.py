from __future__ import annotations

import hashlib
from pathlib import Path

import cv2
import numpy as np

from core.io.decode import decode_bgr
from core.io.export import render_and_export
from core.io.probe import probe_image
from core.models import CropMargins, DeskewPlan, ExportOptions
from core.pipeline import analyze_image
from core.render.warp import (canvas_to_export, context_from_analysis,
                              render_canvas, render_export)
from tests.synthetic import (add_corner_markers, make_page,
                             make_page_with_tilted_sheet, rotate_expand)


def _ctx(img, path="synthetic.png"):
    analysis = analyze_image(img)
    return analysis, context_from_analysis(analysis)


def test_render_no_crop_and_markers():
    img = make_page(n_cols=10, seed=31)
    markers = add_corner_markers(img)
    analysis, ctx = _ctx(img)
    plan = DeskewPlan(auto_angle_deg=8.0)
    result = render_export(img, plan, ctx)
    m = result.matrix
    for name, (x, y) in markers.items():
        p = m @ np.array([x, y, 1.0])
        px, py = int(round(p[0])), int(round(p[1]))
        assert 0 <= px < result.output_size[0]
        assert 0 <= py < result.output_size[1]
        patch = result.image[max(0, py - 6):py + 7, max(0, px - 6):px + 7]
        assert patch.size > 0
        # 红标记（BGR）应仍然存在
        assert np.any((patch[:, :, 2] > 150) & (patch[:, :, 1] < 120)), name
    # 画布应大于等于扩展尺寸
    exp_w, exp_h = int(result.output_size[0]), int(result.output_size[1])
    assert exp_w >= 1000 and exp_h >= 1500


def test_render_fill_uses_paper_color():
    img = make_page(n_cols=8, seed=32)
    analysis, ctx = _ctx(img)
    plan = DeskewPlan(auto_angle_deg=12.0)
    result = render_export(img, plan, ctx)
    h, w = result.image.shape[:2]
    # 左上角必为补边区域
    corner = result.image[2:12, 2:12].reshape(-1, 3).mean(axis=0)
    paper = np.array(analysis.paper_bgr, dtype=np.float64)
    assert np.abs(corner - paper).max() < 15


def test_render_preview_matches_export_geometry():
    img = make_page(n_cols=10, seed=33)
    analysis, ctx = _ctx(img)
    plan = DeskewPlan(auto_angle_deg=-4.3, manual_angle_deg=0.07)
    canvas = render_canvas(img, plan, ctx, scale=0.5, preview=True)
    export = render_export(img, plan, ctx)
    resized = cv2.resize(export.image, (canvas.image.shape[1], canvas.image.shape[0]),
                         interpolation=cv2.INTER_AREA)
    diff = np.abs(resized.astype(np.int16) - canvas.image.astype(np.int16))
    assert diff.mean() < 8.0
    assert abs(canvas.canvas_size[0] - export.output_size[0]) <= 2


def test_reconstruction_tight_canvas_contains_content():
    img = make_page_with_tilted_sheet(-6.0)
    analysis, ctx = _ctx(img)
    assert analysis.page_frame.source == "outline"
    plan = DeskewPlan(
        auto_angle_deg=0.0,
        reconstruction=True,
        reference="page",
        reconstruct_angle_deg=analysis.page_frame.angle_deg,
        reconstruct_source="outline",
    )
    canvas = render_canvas(img, plan, ctx, scale=1.0)
    result = canvas_to_export(canvas, plan)
    assert canvas.warnings == () or all("未能" not in w for w in canvas.warnings)
    bbox = ctx.content_bbox
    assert bbox is not None
    # 内容框应完整落在输出画布内
    x, y, w, h = bbox
    from core.geometry.matrix import apply_points
    pts = apply_points(result.matrix, np.array([[x, y], [x + w, y], [x, y + h], [x + w, y + h]]))
    assert pts[:, 0].min() >= -1.5 and pts[:, 1].min() >= -1.5
    assert pts[:, 0].max() <= result.output_size[0] + 1.5
    assert pts[:, 1].max() <= result.output_size[1] + 1.5
    # 紧贴：输出尺寸接近内容框尺寸（旋转后），远小于普通外扩画布
    normal = render_export(img, DeskewPlan(auto_angle_deg=plan.reconstruct_angle_deg), ctx)
    assert result.output_size[0] * result.output_size[1] < normal.output_size[0] * normal.output_size[1]


def test_crop_margins_and_selection(tmp_path):
    img = make_page(n_cols=10, seed=34)
    _, ctx = _ctx(img)
    plan = DeskewPlan(auto_angle_deg=0.0, crop_margins=CropMargins(20, 30, 40, 50))
    result = render_export(img, plan, ctx)
    assert result.output_size == (img.shape[1] - 60, img.shape[0] - 80)


def test_export_tiff_lzw_atomic_sidecar(tmp_path: Path):
    img = rotate_expand(make_page(n_cols=10, seed=35), 3.0)
    src = tmp_path / "page.jpg"
    cv2.imwrite(str(src), img, [cv2.IMWRITE_JPEG_QUALITY, 95])
    before = hashlib.sha1(src.read_bytes()).hexdigest()

    probe = probe_image(src)
    bgr, _ = decode_bgr(src, probe)
    analysis = analyze_image(bgr)
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)
    options = ExportOptions(output_dir=str(tmp_path / "out"), format="tiff", tiff_lzw=True)
    out = render_and_export(bgr, src, probe, plan, analysis, options)

    assert out.path.exists() and out.path.suffix == ".tif"
    assert out.path.stat().st_size > 1000
    assert out.sidecar is not None and out.sidecar.exists()
    # 原子写：无残留临时文件
    assert not list(out.path.parent.glob(".*.tmp-*"))
    # 原图未被修改
    assert hashlib.sha1(src.read_bytes()).hexdigest() == before
    # LZW 压缩标签 259 = 5
    from PIL import Image
    with Image.open(out.path) as saved:
        assert saved.tag_v2.get(259) == 5
        assert saved.mode == "RGB"
    # 输出可解码，画布只扩不缩，DPI 补齐为 300
    new_probe = probe_image(out.path)
    assert new_probe.width >= probe.width and new_probe.height >= probe.height
    assert new_probe.dpi is not None and abs(new_probe.dpi[0] - 300) < 1
    side = out.sidecar.read_text(encoding="utf-8")
    assert "auto_angle_deg" in side and "plan" in side


def test_export_never_overwrites_source(tmp_path: Path):
    img = make_page(n_cols=6, seed=36)
    src = tmp_path / "same.png"
    cv2.imwrite(str(src), img)
    probe = probe_image(src)
    bgr, _ = decode_bgr(src, probe)
    analysis = analyze_image(bgr)
    plan = DeskewPlan()
    options = ExportOptions(output_dir=str(tmp_path), format="png", suffix="")
    out = render_and_export(bgr, src, probe, plan, analysis, options)
    assert out.path != src
    assert src.exists()
