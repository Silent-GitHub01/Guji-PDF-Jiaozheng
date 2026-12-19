"""验收缺陷回归（D-01 / D-02 / D-04 / D-05 / D-06 / D-13）。

每个用例对应 TEST_REPORT.md 第 5 节的一条缺陷，独立可跑，不依赖 tests/samples。
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import cv2
import pytest

from app.session import SessionService
from app.settings import Settings
from core.estimate.confidence import column_policy
from core.geometry.angles import normalize_manual_angle
from core.io.decode import decode_bgr
from core.io.export import canonicalize_tiff, encode_image, render_and_export
from core.io.probe import probe_image
from core.models import DeskewPlan, ExportOptions
from core.pipeline import analyze_image
from tests.synthetic import (find_cjk_font, make_double_page, make_page,
                             make_skewed_page, make_text_page)


# ---------------------------------------------------------------------------
# D-02（S1）极端 ±30°：必须报真实角度、超范围、拒绝自动应用
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("truth", [30.0, -30.0])
def test_extreme_angle_reports_truth_and_refuses(truth):
    img = make_skewed_page(truth, n_cols=10, seed=23)
    est = analyze_image(img).estimate
    # 真实角度±1° 内（不再把边界内的伪峰 -14.6° 当结果）
    assert abs(est.skew_deg - truth) < 1.0, est
    assert est.out_of_range is True
    assert est.applied is False
    assert est.confidence <= 0.3
    assert any("±20°" in w and "手动" in w for w in est.warnings), est.warnings


def test_in_range_angle_still_applies():
    img = make_skewed_page(12.0, n_cols=10, seed=24)
    est = analyze_image(img).estimate
    assert est.out_of_range is False
    assert est.applied is True
    assert abs(est.skew_deg - 12.0) < 0.4, est


# ---------------------------------------------------------------------------
# D-01 稀疏 2~3 列：低置信拦截 + 明确提示
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("n_cols", [2, 3])
def test_sparse_two_or_three_columns_blocked(n_cols):
    img = make_skewed_page(3.7, n_cols=n_cols, seed=31)
    est = analyze_image(img).estimate
    assert est.n_columns <= 3, est
    assert est.confidence < 0.4, est
    assert est.applied is False
    assert est.needs_review is True
    assert est.review_reasons
    assert any("文字列" in w for w in est.warnings), est.warnings


# ---------------------------------------------------------------------------
# D-04 5 列黄标 / 6 列多栏提示
# ---------------------------------------------------------------------------

def test_five_columns_needs_review_but_still_applied():
    if find_cjk_font() is None:
        pytest.skip("缺少 CJK 字体，跳过 5 列黄标用例")
    est = analyze_image(make_text_page(n_cols=5)).estimate
    assert est.n_columns == 5, est
    assert est.applied is True
    assert est.needs_review is True
    assert any("5 条文字列" in w for w in est.warnings), est.warnings


def test_column_policy_levels():
    assert column_policy(2)[:2] == (0.36, True)
    assert column_policy(3)[:2] == (0.36, True)
    assert column_policy(5)[1] is True and column_policy(5)[0] is None
    assert column_policy(6)[1] is False and "6 条文字列" in (column_policy(6)[2] or "")
    assert column_policy(12) == (None, False, None)


def test_six_column_page_has_multi_column_note():
    if find_cjk_font() is None:
        pytest.skip("缺少 CJK 字体，跳过 6 列提示用例")
    est = analyze_image(make_text_page(n_cols=6)).estimate
    assert est.n_columns == 6, est
    assert est.applied is True
    assert any("6 条文字列" in w for w in est.warnings), est.warnings


# ---------------------------------------------------------------------------
# D-05 双页同扫：检测中缝、建议拆分、不自动应用
# ---------------------------------------------------------------------------

def test_double_page_detected_and_not_applied():
    est = analyze_image(make_double_page()).estimate
    assert est.layout == "double_page"
    assert est.needs_review is True
    assert est.applied is False
    assert any("双页" in w and "拆分" in w for w in est.warnings), est.warnings


def test_single_page_not_flagged_as_double():
    est = analyze_image(make_page(n_cols=10, seed=41)).estimate
    assert est.layout == "single"
    assert est.needs_review is False
    assert est.applied is True


# ---------------------------------------------------------------------------
# D-06 横放 90° / 倒置 180°：方向异常提示、不自动翻转
# ---------------------------------------------------------------------------

def test_sideways_page_flagged():
    page = make_page(n_cols=10, seed=42)
    est = analyze_image(cv2.rotate(page, cv2.ROTATE_90_CLOCKWISE)).estimate
    assert est.layout == "sideways"
    assert est.applied is False
    assert any("横放" in w for w in est.warnings), est.warnings


def test_upside_down_page_flagged():
    if find_cjk_font() is None:
        pytest.skip("缺少 CJK 字体，跳过倒置字形用例")
    page = make_text_page(n_cols=12)
    upright = analyze_image(page).estimate
    assert upright.layout == "single"
    flipped = analyze_image(cv2.rotate(page, cv2.ROTATE_180)).estimate
    assert flipped.layout == "upside_down", flipped
    assert flipped.applied is False
    assert any("倒置" in w for w in flipped.warnings), flipped.warnings


# ---------------------------------------------------------------------------
# D-13 TIFF LZW 导出确定性（逐字节一致，且与文件路径无关）
# ---------------------------------------------------------------------------

def _export_tiff(src_path, out_dir) -> bytes:
    probe = probe_image(src_path)
    bgr, _ = decode_bgr(src_path, probe)
    analysis = analyze_image(bgr)
    plan = DeskewPlan(auto_angle_deg=analysis.estimate.angle_deg)
    opts = ExportOptions(output_dir=str(out_dir), format="tiff", suffix="",
                         on_exists="overwrite", write_sidecar=False)
    outcome = render_and_export(bgr, src_path, probe, plan, analysis, opts)
    return outcome.path.read_bytes()


def test_tiff_lzw_export_is_byte_deterministic(tmp_path):
    src = tmp_path / "page.png"
    cv2.imwrite(str(src), make_skewed_page(2.5, n_cols=10, seed=51))
    first = _export_tiff(src, tmp_path / "a")
    second = _export_tiff(src, tmp_path / "b")
    assert len(first) > 1024
    assert hashlib.sha256(first).digest() == hashlib.sha256(second).digest()

    # 换目录/换文件名后仍应逐字节一致（补边纸纹种子不依赖路径）
    moved_dir = tmp_path / "moved"
    moved_dir.mkdir()
    moved = moved_dir / "renamed.png"
    shutil.copyfile(src, moved)
    third = _export_tiff(moved, tmp_path / "c")
    assert hashlib.sha256(first).digest() == hashlib.sha256(third).digest()


def test_tiff_keeps_lzw_and_fixed_metadata(tmp_path):
    from PIL import Image
    src = tmp_path / "page.png"
    cv2.imwrite(str(src), make_page(n_cols=10, seed=52))
    data = _export_tiff(src, tmp_path / "out")
    path = next((tmp_path / "out").glob("*.tif"))
    with Image.open(path) as img:
        assert img.info.get("compression") == "tiff_lzw"
        tags = getattr(img, "tag_v2", {})
        assert tags.get(305) == "Deskew Studio MVP"      # Software 为常量
        assert 306 not in tags                            # 不写 DateTime
    assert data


# ---------------------------------------------------------------------------
# 会话状态：低置信 / 待复核 / 未自动应用
# ---------------------------------------------------------------------------

@pytest.fixture()
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKEW_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DESKEW_DATA_DIR", str(tmp_path / "data"))
    return Settings(path=tmp_path / "cfg" / "settings.json")


def _session_with(tmp_path, settings, img, name="p.png"):
    src = tmp_path / name
    cv2.imwrite(str(src), img)
    session = SessionService(settings)
    added, errors = session.add_paths([src])
    assert added == 1 and not errors
    bgr, _ = decode_bgr(src)
    session.apply_analysis(0, analyze_image(bgr, str(src)))
    return session


def test_session_marks_sparse_review_and_does_not_apply(tmp_path, settings):
    session = _session_with(tmp_path, settings, make_skewed_page(3.7, n_cols=3, seed=33))
    entry = session.entry(0)
    assert entry.status == "low_confidence"
    assert entry.plan.auto_angle_deg == 0.0
    assert entry.needs_review is True


def test_session_marks_five_columns_as_review(tmp_path, settings):
    if find_cjk_font() is None:
        pytest.skip("缺少 CJK 字体，跳过 5 列会话状态用例")
    session = _session_with(tmp_path, settings, make_text_page(n_cols=5))
    entry = session.entry(0)
    assert entry.status == "review"
    # 5 列仍需自动应用（只是黄标复核）
    assert entry.estimate.applied is True
    assert entry.plan.auto_angle_deg == pytest.approx(entry.estimate.angle_deg, abs=0.02)


# ---------------------------------------------------------------------------
# D-10 不支持的格式（PDF 等）：必须显式列出，不静默跳过
# ---------------------------------------------------------------------------

def test_folder_import_reports_unsupported_formats(tmp_path, settings):
    folder = tmp_path / "batch"
    folder.mkdir()
    cv2.imwrite(str(folder / "page.png"), make_skewed_page(2.0, n_cols=10, seed=71))
    (folder / "scan.pdf").write_bytes(b"%PDF-1.4\n% fake\n")
    (folder / "thumb.webp").write_bytes(b"RIFF0000WEBP")
    session = SessionService(settings)
    added, errors = session.add_paths([folder])
    assert added == 1
    by_name = {Path(p).name: msg for p, msg in errors}
    assert set(by_name) == {"scan.pdf", "thumb.webp"}
    assert by_name["scan.pdf"].startswith("E_IMPORT_UNSUPPORTED")
    assert "PDF" in by_name["scan.pdf"] and "不支持" in by_name["scan.pdf"]
    assert len(session.entries) == 1              # 不把 PDF 当成页加入


def test_explicit_pdf_import_reports_error(tmp_path, settings):
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    session = SessionService(settings)
    added, errors = session.add_paths([pdf])
    assert added == 0 and len(errors) == 1
    assert errors[0][1].startswith("E_IMPORT_UNSUPPORTED")


# ---------------------------------------------------------------------------
# D-11 手动角归一化：360 → 0，界面显示归一后的值
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected,changed,clamped", [
    (360.0, 0.0, True, False),
    (-360.0, 0.0, True, False),
    (359.99, -0.01, True, False),
    (270.0, -45.0, True, True),      # 等效 -90°，超出 ±45° 按边界处理
    (90.0, 45.0, True, True),
    (-180.0, -45.0, True, True),
    (12.34, 12.34, False, False),
    (-3.7, -3.7, False, False),
])
def test_manual_angle_normalization(raw, expected, changed, clamped):
    value, wrapped, clipped = normalize_manual_angle(raw)
    assert value == pytest.approx(expected, abs=1e-9)
    assert wrapped is changed
    assert clipped is clamped


# ---------------------------------------------------------------------------
# D-13 TIFF LZW：strip 尾部填充字节必须确定（不能来自未初始化内存）
# ---------------------------------------------------------------------------

def _tiff_gaps(data: bytes) -> list[tuple[int, int]]:
    """返回 TIFF 中不属于头/IFD/标签数组/像素 strip 的字节区间。"""
    bo = "little" if data[:2] == b"II" else "big"
    ifd = int.from_bytes(data[4:8], bo)
    covered = [(0, 8)]
    strips = []
    seen = set()
    while ifd and ifd not in seen:
        seen.add(ifd)
        n = int.from_bytes(data[ifd:ifd + 2], bo)
        end = ifd + 2 + n * 12 + 4
        covered.append((ifd, end))
        tags = {}
        for i in range(n):
            o = ifd + 2 + i * 12
            tag = int.from_bytes(data[o:o + 2], bo)
            typ = int.from_bytes(data[o + 2:o + 4], bo)
            cnt = int.from_bytes(data[o + 4:o + 8], bo)
            size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}.get(typ, 1) * cnt
            if size > 4:
                vo = int.from_bytes(data[o + 8:o + 12], bo)
                covered.append((vo, vo + size))
                tags[tag] = (typ, cnt, vo)
            else:
                tags[tag] = (typ, cnt, o + 8)
        if 273 in tags and 279 in tags:
            def vals(t):
                typ, cnt, vo = t
                if typ == 3:
                    return [int.from_bytes(data[vo + i:vo + i + 2], bo) for i in range(0, 2 * cnt, 2)]
                return [int.from_bytes(data[vo + i:vo + i + 4], bo) for i in range(0, 4 * cnt, 4)]
            strips.append((vals(tags[273]), vals(tags[279])))
        ifd = int.from_bytes(data[end - 4:end], bo)
    for offs, cnts in strips:
        for o, c in zip(offs, cnts):
            covered.append((o, o + c))
    covered.sort()
    gaps, cur = [], 0
    for a, b in covered:
        if a > cur:
            gaps.append((cur, a))
        cur = max(cur, b)
    if cur < len(data):
        gaps.append((cur, len(data)))
    return gaps


def test_tiff_padding_bytes_are_canonicalized(tmp_path):
    from PIL import Image
    import io
    import numpy as np
    # 该尺寸/内容组合下 libtiff 会在最后一个 strip 后多写 1 个填充字节
    rng = np.random.default_rng(5)
    img = (rng.normal(128, 40, (900, 1270, 3))).clip(0, 255).astype(np.uint8)
    data = encode_image(img, "tiff", ExportOptions(format="tiff"), (300.0, 300.0), None)
    gaps = _tiff_gaps(data)
    if not gaps:
        pytest.skip("当前 Pillow/libtiff 未产生 strip 尾部填充字节，跳过填充用例")
    assert all(data[a:b] == b"\x00" * (b - a) for a, b in gaps)
    # 模拟 libtiff 写入未初始化内存：污染填充字节后再规范化，应回到同样的字节
    dirty = bytearray(data)
    for a, b in gaps:
        dirty[a:b] = b"\xab" * (b - a)
    assert bytes(dirty) != data
    fixed = canonicalize_tiff(bytes(dirty))
    assert fixed == data
    with Image.open(io.BytesIO(fixed)) as im:
        assert im.size == (img.shape[1], img.shape[0])
        assert im.info.get("compression") == "tiff_lzw"
        assert np.array_equal(np.asarray(im), img[..., ::-1])   # 像素不受影响


def test_tiff_export_identical_across_processes(tmp_path):
    """独立进程各导出一次，逐字节一致（覆盖 D-13 的跨进程 1 字节差异）。"""
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    src = tmp_path / "page.png"
    cv2.imwrite(str(src), make_skewed_page(2.0, n_cols=10, seed=54))
    script = tmp_path / "export_once.py"
    script.write_text(
        "import sys\n"
        f"sys.path.insert(0, r'{root}')\n"
        "import hashlib\n"
        "from pathlib import Path\n"
        "from core.io.decode import decode_bgr\n"
        "from core.io.probe import probe_image\n"
        "from core.pipeline import analyze_image\n"
        "from core.io.export import render_and_export\n"
        "from core.models import DeskewPlan, ExportOptions\n"
        "src = Path(sys.argv[1]); out = Path(sys.argv[2])\n"
        "probe = probe_image(src)\n"
        "bgr, _ = decode_bgr(src, probe)\n"
        "a = analyze_image(bgr, str(src))\n"
        "plan = DeskewPlan(auto_angle_deg=a.estimate.angle_deg)\n"
        "opts = ExportOptions(output_dir=str(out), format='tiff', suffix='', on_exists='overwrite')\n"
        "oc = render_and_export(bgr, src, probe, plan, a, opts)\n"
        "print(hashlib.sha256(oc.path.read_bytes()).hexdigest())\n",
        encoding="utf-8",
    )
    hashes = []
    for name in ("r1", "r2"):
        result = subprocess.run([sys.executable, str(script), str(src), str(tmp_path / name)],
                                capture_output=True, text=True, timeout=300)
        assert result.returncode == 0, result.stderr[-800:]
        hashes.append(result.stdout.strip())
    assert hashes[0] == hashes[1]
