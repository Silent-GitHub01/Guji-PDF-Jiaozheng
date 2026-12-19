"""补边混合：按块处理，避免为大图分配整幅 float 填充层。"""

from __future__ import annotations

import numpy as np

BLOCK_ROWS = 512


def blend_fill(warped: np.ndarray, alpha: np.ndarray,
               paper_bgr: tuple[int, int, int], sigma: float,
               seed: int) -> np.ndarray:
    """``alpha`` 为源像素覆盖率 0~255；在覆盖不足处混入纸色并加轻微纸纹。

    - 只在 alpha<255 的边缘/补边区计算，纸面内部像素保持原样；
    - 分块处理，峰值内存与图像高度无关；
    - 颗粒使用固定种子，同参数输出可复现。
    """
    h, w = alpha.shape
    paper = np.array(paper_bgr, dtype=np.float32)
    rng = np.random.default_rng(seed)
    grain_sigma = min(1.8, max(0.0, sigma) * 0.55)
    for y0 in range(0, h, BLOCK_ROWS):
        y1 = min(h, y0 + BLOCK_ROWS)
        a_block = alpha[y0:y1]
        mask = a_block < 255
        if not mask.any():
            continue
        out_block = warped[y0:y1]
        a = a_block[mask].astype(np.float32) / 255.0
        values = out_block[mask].astype(np.float32)
        values = values * a[:, None] + paper * (1.0 - a[:, None])
        out_block[mask] = np.clip(values + 0.5, 0, 255).astype(np.uint8)
        low = a_block < 8
        n_low = int(np.count_nonzero(low))
        if n_low and grain_sigma > 0.05:
            pixels = out_block[low].astype(np.float32)
            noise = rng.normal(0.0, grain_sigma, n_low).astype(np.float32)
            pixels += noise[:, None]
            out_block[low] = np.clip(pixels + 0.5, 0, 255).astype(np.uint8)
    return warped
