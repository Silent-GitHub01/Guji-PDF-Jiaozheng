"""导出：保持原格式（默认）/ TIFF LZW / JPEG / PNG，原子写，绝不覆盖源文件。"""

from __future__ import annotations

import io
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from core.errors import (E_DISK_FULL, E_IO, E_NO_PERM,
                         DeskewError)
from core.io.sidecar import write_sidecar
from core.models import (DeskewPlan, ExportOptions, ImageProbe, PageAnalysis)

_FMT_EXT = {"tiff": ".tif", "jpeg": ".jpg", "png": ".png", "bmp": ".bmp"}

# 固定元数据：只写常量标签，不写时间戳/机器名/临时路径等可变信息，
# 保证同输入同参数两次导出逐字节一致（AC-11 / 验收 D-13）。
_TIFF_FIXED_TAGS = {305: "Deskew Studio MVP"}   # 305 = Software


@dataclass
class ExportOutcome:
    path: Path
    sidecar: Path | None
    skipped: bool = False
    elapsed_ms: float = 0.0


def target_format(source_format: str, options: ExportOptions) -> str:
    if options.format == "keep":
        fmt = source_format.lower()
        return "tiff" if fmt in ("tif", "tiff") else ("jpeg" if fmt == "jpg" else fmt)
    return options.format


def target_extension(source_path: Path, fmt: str) -> str:
    if fmt == "tiff":
        return ".tif"
    if fmt == "jpeg":
        return ".jpg"
    if fmt == "png":
        return ".png"
    if fmt == "bmp":
        return ".bmp"
    return source_path.suffix.lower() or ".tif"


def default_output_dir(source: Path) -> Path:
    return source.parent / "deskew_out"


def resolve_output_path(source: Path, fmt: str, options: ExportOptions) -> Path:
    out_dir = Path(options.output_dir) if options.output_dir else default_output_dir(source)
    ext = target_extension(source, fmt) if options.format != "keep" else source.suffix
    suffix = options.suffix if options.suffix is not None else "_deskew"
    base = source.stem + suffix
    candidate = out_dir / f"{base}{ext}"
    if candidate.resolve() == source.resolve():
        candidate = out_dir / f"{base}_out{ext}"
    if not candidate.exists():
        return candidate
    if options.on_exists in ("overwrite", "skip"):
        return candidate
    seq = 1
    while True:
        cand = out_dir / f"{base}_{seq}{ext}"
        if not cand.exists() and cand.resolve() != source.resolve():
            return cand
        seq += 1


def encode_image(bgr: np.ndarray, fmt: str, options: ExportOptions,
                 dpi: tuple[float, float] | None, icc: bytes | None) -> bytes:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    image = Image.fromarray(rgb)
    buf = io.BytesIO()
    kwargs: dict = {}
    if fmt == "tiff":
        kwargs["format"] = "TIFF"
        if options.tiff_lzw:
            kwargs["compression"] = "tiff_lzw"
        if dpi:
            kwargs["dpi"] = dpi
        kwargs["tiffinfo"] = dict(_TIFF_FIXED_TAGS)
    elif fmt == "jpeg":
        kwargs["format"] = "JPEG"
        kwargs["quality"] = int(max(50, min(100, options.jpeg_quality)))
        kwargs["subsampling"] = 0
        kwargs["optimize"] = True
        if dpi:
            kwargs["dpi"] = dpi
    elif fmt == "png":
        kwargs["format"] = "PNG"
        kwargs["compress_level"] = 6
        if dpi:
            kwargs["dpi"] = dpi
    elif fmt == "bmp":
        kwargs["format"] = "BMP"
    else:
        raise DeskewError(E_IO, f"不支持的导出格式：{fmt}")
    if icc and fmt in ("tiff", "jpeg", "png"):
        kwargs["icc_profile"] = icc
    image.save(buf, **kwargs)
    data = buf.getvalue()
    if fmt == "tiff":
        # libtiff 会在最后一个 strip 之后多写 1 字节填充，其内容来自未初始化内存，
        # 跨进程可能不同（验收 D-13：10/24 个文件差 1 字节，但像素一致）。
        # 这里把所有「结构之外」的字节统一置 0，使容器尾部也确定。
        data = canonicalize_tiff(data)
    return data


_IFD_ENTRY_SIZE = 12
_TIFF_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_TAG_STRIP_OFFSETS = 273
_TAG_STRIP_COUNTS = 279
_TAG_TILE_OFFSETS = 324
_TAG_TILE_COUNTS = 325


