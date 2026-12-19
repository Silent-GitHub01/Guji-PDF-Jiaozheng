"""图像探测：尺寸、位深、色彩空间、DPI、EXIF 方向、ICC。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from core.errors import (E_DECODE_FAIL, E_IMPORT_UNSUPPORTED, SUPPORTED_EXTS,
                         DeskewError)
from core.models import ImageProbe

Image.MAX_IMAGE_PIXELS = None  # 像素上限由业务层显式判定


def _color_mode(mode: str) -> tuple[str, int]:
    if mode in ("1",):
        return "gray", 1
    if mode in ("L", "I", "F"):
        return "gray", 8
    if mode.startswith("I;16"):
        return "gray", 16
    if mode == "CMYK":
        return "cmyk", 8
    if mode in ("RGBA", "LA", "PA"):
        return "rgba", 8
    if mode == "P":
        return "rgb", 8
    return "rgb", 8


def probe_image(path: str | Path) -> ImageProbe:
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise DeskewError(E_IMPORT_UNSUPPORTED, f"暂不支持该格式：{ext or '无扩展名'}")
    try:
        with Image.open(p) as img:
            width, height = img.size
            mode = img.mode
            info = img.info or {}
            color, bit_depth = _color_mode(mode)
            if mode.startswith("I;16"):
                bit_depth = 16
            if ext in (".tif", ".tiff"):
                bits = img.tag_v2.get(258) if hasattr(img, "tag_v2") else None
                if isinstance(bits, (tuple, list)) and bits:
                    bit_depth = max(int(b) for b in bits)
                elif isinstance(bits, int):
                    bit_depth = bits
            dpi = info.get("dpi")
            dpi_pair = None
            if dpi and len(dpi) >= 2:
                try:
                    dpi_pair = (float(dpi[0]), float(dpi[1]))
                except (TypeError, ValueError):
                    dpi_pair = None
            exif_orientation = 1
            try:
                exif_orientation = int(img.getexif().get(274, 1) or 1)
            except Exception:
                exif_orientation = 1
            has_icc = bool(info.get("icc_profile"))
    except DeskewError:
        raise
    except Exception as exc:  # 损坏 / 截断 / 非法文件
        raise DeskewError(E_DECODE_FAIL, f"文件无法解码：{p.name}") from exc
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    return ImageProbe(
        path=str(p),
        width=int(width),
        height=int(height),
        dpi=dpi_pair,
        bit_depth=int(bit_depth),
        color=color,
        has_icc=has_icc,
        exif_orientation=exif_orientation,
        format=ext.lstrip("."),
        file_size=size,
    )
