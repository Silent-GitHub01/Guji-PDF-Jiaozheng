"""合成古籍页：竖排字块 + 纸纹 + 可选纸边倾斜，用于无头自测。"""

from __future__ import annotations

import math

import cv2
import numpy as np

PAPER_BGR = (206, 219, 231)  # 泛黄纸（BGR）


def _paper_canvas(w: int, h: int, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = np.zeros((h, w, 3), dtype=np.float32)
    base[:] = PAPER_BGR
    # 低频云斑
    low = rng.normal(0, 5.0, (h // 32 + 2, w // 32 + 2, 1)).astype(np.float32)
    low = cv2.resize(low, (w, h), interpolation=cv2.INTER_CUBIC)[:, :, None]
    base += low
    # 颗粒
    base += rng.normal(0, 2.2, (h, w, 1)).astype(np.float32)
    # 书脊阴影（左侧略暗）
    grad = np.linspace(1.0, 0.93, w, dtype=np.float32).reshape(1, w, 1)
    base *= grad
    return np.clip(base, 0, 255).astype(np.uint8)


def _draw_columns(img: np.ndarray, n_cols: int, seed: int = 3,
                  jitter: float = 0.0) -> None:
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    margin_x = int(w * 0.10)
    margin_y = int(h * 0.08)
    usable_w = w - 2 * margin_x
    step = usable_w / max(1, n_cols)
    col_w = max(5, int(step * 0.28))
    glyph_gap = max(4, int(step * 0.14))
    for i in range(n_cols):
        cx = int(margin_x + step * (i + 0.5) + (rng.normal(0, jitter) if jitter else 0))
        y = margin_y + int(rng.integers(0, max(1, glyph_gap)))
        while y < h - margin_y - 12:
            gh = int(rng.integers(col_w, int(step * 0.55)))
            gw = col_w
            x0 = cx - gw // 2
            cv2.rectangle(img, (x0, y), (x0 + gw, min(h - margin_y, y + gh)),
                          (38, 42, 48), thickness=-1)
            y += gh + glyph_gap
    # 版框（细线）
    x0, y0 = margin_x // 2, margin_y // 2
    x1, y1 = w - margin_x // 2, h - margin_y // 2
    cv2.rectangle(img, (x0, y0), (x1, y1), (60, 62, 66), thickness=2)


def make_page(width: int = 1240, height: int = 1754, n_cols: int = 10,
              seed: int = 7, border: bool = True) -> np.ndarray:
    img = _paper_canvas(width, height, seed=seed)
    _draw_columns(img, n_cols, seed=seed + 1)
    if not border:
        # 去掉版框：用纸色覆盖外圈
        m = 8
        img[:m, :] = PAPER_BGR
        img[-m:, :] = PAPER_BGR
        img[:, :m] = PAPER_BGR
        img[:, -m:] = PAPER_BGR
    return img


def rotate_expand(img: np.ndarray, angle_cw: float) -> np.ndarray:
    """把整页按顺时针 angle_cw 旋转并扩展画布（模拟扫描贴歪）。"""
    h, w = img.shape[:2]
    rad = math.radians(abs(angle_cw))
    out_w = int(math.ceil(w * math.cos(rad) + h * math.sin(rad)))
    out_h = int(math.ceil(w * math.sin(rad) + h * math.cos(rad)))
    m = cv2.getRotationMatrix2D((w / 2, h / 2), -angle_cw, 1.0)
    m[0, 2] += out_w / 2 - w / 2
    m[1, 2] += out_h / 2 - h / 2
    return cv2.warpAffine(img, m, (out_w, out_h), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_CONSTANT,
                          borderValue=(238, 238, 238))


def make_skewed_page(angle_cw: float, **kwargs) -> np.ndarray:
    return rotate_expand(make_page(**kwargs), angle_cw)


def make_page_with_tilted_sheet(sheet_tilt_cw: float = -6.0,
                                width: int = 1400, height: int = 1900,
                                n_cols: int = 9) -> np.ndarray:
    """纸边倾斜、文字相对画布周正：白台上贴一张旋转的纸，再画正立文字。"""
    canvas = np.full((height, width, 3), 38, dtype=np.uint8)
    pw, ph = int(width * 0.82), int(height * 0.86)
    sheet = _paper_canvas(pw, ph, seed=11)
    h, w = sheet.shape[:2]
    rad = math.radians(abs(sheet_tilt_cw))
    sw = int(math.ceil(w * math.cos(rad) + h * math.sin(rad))) + 2
    sh = int(math.ceil(w * math.sin(rad) + h * math.cos(rad))) + 2
    m = cv2.getRotationMatrix2D((w / 2, h / 2), -sheet_tilt_cw, 1.0)
    m[0, 2] += sw / 2 - w / 2
    m[1, 2] += sh / 2 - h / 2
    rotated = cv2.warpAffine(sheet, m, (sw, sh), flags=cv2.INTER_CUBIC,
                             borderMode=cv2.BORDER_CONSTANT, borderValue=(245, 245, 245))
    sheet_mask = cv2.warpAffine(np.full((h, w), 255, dtype=np.uint8), m, (sw, sh),
                               flags=cv2.INTER_NEAREST,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    x0 = (width - sw) // 2
    y0 = (height - sh) // 2
    roi = canvas[y0:y0 + sh, x0:x0 + sw]
    mroi = sheet_mask[:roi.shape[0], :roi.shape[1]] > 0
    roi[mroi] = rotated[:roi.shape[0], :roi.shape[1]][mroi]

    paper_mask = np.zeros((height, width), dtype=np.uint8)
    paper_mask[y0:y0 + sh, x0:x0 + sw] = sheet_mask[:min(sh, height - y0), :min(sw, width - x0)]
    inner = cv2.erode(paper_mask, np.ones((31, 31), np.uint8))
    text_layer = canvas.copy()
    _draw_columns(text_layer, n_cols, seed=12)
    return np.where(inner[:, :, None] > 0, text_layer, canvas)


def add_corner_markers(img: np.ndarray, size: int = 18) -> dict[str, tuple[int, int]]:
    """在四角画标记，返回标记中心点（源图坐标）。"""
    h, w = img.shape[:2]
    pts = {
        "tl": (size, size),
        "tr": (w - size - 1, size),
        "bl": (size, h - size - 1),
        "br": (w - size - 1, h - size - 1),
    }
    for x, y in pts.values():
        cv2.rectangle(img, (x - size // 2, y - size // 2),
                      (x + size // 2, y + size // 2), (0, 0, 255), thickness=-1)
    return pts


# ---------------------------------------------------------------------------
# 真实字形页 / 双页同扫（仅用于方向、中缝回归测试；无 CJK 字体时跳过）
# ---------------------------------------------------------------------------

FONT_CANDIDATES = [
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc", 2),
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc", 3),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/arphic/uming.ttc", 0),
    ("C:/Windows/Fonts/simsun.ttc", 0),
    ("/System/Library/Fonts/PingFang.ttc", 0),
]

TEXT_POOL = ("天地玄黃宇宙洪荒日月盈昃辰宿列張寒來暑往秋收冬藏閏餘成歲律呂調陽"
             "子曰學而時習之不亦說乎有朋自遠方來不亦樂乎人不知而不慍"
             "道可道非常道名可名非常名無名天地之始有名萬物之母")


def find_cjk_font() -> tuple[str, int] | None:
    from pathlib import Path
    from PIL import ImageFont
    for path, index in FONT_CANDIDATES:
        if not Path(path).exists():
            continue
        try:
            ImageFont.truetype(path, 24, index=index)
            return path, index
        except Exception:
            continue
    return None


def draw_glyph_columns(img: np.ndarray, n_cols: int, seed: int = 5) -> None:
    """在 BGR 画布上画竖排真实汉字（右起左行），用于字形方向判定。"""
    from PIL import Image, ImageDraw, ImageFont
    font_info = find_cjk_font()
    if font_info is None:
        raise RuntimeError("未找到 CJK 字体")
    path, index = font_info
    h, w = img.shape[:2]
    margin_x, margin_y = int(w * 0.075), int(h * 0.065)
    usable = w - 2 * margin_x
    step = usable / max(1, n_cols)
    size = max(10, int(min(step * 0.66, h / 20)))
    font = ImageFont.truetype(path, size, index=index)
    pitch = size * 1.12
    n_chars = max(2, int((h - 2 * margin_y - size) / pitch))
    rng = np.random.default_rng(seed)
    layer = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(layer)
    for c in range(n_cols):
        cx = margin_x + usable - (c + 0.5) * step
        start = int(rng.integers(0, len(TEXT_POOL)))
        y0 = margin_y + float(rng.uniform(-2, 2))
        for k in range(n_chars):
            ch = TEXT_POOL[(start + k) % len(TEXT_POOL)]
            draw.text((cx, y0 + k * pitch), ch, font=font, fill=255, anchor="mm")
    mask = np.asarray(layer).astype(np.float32) / 255.0
    ink = np.array([48, 42, 38], np.float32)
    img[:] = np.clip(img.astype(np.float32) * (1 - mask[..., None])
                     + ink * mask[..., None], 0, 255).astype(np.uint8)


def make_text_page(width: int = 1240, height: int = 1754, n_cols: int = 12,
                   seed: int = 5) -> np.ndarray:
    """带真实汉字的竖排页（方向判定回归用）。"""
    img = _paper_canvas(width, height, seed=seed)
    draw_glyph_columns(img, n_cols, seed=seed)
    return img


def make_double_page(width: int = 1650, height: int = 1240,
                     angles: tuple[float, float] = (1.6, 2.4),
                     seed: int = 61) -> np.ndarray:
    """双页同扫：深色扫描台上并排两张各自倾斜的纸，中间有中缝阴影。"""
    bed = _paper_canvas(width, height, seed=seed)
    bed = (bed.astype(np.float32) * 0.28 + 22).astype(np.uint8)
    for i, ang in enumerate(angles):
        pw, ph = int(width * 0.455), int(height * 0.90)
        sheet = _paper_canvas(pw, ph, seed=seed + 100 + i)
        _draw_columns(sheet, 9, seed=seed + 200 + i)
        m = cv2.getRotationMatrix2D((pw / 2.0, ph / 2.0), -ang, 1.0)
        m[0, 2] += width * (0.25 if i == 0 else 0.75) - pw / 2.0
        m[1, 2] += height / 2.0 - ph / 2.0
        warped = cv2.warpAffine(sheet, m, (width, height), flags=cv2.INTER_CUBIC,
                                borderValue=(0, 0, 0))
        alpha = cv2.warpAffine(np.full((ph, pw), 255, np.uint8), m, (width, height),
                               flags=cv2.INTER_LINEAR, borderValue=0)
        a = (alpha.astype(np.float32) / 255.0)[..., None]
        bed = np.clip(bed.astype(np.float32) * (1 - a) + warped.astype(np.float32) * a,
                      0, 255).astype(np.uint8)
    xs = (np.abs(np.arange(width) - width / 2.0) / (width * 0.03)) ** 2
    gutter = np.exp(-xs).astype(np.float32)[None, :, None]
    return (bed.astype(np.float32) * (1 - 0.25 * gutter)).clip(0, 255).astype(np.uint8)
