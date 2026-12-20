from __future__ import annotations

import os
import time
from pathlib import Path

import cv2
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DESKEW_NO_RESUME", "1")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.batch import BatchRunner  # noqa: E402
from app.logging_setup import LogService  # noqa: E402
from app.preview import PreviewService  # noqa: E402
from app.session import SessionService  # noqa: E402
from app.settings import Settings  # noqa: E402
from core.io.decode import decode_bgr  # noqa: E402
from core.models import DeskewPlan, ExportOptions  # noqa: E402
from core.pipeline import analyze_image  # noqa: E402
from tests.synthetic import make_page_with_tilted_sheet, make_skewed_page  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="session")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture()
def settings(tmp_path):
    os.environ["DESKEW_CONFIG_DIR"] = str(tmp_path / "cfg")
    os.environ["DESKEW_DATA_DIR"] = str(tmp_path / "data")
    return Settings(path=tmp_path / "cfg" / "settings.json")


def wait_until(app, predicate, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.03)
    return False


def _sample_files(tmp_path: Path) -> Path:
    folder = tmp_path / "pages"
    folder.mkdir()
    cv2.imwrite(str(folder / "p1.jpg"),
                make_skewed_page(2.5, n_cols=10, seed=51),
                [cv2.IMWRITE_JPEG_QUALITY, 94])
    cv2.imwrite(str(folder / "p2.png"), make_skewed_page(-1.2, n_cols=12, seed=52))
    cv2.imwrite(str(folder / "p3.png"), make_page_with_tilted_sheet(-6.0))
    return folder


def test_ui_import_preview_and_controls(app, settings, tmp_path):
    log = LogService(settings)
    session = SessionService(settings)
    preview = PreviewService(session)
    batch = BatchRunner()
    window = MainWindow(settings, log, session, preview, batch)
    window.show()

    window._import_paths([str(_sample_files(tmp_path))])
    assert len(session.entries) == 3
    assert wait_until(app, lambda: all(e.analysis is not None for e in session.entries), 30)
    assert wait_until(app, lambda: window._last_payload is not None, 15)
    app.processEvents()

    entry = session.entry(0)
    assert abs(entry.plan.auto_angle_deg - (-2.5)) < 0.25
    assert "自动角" in window.auto_label.text()
    assert window.file_label.text().startswith("p1.jpg")
    assert window.list.count() == 3
    assert window.view._has_preview

    # 手动微调 0.05°，叠加在自动角上
    window._nudge(0.05)
    app.processEvents()
    assert abs(session.entry(0).plan.manual_angle_deg - 0.05) < 1e-6
    assert wait_until(app, lambda: window._last_payload is not None, 10)

    # 裁切边距滑杆（等待防抖后的预览更新）
    window.crop_slider.setValue(20)
    assert wait_until(app, lambda: window._last_payload is not None
                      and abs(window._last_payload["crop_rect"].x - 20) < 1.5, 10)
    margins = session.entry(0).plan.crop_margins
    assert margins is not None and margins.left == 20
    assert "输出" in window.output_label.text()
    window._commit_live_edit()

    # 一图一框
    from core.models import Rect
    window._on_selection_committed(Rect(100, 120, 400, 500))
    app.processEvents()
    assert session.entry(0).plan.selection is not None
    assert session.entry(0).status == "adjusted"
    window.sel_button.setChecked(True)
    window.view.set_selection(session.entry(0).plan.selection)
    app.processEvents()
    assert sum(1 for h in window.view._handles if h.isVisible()) == 8
    window.view._drag_rect = Rect(100, 120, 400, 500)
    window.view._resize_handle = 4       # 右下角
    resized = window.view._resized_rect(600, 700)
    assert abs(resized.x2 - 600) < 1e-6 and abs(resized.y2 - 700) < 1e-6
    assert resized.w >= 8 and resized.h >= 8
    window.sel_button.setChecked(False)
    sel_before = session.entry(0).plan.selection
    # 改角后框选应跟随（不丢失）
    window._nudge(0.2)
    app.processEvents()
    sel_after = session.entry(0).plan.selection
    assert sel_after is not None and sel_after != sel_before
    window._clear_selection()
    assert session.entry(0).plan.selection is None

    # 撤销/重做
    before = session.entry(0).plan
    window._nudge(0.1)
    changed = session.entry(0).plan
    assert changed != before
    window._undo()
    assert abs(session.entry(0).plan.manual_angle_deg - before.manual_angle_deg) < 1e-6
    window._redo()
    assert abs(session.entry(0).plan.manual_angle_deg - changed.manual_angle_deg) < 1e-6

    # 按住 Space 看原图 + 左右翻页
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    window.view.setFocus()
    QTest.keyPress(window.view, Qt.Key_Space)
    app.processEvents()
    assert window.view._holding_original
    QTest.keyRelease(window.view, Qt.Key_Space)
    app.processEvents()
    assert not window.view._holding_original
    QTest.keyClick(window.view, Qt.Key_Right)
    app.processEvents()
    assert session.current == 1

    # 分屏对比 + 适应 + 1:1
    window.compare_combo.setCurrentIndex(1)
    app.processEvents()
    assert window.view._mode == "split"
    window.view.zoom_actual()
    window.view.fit_view()
    window.compare_combo.setCurrentIndex(0)

    window.grab().save(str(tmp_path / "ui_main.png"))
    window.close()


