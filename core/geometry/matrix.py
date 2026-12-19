"""矩阵合成：预览与导出共用 ``plan_matrix``，全流程只做一次仿射重采样。"""

from __future__ import annotations

import math

import cv2
import numpy as np

from core.geometry.canvas import expanded_size


def ensure_3x3(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float64)
    if m.shape == (3, 3):
        return m.copy()
    out = np.eye(3, dtype=np.float64)
    out[:2, :] = m[:2, :]
    return out


def rotation_matrix(width: int, height: int, angle_deg: float) -> np.ndarray:
    """源图 -> 扩展画布的 3x3 矩阵。

    ``angle_deg`` 为顺时针正；OpenCV 参数为逆时针正，故取负。
    旋转锚点固定为图像几何中心，平移量把画布中心对齐到输出中心。
    """
    out_w, out_h = expanded_size(width, height, angle_deg)
    m = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), -angle_deg, 1.0)
    m[0, 2] += out_w / 2.0 - width / 2.0
    m[1, 2] += out_h / 2.0 - height / 2.0
    return ensure_3x3(m)


def plan_matrix(width: int, height: int, angle_deg: float,
                out_size: tuple[int, int] | None = None) -> np.ndarray:
    """规划阶段唯一的矩阵入口（预览与导出必须走这里）。"""
    out_w, out_h = out_size or expanded_size(width, height, angle_deg)
    m = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), -angle_deg, 1.0)
    m[0, 2] += out_w / 2.0 - width / 2.0
    m[1, 2] += out_h / 2.0 - height / 2.0
    return ensure_3x3(m)


def scale_matrix(m: np.ndarray, scale: float) -> np.ndarray:
    s = np.array([[scale, 0, 0], [0, scale, 0], [0, 0, 1]], dtype=np.float64)
    return s @ ensure_3x3(m)


def translate_matrix(tx: float, ty: float) -> np.ndarray:
    t = np.eye(3, dtype=np.float64)
    t[0, 2] = tx
    t[1, 2] = ty
    return t


def invert(m: np.ndarray) -> np.ndarray:
    return np.linalg.inv(ensure_3x3(m))


def apply_points(m: np.ndarray, points: np.ndarray) -> np.ndarray:
    """points: (N,2) -> (N,2)。"""
    m = ensure_3x3(m)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    homo = np.hstack([pts, np.ones((pts.shape[0], 1))])
    out = homo @ m.T
    return out[:, :2] / out[:, 2:3]


def apply_point(m: np.ndarray, x: float, y: float) -> tuple[float, float]:
    p = apply_points(m, np.array([[x, y]]))[0]
    return float(p[0]), float(p[1])


def bbox_after(m: np.ndarray, x: float, y: float, w: float, h: float
               ) -> tuple[float, float, float, float]:
    """矩形四角变换后的轴对齐包围盒。"""
    pts = np.array([[x, y], [x + w, y], [x, y + h], [x + w, y + h]], dtype=np.float64)
    out = apply_points(m, pts)
    x0, y0 = out.min(axis=0)
    x1, y1 = out.max(axis=0)
    return float(x0), float(y0), float(x1 - x0), float(y1 - y0)


def corners_inside(m: np.ndarray, width: int, height: int, out_w: int, out_h: int,
                   tol: float = 1.0) -> bool:
    """原图四角是否全部落在输出画布内（无裁切不变量）。"""
    pts = np.array([[0, 0], [width, 0], [0, height], [width, height]], dtype=np.float64)
    out = apply_points(m, pts)
    return bool(
        (out[:, 0] >= -tol).all() and (out[:, 0] <= out_w + tol).all()
        and (out[:, 1] >= -tol).all() and (out[:, 1] <= out_h + tol).all()
    )


def angle_of_line(x0: float, y0: float, x1: float, y1: float) -> float:
    """线段相对竖直方向的倾角（顺时针为正，范围 (-90, 90]）。"""
    dx, dy = x1 - x0, y1 - y0
    deg = math.degrees(math.atan2(dx, dy))
    while deg <= -90:
        deg += 180
    while deg > 90:
        deg -= 180
    return deg