def canonicalize_tiff(data: bytes) -> bytes:
    """把 TIFF 中不属于任何结构（头/IFD/标签数组/像素 strip）的填充字节置 0。

    解析失败时原样返回，绝不破坏可解码性；像素数据与标签内容一律不动。
    """
    if len(data) < 8:
        return data
    try:
        bo = "little" if data[:2] == b"II" else "big"
        magic = int.from_bytes(data[2:4], bo)
        if magic != 42:
            return data
        ifd = int.from_bytes(data[4:8], bo)
        covered: list[tuple[int, int]] = [(0, 8)]
        strip_arrays: list[tuple[list[int], list[int]]] = []
        seen: set[int] = set()
        while ifd and ifd not in seen and ifd + 2 <= len(data):
            seen.add(ifd)
            count = int.from_bytes(data[ifd:ifd + 2], bo)
            end = ifd + 2 + count * _IFD_ENTRY_SIZE + 4
            if end > len(data):
                return data
            covered.append((ifd, end))
            tags: dict[int, tuple[int, int, int]] = {}
            for i in range(count):
                off = ifd + 2 + i * _IFD_ENTRY_SIZE
                tag = int.from_bytes(data[off:off + 2], bo)
                typ = int.from_bytes(data[off + 2:off + 4], bo)
                cnt = int.from_bytes(data[off + 4:off + 8], bo)
                size = _TIFF_TYPE_SIZE.get(typ, 1) * cnt
                if size > 4:
                    voff = int.from_bytes(data[off + 8:off + 12], bo)
                    if voff + size > len(data):
                        return data
                    covered.append((voff, voff + size))
                else:
                    voff = off + 8
                tags[tag] = (typ, cnt, voff)
            for off_tag, cnt_tag in ((_TAG_STRIP_OFFSETS, _TAG_STRIP_COUNTS),
                                     (_TAG_TILE_OFFSETS, _TAG_TILE_COUNTS)):
                if off_tag in tags and cnt_tag in tags:
                    offs = _tiff_tag_values(data, bo, *tags[off_tag])
                    cnts = _tiff_tag_values(data, bo, *tags[cnt_tag])
                    strip_arrays.append((offs, cnts))
            ifd = int.from_bytes(data[end - 4:end], bo)
        for offs, cnts in strip_arrays:
            for o, c in zip(offs, cnts):
                if o < 0 or c <= 0 or o + c > len(data):
                    return data
                covered.append((o, o + c))
        out = bytearray(data)
        covered.sort()
        cur = 0
        for a, b in covered:
            if a > cur:
                out[cur:a] = b"\x00" * (a - cur)
            cur = max(cur, b)
        if cur < len(out):
            out[cur:] = b"\x00" * (len(out) - cur)
        return bytes(out)
    except (IndexError, ValueError):
        return data


def _tiff_tag_values(data: bytes, bo: str, typ: int, cnt: int, voff: int) -> list[int]:
    size = _TIFF_TYPE_SIZE.get(typ, 1)
    raw = data[voff:voff + size * cnt]
    if typ == 3:
        return [int.from_bytes(raw[i:i + 2], bo) for i in range(0, 2 * cnt, 2)]
    if typ == 4:
        return [int.from_bytes(raw[i:i + 4], bo) for i in range(0, 4 * cnt, 4)]
    return []


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:6]}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except PermissionError as exc:
        _silent_remove(tmp)
        raise DeskewError(E_NO_PERM, f"没有写入权限：{path.parent}") from exc
    except OSError as exc:
        _silent_remove(tmp)
        raise DeskewError(E_IO, f"写入失败：{path}（{exc}）") from exc


def _silent_remove(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def export_rendered(image_bgr: np.ndarray, source: Path, probe: ImageProbe,
                    plan: DeskewPlan, analysis: PageAnalysis,
                    options: ExportOptions, icc: bytes | None = None) -> ExportOutcome:
    """把**已渲染**的图像编码落盘（导出与预览共用同一条渲染管线）。"""
    t0 = time.perf_counter()
    fmt = target_format(probe.format, options)
    out_path = resolve_output_path(source, fmt, options)
    if out_path.exists() and options.on_exists == "skip":
        return ExportOutcome(out_path, None, skipped=True,
                             elapsed_ms=round((time.perf_counter() - t0) * 1000, 1))
    dpi = probe.dpi if (options.keep_dpi and probe.dpi) else (300.0, 300.0)
    data = encode_image(image_bgr, fmt, options, dpi, icc)
    try:
        free = shutil.disk_usage(out_path.parent if out_path.parent.exists()
                                 else out_path.parent.parent).free
        if len(data) > free:
            raise DeskewError(E_DISK_FULL, f"输出目录空间不足，还需约 {len(data)/1e6:.1f} MB")
    except OSError:
        pass
    atomic_write_bytes(out_path, data)
    sidecar_path = None
    if options.write_sidecar:
        sidecar_path = write_sidecar(out_path, source, probe, plan, analysis,
                                     fmt, options)
    return ExportOutcome(out_path, sidecar_path, skipped=False,
                         elapsed_ms=round((time.perf_counter() - t0) * 1000, 1))


def render_and_export(bgr: np.ndarray, source: Path, probe: ImageProbe,
                      plan: DeskewPlan, analysis: PageAnalysis,
                      options: ExportOptions, icc: bytes | None = None) -> ExportOutcome:
    """一次解码后的完整导出：渲染（单次仿射）-> 编码 -> 原子写 -> sidecar。"""
    from core.io.sidecar import APP_VERSION  # noqa: F401  (保持模块内聚)
    from core.render.warp import context_from_analysis, render_export
    ctx = context_from_analysis(analysis)
    result = render_export(bgr, plan, ctx)
    return export_rendered(result.image, source, probe, plan, analysis, options, icc)
