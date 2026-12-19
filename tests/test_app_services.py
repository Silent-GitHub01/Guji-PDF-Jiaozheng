from __future__ import annotations

import json

import cv2
import pytest

from app.logging_setup import LogService
from app.session import SessionService
from app.settings import Settings
from core.io.decode import decode_bgr
from core.io.export import render_and_export
from core.io.probe import probe_image
from core.models import DeskewPlan, ExportOptions
from core.pipeline import analyze_image
from tests.synthetic import make_page


@pytest.fixture()
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKEW_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DESKEW_DATA_DIR", str(tmp_path / "data"))
    return Settings(path=tmp_path / "cfg" / "settings.json")


def test_settings_roundtrip(settings, tmp_path):
    settings.set("export", "format", "tiff")
    settings.set_shortcut("angle_plus", "Ctrl+Alt+P")
    settings.save()
    loaded = Settings(path=tmp_path / "cfg" / "settings.json")
    assert loaded.get("export", "format") == "tiff"
    assert loaded.shortcut("angle_plus") == "Ctrl+Alt+P"
    assert loaded.export_options().format == "tiff"


def test_log_jsonl_and_csv(settings, tmp_path):
    log = LogService(settings)
    log.log("测角", file="a.jpg", auto_angle=-1.234, confidence=0.88,
            elapsed_ms=120.5, result="projection+structure")
    log.log("导出失败", level="ERROR", error="E_IO: 磁盘写入失败")
    files = list(settings.log_dir().glob("app-*.jsonl"))
    assert files
    lines = files[0].read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["action"] == "测角"
    csv_path = log.export_csv(tmp_path / "logs.csv")
    raw = csv_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "测角" in text and "E_IO" in text


def test_session_persist_plan_and_resume(settings, tmp_path):
    src = tmp_path / "page.png"
    cv2.imwrite(str(src), make_page(n_cols=8, seed=91))
    session = SessionService(settings)
    added, errors = session.add_paths([src])
    assert added == 1 and not errors
    plan = DeskewPlan(auto_angle_deg=-2.0, manual_angle_deg=0.07,
                      reconstruct_margin=0.02)
    session.set_plan(0, plan)
    session.save_session()
    assert settings.session_path().exists()

    restored = SessionService(settings)
    count = restored.load_session()
    assert count == 1
    loaded = restored.entry(0)
    assert loaded is not None
    assert abs(loaded.plan.manual_angle_deg - 0.07) < 1e-9
    assert abs(loaded.plan.auto_angle_deg + 2.0) < 1e-9


def test_export_collision_rename_and_skip(tmp_path, settings):
    src = tmp_path / "p.png"
    cv2.imwrite(str(src), make_page(n_cols=8, seed=92))
    probe = probe_image(src)
    bgr, _ = decode_bgr(src, probe)
    analysis = analyze_image(bgr)
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)
    opts = ExportOptions(output_dir=str(tmp_path / "out"), format="png",
                         suffix="", on_exists="rename")
    first = render_and_export(bgr, src, probe, plan, analysis, opts)
    second = render_and_export(bgr, src, probe, plan, analysis, opts)
    assert first.path.name == "p.png"
    assert second.path.name == "p_1.png"

    skip_opts = ExportOptions(output_dir=str(tmp_path / "out"), format="png",
                              suffix="", on_exists="skip")
    skipped = render_and_export(bgr, src, probe, plan, analysis, skip_opts)
    assert skipped.skipped is True
