"""统一解码为 BGR uint8。

- 不自动应用 EXIF 方向（PRD D-03，只记录）；
- 16bit 右移 8 位转 8bit（MVP 限制，见 README）；
- Alpha 默认拍平到白底；
- CMYK 优先按内嵌 ICC 转 sRGB，缺失时用安全近似。
"""

from __future__ import annotations

import io
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageCms

from core.errors import (E_DECODE_FAIL, E_IMPORT_UNSUPPORTED, E_TOO_LARGE,
                         SUPPORTED_EXTS, DeskewError)
from core.io.probe import probe_image
from core.models import ImageProbe

MAX_PIXELS = 250_000_000


def _flatten_alpha(arr: np.ndarray, background: tuple[int, int, int] = (255, 255, 255)
                   ) -> np.ndarray:
    rgb = arr[:, :, :3].astype(np.float32)
    alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
    bg = np.array(background, dtype=np.float32).reshape(1, 1, 3)
    out = rgb * alpha + bg * (1.0 - alpha)
    return out.clip(0, 255).astype(np.uint8)


def _pil_to_bgr(img: Image.Image, path: Path) -> np.ndarray:
    mode = img.mode
    if mode == "CMYK":
        icc = (img.info or {}).get("icc_profile")
        try:
            if icc and ImageCms:
                src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                dst = ImageCms.createProfile("sRGB")
                img = ImageCms.profileToProfile(img, src, dst, outputMode="RGB")
            else:
                img = img.convert("RGB")
        except Exception:
            img = img.convert("RGB")
    elif mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in (img.info or {})):
        rgba = img.convert("RGBA")
        arr = np.asarray(rgba)
        return cv2.cvtColor(_flatten_alpha(arr), cv2.COLOR_RGB2BGR)
    elif mode == "P":
        img = img.convert("RGB")
    elif mode in ("1", "L"):
        arr = np.asarray(img.convert("L"))
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    elif mode.startswith("I;16") or mode == "I":
        arr = np.asarray(img).astype(np.float64)
        mx = float(arr.max()) if arr.size else 0.0
        if mx > 4095:
            arr = arr / 257.0
        elif mx > 255:
            arr = arr * (255.0 / mx)
        arr = np.clip(arr, 0, 255).astype(np.uint8)
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    else:
        img = img.convert("RGB")

    arr = np.asarray(img)
    if arr.dtype == np.uint16:
        arr = (arr >> 8).astype(np.uint8)
    elif arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    return cv2.cvtColor(np.ascontiguousarray(arr), cv2.COLOR_RGB2BGR)


def decode_bgr(path: str | Path, probe: ImageProbe | None = None) -> tuple[np.ndarray, ImageProbe]:
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise DeskewError(E_IMPORT_UNSUPPORTED, f"暂不支持该格式：{ext or '无扩展名'}")
    info = probe or probe_image(p)
    if info.pixels > MAX_PIXELS:
        raise DeskewError(E_TOO_LARGE, f"图像像素数 {info.pixels/1e6:.1f}MP 超过上限 250MP")
    try:
        with Image.open(p) as img:
            img.load()
            bgr = _pil_to_bgr(img, p)
    except DeskewError:
        raise
    except Exception as exc:
        raise DeskewError(E_DECODE_FAIL, f"文件无法解码：{p.name}") from exc
    return np.ascontiguousarray(bgr), info


def read_icc(path: str | Path) -> bytes | None:
    try:
        with Image.open(path) as img:
            return (img.info or {}).get("icc_profile")
    except Exception:
        return None