def test_reconstruction_basis_banner_and_render(app, settings, tmp_path):
    log = LogService(settings)
    session = SessionService(settings)
    preview = PreviewService(session)
    batch = BatchRunner()
    window = MainWindow(settings, log, session, preview, batch)
    window.show()
    folder = _sample_files(tmp_path)
    window._import_paths([str(folder)])
    assert wait_until(app, lambda: all(e.analysis is not None for e in session.entries), 30)

    index = session.index_of(folder / "p3.png")
    assert index >= 0
    session.set_current(index)
    app.processEvents()
    analysis = session.entry(index).analysis
    assert analysis.page_frame.valid
    assert abs(analysis.page_frame.skew_deg - analysis.estimate.skew_deg) >= 1.5
    assert wait_until(app, lambda: window.rec_banner.isVisible(), 10)

    # 直接写入纸边基准计划（跳过模态确认），验证预览与紧贴几何
    plan = DeskewPlan(
        auto_angle_deg=analysis.estimate.angle_deg,
        reconstruction=True,
        reference="page",
        reconstruct_angle_deg=analysis.page_frame.angle_deg,
        reconstruct_source=analysis.page_frame.source,
    )
    window._apply_plan(plan)
    assert wait_until(app, lambda: window._last_payload is not None
                      and window._last_payload["canvas_size"][0] < 1500, 15)
    payload = window._last_payload
    assert payload["canvas_size"][0] > 800
    window.grab().save(str(tmp_path / "ui_reconstruct.png"))
    window.close()


def test_preview_pair_and_batch_export(app, settings, tmp_path):
    LogService(settings)
    session = SessionService(settings)
    preview = PreviewService(session)
    batch = BatchRunner()
    folder = _sample_files(tmp_path)
    added, errors = session.add_paths([folder])
    assert added == 3 and not errors
    entry = session.entry(0)
    bgr, _ = decode_bgr(entry.path, entry.probe)
    entry.analysis = analyze_image(bgr)

    got = {}
    preview.pairReady.connect(lambda p: got.update(p))
    plan_text = DeskewPlan(auto_angle_deg=entry.analysis.estimate.angle_deg)
    plan_page = DeskewPlan(auto_angle_deg=entry.analysis.estimate.angle_deg,
                           reconstruction=True, reference="page",
                           reconstruct_angle_deg=10.0, reconstruct_source="manual",
                           reconstruct_manual=True)
    preview.request_pair(entry, plan_text, plan_page, entry.analysis)
    assert wait_until(app, lambda: "text_image" in got, 15)
    assert got["text_image"].width() > 100

    options = ExportOptions(output_dir=str(tmp_path / "out"), format="tiff")
    done = {}
    batch.finished.connect(lambda s: done.update(s))
    assert batch.start([(i, e) for i, e in enumerate(session.entries)], options, workers=2)
    assert wait_until(app, lambda: bool(done), 60)
    assert done["ok"] == 3, done
    outputs = list((tmp_path / "out").glob("*.tif"))
    assert len(outputs) == 3
    assert all(p.with_name(p.name + ".deskew.json").exists() for p in outputs)


def test_batch_cancel_finishes_cleanly(app, settings, tmp_path):
    session = SessionService(settings)
    folder = _sample_files(tmp_path)
    added, _ = session.add_paths([folder])
    assert added == 3
    runner = BatchRunner()
    summary = {}
    runner.finished.connect(lambda s: summary.update(s))
    options = ExportOptions(output_dir=str(tmp_path / "out2"), format="png")
    tasks = [(i, e) for i, e in enumerate(session.entries)]
    assert runner.start(tasks, options, workers=1)
    app.processEvents()
    runner.cancel()
    assert wait_until(app, lambda: bool(summary), 10)
    assert summary["canceled"] >= 1
    assert summary["ok"] + summary["failed"] + summary["canceled"] == summary["total"]


