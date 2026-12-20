"""跨层数据契约。

约定（全工程唯一口径）：
- 所有对外角度单位为「度」，**顺时针为正**（PRD D-06）。
- ``AngleEstimate.skew_deg`` 表示内容自身的倾斜角（顺时针为正）；
  ``AngleEstimate.angle_deg`` 表示需要施加的矫正角，约等于 ``-skew_deg``。
- ``DeskewPlan`` 中保存的均是需要施加的旋转角（顺时针为正），
  渲染时由 ``core.geometry.matrix`` 统一转换为 OpenCV 的逆时针正口径。
- 本模块不得 import PySide6 / cv2。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

Reference = Literal["text", "page"]
FillMode = Literal["paper", "white"]
ReconstructSource = Literal["outline", "contentBox", "manual", "none"]
PageStatus = Literal[
    "pending", "measuring", "ready", "low_confidence", "review", "adjusted",
    "exported", "failed", "skipped",
]
# 版面判定：single 正常单页；double_page 双页同扫；sideways 横放 90°；upside_down 倒置 180°
LayoutFlag = Literal["single", "double_page", "sideways", "upside_down"]


@dataclass(frozen=True)
class ImageProbe:
    """文件元数据，导入阶段填充。"""

    path: str
    width: int
    height: int
    dpi: tuple[float, float] | None = None
    bit_depth: int = 8
    color: str = "rgb"          # gray | rgb | rgba | cmyk
    has_icc: bool = False
    exif_orientation: int = 1
    format: str = ""            # 扩展名，不含点，小写
    file_size: int = 0

    @property
    def pixels(self) -> int:
        return self.width * self.height


@dataclass(frozen=True)
class AngleEstimate:
    """文字基线测角结果。"""

    angle_deg: float                     # 建议矫正角 = -skew
    skew_deg: float                      # 内容倾斜角（顺时针为正）
    confidence: float
    method: str = "projection+structure"  # projection+structure | blank | fallback
    n_columns: int = 0
    mad_deg: float = 0.0
    prominence: float = 0.0
    ink_ratio: float = 0.0
    glyph_rel: float = 0.0
    out_of_range: bool = False
    layout: str = "single"               # single | double_page | sideways | upside_down
    needs_review: bool = False           # 需要人工复核（黄标）
    review_reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    timings_ms: dict[str, float] = field(default_factory=dict)

    @property
    def applied(self) -> bool:
        """置信度 >= 0.4、未超范围、方向正常才建议自动应用（架构 §6.3）。"""
        return (self.method != "blank" and self.confidence >= 0.4
                and not self.out_of_range and self.layout == "single")


@dataclass(frozen=True)
class PageFrameEstimate:
    """纸边（页面外框）测角结果。"""

    angle_deg: float                     # 纸边矫正角（顺时针为正）
    skew_deg: float                      # 纸边倾斜角
    area_ratio: float
    confidence: float
    source: str = "none"                 # outline | contentBox | none
    valid: bool = False
    warnings: tuple[str, ...] = ()
    # 轮廓四角（源图坐标，顺时针/boxPoints 顺序）。供「自动框选」取整张纸页外边界，
    # 不参与测角与重构计算。
    corners: tuple[tuple[float, float], ...] = ()
    touches_edge: bool = False           # 轮廓是否接触图像边界（纸面可能铺满整幅扫描）
    rectangularity: float = 0.0          # 轮廓面积 / 最小外接矩形面积（0~1）


@dataclass(frozen=True)
class CropMargins:
    """导出阶段的可选边距（输出画布像素）。默认全 0，即绝不裁切。"""

    left: float = 0.0
    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0

    @property
    def is_zero(self) -> bool:
        return max(self.left, self.top, self.right, self.bottom) <= 0.0


@dataclass(frozen=True)
class Rect:
    """输出画布坐标下的矩形（像素）。"""

    x: float
    y: float
    w: float
    h: float

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)

    def contains(self, other: "Rect", tol: float = 0.5) -> bool:
        return (
            other.x >= self.x - tol
            and other.y >= self.y - tol
            and other.x2 <= self.x2 + tol
            and other.y2 <= self.y2 + tol
        )

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.w, self.h)


@dataclass(frozen=True)
class DeskewPlan:
    """单页的完整处理计划，可 JSON 序列化，可撤销。"""

    auto_angle_deg: float = 0.0          # 文字基线矫正角
    manual_angle_deg: float = 0.0        # 手动微调（叠加）
    reference: Reference = "text"
    reconstruction: bool = False
    reconstruct_angle_deg: float = 0.0   # 纸边基准矫正角（替换自动角，而非叠加）
    reconstruct_source: ReconstructSource = "none"
    reconstruct_margin: float = 0.0      # 0~0.05，相对内容外接框
    reconstruct_manual: bool = False     # 用户手输重构角（只摆正+外扩，不紧贴）
    fill: FillMode = "paper"
    crop_margins: CropMargins | None = None
    selection: Rect | None = None        # 一图一框（输出画布坐标）
    output_dpi: float | None = None
    rotate90: int = 0                    # 预留，MVP 未启用

    @property
    def total_angle_deg(self) -> float:
        """最终施加的旋转角（顺时针为正）。"""
        if self.reconstruction:
            return self.reconstruct_angle_deg + self.manual_angle_deg
        return self.auto_angle_deg + self.manual_angle_deg

    def with_auto(self, angle: float) -> "DeskewPlan":
        return replace(self, auto_angle_deg=round(float(angle), 2))

    def cleared(self) -> "DeskewPlan":
        """重置本页：回到自动角、零裁切、无框选、关重构。"""
        return replace(
            self,
            manual_angle_deg=0.0,
            reconstruction=False,
            reconstruct_margin=0.0,
            reconstruct_manual=False,
            crop_margins=None,
            selection=None,
        )


@dataclass(frozen=True)
class RenderResult:
    image: object                         # np.ndarray BGR uint8
    matrix: object                        # 3x3，源图 -> 最终输出
    output_size: tuple[int, int]
    warnings: tuple[str, ...] = ()


@dataclass
class PageAnalysis:
    """单页算法分析结果（不含像素），供预览与导出复用，避免重复测角。"""

    estimate: AngleEstimate
    page_frame: PageFrameEstimate
    content_bbox: tuple[float, float, float, float] | None  # 源图坐标
    paper_bgr: tuple[int, int, int]
    paper_sigma: float
    ink_ratio: float
    timings_ms: dict[str, float] = field(default_factory=dict)
    content_source: str = "ink"
    paper_mask: object | None = None       # 工作分辨率纸面掩膜（uint8 0/255）
    paper_mask_scale: float = 1.0          # 掩膜像素 / 源图像素
    # 原始纸面轮廓检测结果（未做 contentBox 回退），供「自动框选」使用；
    # page_frame 仍是画面重构用的基准，两者的回退口径可能不同。
    paper_frame: PageFrameEstimate | None = None


@dataclass
class ExportOptions:
    """导出参数（与单页计划分离，便于批量统一）。"""

    output_dir: str = ""
    format: str = "keep"                 # keep | tiff | jpeg | png
    jpeg_quality: int = 95
    tiff_lzw: bool = True
    suffix: str = "_deskew"
    on_exists: str = "rename"            # rename | skip | overwrite
    write_sidecar: bool = True
    keep_dpi: bool = True


def plan_to_dict(plan: DeskewPlan) -> dict:
    data = {
        "auto_angle_deg": round(plan.auto_angle_deg, 4),
        "manual_angle_deg": round(plan.manual_angle_deg, 4),
        "reference": plan.reference,
        "reconstruction": plan.reconstruction,
        "reconstruct_angle_deg": round(plan.reconstruct_angle_deg, 4),
        "reconstruct_source": plan.reconstruct_source,
        "reconstruct_margin": plan.reconstruct_margin,
        "reconstruct_manual": plan.reconstruct_manual,
        "fill": plan.fill,
        "output_dpi": plan.output_dpi,
        "rotate90": plan.rotate90,
        "selection": None,
        "crop_margins": None,
    }
    if plan.selection is not None:
        data["selection"] = {
            "x": round(plan.selection.x, 2), "y": round(plan.selection.y, 2),
            "w": round(plan.selection.w, 2), "h": round(plan.selection.h, 2),
        }
    if plan.crop_margins is not None:
        data["crop_margins"] = {
            "left": round(plan.crop_margins.left, 2),
            "top": round(plan.crop_margins.top, 2),
            "right": round(plan.crop_margins.right, 2),
            "bottom": round(plan.crop_margins.bottom, 2),
        }
    return data


def plan_from_dict(data: dict) -> DeskewPlan:
    selection = None
    if data.get("selection"):
        s = data["selection"]
        selection = Rect(float(s["x"]), float(s["y"]), float(s["w"]), float(s["h"]))
    margins = None
    if data.get("crop_margins"):
        m = data["crop_margins"]
        margins = CropMargins(
            float(m.get("left", 0)), float(m.get("top", 0)),
            float(m.get("right", 0)), float(m.get("bottom", 0)),
        )
    return DeskewPlan(
        auto_angle_deg=float(data.get("auto_angle_deg", 0.0)),
        manual_angle_deg=float(data.get("manual_angle_deg", 0.0)),
        reference=data.get("reference", "text"),
        reconstruction=bool(data.get("reconstruction", False)),
        reconstruct_angle_deg=float(data.get("reconstruct_angle_deg", 0.0)),
        reconstruct_source=data.get("reconstruct_source", "none"),
        reconstruct_margin=float(data.get("reconstruct_margin", 0.0)),
        reconstruct_manual=bool(data.get("reconstruct_manual", False)),
        fill=data.get("fill", "paper"),
        crop_margins=margins,
        selection=selection,
        output_dpi=data.get("output_dpi"),
        rotate90=int(data.get("rotate90", 0)),
    )