def test_ui_manual_angle_normalized(app, settings, tmp_path):
    """D-11：输入 360° 应归一为 0° 并回显；90° 超出 ±45° 按边界处理并提示。"""
    log = LogService(settings)
    session = SessionService(settings)
    preview = PreviewService(session)
    batch = BatchRunner()
    window = MainWindow(settings, log, session, preview, batch)
    window.show()
    window._import_paths([str(_sample_files(tmp_path))])
    assert wait_until(app, lambda: session.entry(0) is not None
                      and session.entry(0).analysis is not None, 30)
    window.session.set_current(0)
    app.processEvents()

    window.manual_spin.setValue(360.0)
    app.processEvents()
    assert window.manual_spin.value() == 0.0
    assert session.entry(0).plan.manual_angle_deg == 0.0
    assert "归一" in window.status_label.text()

    window.manual_spin.setValue(90.0)
    app.processEvents()
    assert session.entry(0).plan.manual_angle_deg == 45.0
    assert window.manual_spin.value() == 45.0
    assert "±45" in window.status_label.text()

    window.manual_spin.setValue(12.34)
    app.processEvents()
    assert session.entry(0).plan.manual_angle_deg == pytest.approx(12.34, abs=1e-6)


def test_ui_auto_frame_boxes_whole_page(app, settings, tmp_path):
    """自动框选：框住整张纸页（含纸张留白），并显示可微调的控制点。"""
    log = LogService(settings)
    session = SessionService(settings)
    window = MainWindow(settings, log, session, PreviewService(session), BatchRunner())
    window.show()

    folder = tmp_path / "sheet"
    folder.mkdir()
    cv2.imwrite(str(folder / "sheet.png"), make_page_with_tilted_sheet(-6.0))
    window._import_paths([str(folder)])
    assert wait_until(app, lambda: session.entry(0) is not None
                      and session.entry(0).analysis is not None, 30)
    assert wait_until(app, lambda: window._last_payload is not None, 15)
    entry = session.entry(0)
    assert entry.plan.selection is None      # 默认不裁切

    window._auto_frame()
    app.processEvents()
    entry = session.entry(0)
    selection = entry.plan.selection
    assert selection is not None
    assert window.sel_button.isChecked()
    assert window.frame_hint.isVisible()
    assert "纸页外边界" in window.frame_hint.text()
    assert entry.status == "adjusted"

    # 框明显大于内容外接框：包含纸张留白，而不是只框文字
    from core.geometry.matrix import apply_points
    from core.render.warp import canvas_geometry
    width, height = entry.probe.width, entry.probe.height
    matrix, (canvas_w, canvas_h), _ = canvas_geometry(
        width, height, entry.plan, entry.analysis.content_bbox)
    bx, by, bw, bh = entry.analysis.content_bbox
    content = apply_points(matrix, [(bx, by), (bx + bw, by),
                                    (bx + bw, by + bh), (bx, by + bh)])
    cx0, cy0 = content.min(axis=0)
    cx1, cy1 = content.max(axis=0)
    assert selection.x < cx0 and selection.y < cy0
    assert selection.x2 > cx1 and selection.y2 > cy1
    assert selection.w > (cx1 - cx0) * 1.04 and selection.h > (cy1 - cy0) * 1.04
    assert selection.x >= 0 and selection.y >= 0
    assert selection.x2 <= canvas_w + 1e-6 and selection.y2 <= canvas_h + 1e-6

    # 打开控制点，便于立即微调四角
    assert sum(1 for handle in window.view._handles if handle.isVisible()) == 8
    assert wait_until(app, lambda: window._last_payload is not None
                      and abs(window._last_payload["crop_rect"].w - selection.w) < 2, 10)

    window._clear_selection()
    app.processEvents()
    assert session.entry(0).plan.selection is None
    assert not window.frame_hint.isVisible()
    window.close()


def test_ui_import_reports_pdf(app, settings, tmp_path, monkeypatch):
    """D-10：文件夹里的 PDF 必须明确提示并写日志，不能静默跳过。"""
    captured: dict = {}
    monkeypatch.setattr("ui.main_window.QMessageBox.warning",
                        lambda *a, **k: captured.setdefault("text", a[2] if len(a) > 2 else ""))
    folder = _sample_files(tmp_path)
    (folder / "scan.pdf").write_bytes(b"%PDF-1.4\n% fake\n")

    log = LogService(settings)
    session = SessionService(settings)
    window = MainWindow(settings, log, session, PreviewService(session), BatchRunner())
    window.show()
    window._import_paths([str(folder)])
    assert len(session.entries) == 3
    text = captured.get("text", "")
    assert "scan.pdf" in text and "不支持" in text
    warns = [r for r in log.records("WARN") if r.get("action") == "导入失败"]
    assert any("E_IMPORT_UNSUPPORTED" in (r.get("error") or "") for r in warns)
