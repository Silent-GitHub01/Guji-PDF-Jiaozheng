"""后台工作单元：解码/测角、预览渲染、双基准预览、全分辨率导出。

所有 QRunnable 只读取不可变数据，完成后通过 Qt 信号回主线程；
耗时算子均在 OpenCV 内释放 GIL，可用 QThreadPool 并行。
"""

from __future__ import annotations

import time
import traceback
from typing import Callable

import cv2
import numpy as np
from PySide6.QtCore import QObject, QRunnable, Signal
from PySide6.QtGui import QImage

from app.session import PageEntry
from core.errors import E_CANCELED, E_DECODE_FAIL, E_RENDER_FAIL, DeskewError
from core.io.decode import decode_bgr, read_icc
from core.io.export import render_and_export
from core.models import DeskewPlan, ExportOptions, PageAnalysis
from core.pipeline import analyze_image
from core.render.warp import (context_from_analysis, render_canvas)


def bgr_to_qimage(bgr: np.ndarray) -> QImage:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    rgb = np.ascontiguousarray(rgb)
    h, w = rgb.shape[:2]
    return QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888).copy()


def make_thumbnail(bgr: np.ndarray, long_side: int = 160) -> QImage:
    h, w = bgr.shape[:2]
    scale = min(1.0, float(long_side) / float(max(h, w)))
    small = cv2.resize(bgr, (max(1, int(w * scale)), max(1, int(h * scale))),
                       interpolation=cv2.INTER_AREA)
    return bgr_to_qimage(small)


class AnalyzeSignals(QObject):
    finished = Signal(int, int, str, object, object, str, dict)


class AnalyzeWorker(QRunnable):
    def __init__(self, generation: int, index: int, entry: PageEntry,
                 signals: AnalyzeSignals):
        super().__init__()
        self.generation = generation
        self.index = index
        self.entry = entry
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        t0 = time.perf_counter()
        try:
            bgr, probe = decode_bgr(self.entry.path, self.entry.probe)
            analysis = analyze_image(bgr, str(self.entry.path))
            thumb = make_thumbnail(bgr)
            timings = dict(analysis.timings_ms)
            timings["worker_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            self.signals.finished.emit(self.generation, self.index, str(self.entry.path),
                                       analysis, thumb, "", timings)
        except DeskewError as exc:
            self.signals.finished.emit(self.generation, self.index, str(self.entry.path),
                                       None, None, exc.display, {})
        except Exception as exc:
            traceback.print_exc()
            self.signals.finished.emit(self.generation, self.index, str(self.entry.path),
                                       None, None, f"{E_DECODE_FAIL}: {exc}", {})


class PreviewSignals(QObject):
    rendered = Signal(dict)
    failed = Signal(int, str, str)


class PreviewWorker(QRunnable):
    def __init__(self, request_id: int, entry: PageEntry, plan: DeskewPlan,
                 analysis: PageAnalysis | None, image_provider: Callable,
                 max_side: int, preview_scale_override: float | None,
                 signals: PreviewSignals):
        super().__init__()
        self.request_id = request_id
        self.entry = entry
        self.plan = plan
        self.analysis = analysis
        self.image_provider = image_provider
        self.max_side = max_side
        self.scale_override = preview_scale_override
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        t0 = time.perf_counter()
        try:
            bgr = self.image_provider(self.entry)
            analysis = self.analysis
            if analysis is None:
                analysis = analyze_image(bgr, str(self.entry.path))
            ctx = context_from_analysis(analysis)
            h, w = bgr.shape[:2]
            if self.scale_override:
                scale = self.scale_override
            else:
                approx_long = max(w, h) * 1.35
                scale = min(1.0, float(self.max_side) / max(approx_long, 1.0))
            canvas = render_canvas(bgr, self.plan, ctx, scale=scale, preview=True)
            s = canvas.scale
            crop = canvas.crop_rect
            from core.models import Rect
            crop_full = Rect(crop.x / s, crop.y / s, crop.w / s, crop.h / s)
            oh, ow = bgr.shape[:2]
            oscale = min(1.0, float(self.max_side) / float(max(oh, ow)))
            original = cv2.resize(bgr, (max(1, int(ow * oscale)), max(1, int(oh * oscale))),
                                  interpolation=cv2.INTER_AREA) if oscale < 0.999 else bgr
            payload = {
                "request_id": self.request_id,
                "path": str(self.entry.path),
                "image": bgr_to_qimage(canvas.image),
                "original": bgr_to_qimage(original),
                "original_scale": oscale,
                "canvas_matrix": canvas.canvas_matrix,
                "canvas_size": canvas.canvas_size,
                "crop_rect": crop_full,
                "scale": s,
                "warnings": canvas.warnings,
                "analysis": analysis,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
            self.signals.rendered.emit(payload)
        except DeskewError as exc:
            self.signals.failed.emit(self.request_id, exc.code, exc.message)
        except Exception as exc:
            traceback.print_exc()
            self.signals.failed.emit(self.request_id, E_RENDER_FAIL, str(exc))


class PairSignals(QObject):
    ready = Signal(dict)
    failed = Signal(str, str)


class PairPreviewWorker(QRunnable):
    """同一页分别按文字基准与纸边基准渲染，供「切换基准」对照。"""

    def __init__(self, entry: PageEntry, plan_text: DeskewPlan, plan_page: DeskewPlan,
                 analysis: PageAnalysis, image_provider: Callable,
                 max_side: int, signals: PairSignals):
        super().__init__()
        self.entry = entry
        self.plan_text = plan_text
        self.plan_page = plan_page
        self.analysis = analysis
        self.image_provider = image_provider
        self.max_side = max_side
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            bgr = self.image_provider(self.entry)
            ctx = context_from_analysis(self.analysis)
            h, w = bgr.shape[:2]
            scale = min(1.0, float(self.max_side) / (max(w, h) * 1.35))
            text = render_canvas(bgr, self.plan_text, ctx, scale=scale, preview=True)
            page = render_canvas(bgr, self.plan_page, ctx, scale=scale, preview=True)
            self.signals.ready.emit({
                "text_image": bgr_to_qimage(text.image),
                "page_image": bgr_to_qimage(page.image),
                "text_angle": self.plan_text.total_angle_deg,
                "page_angle": self.plan_page.total_angle_deg,
            })
        except Exception as exc:
            traceback.print_exc()
            self.signals.failed.emit(E_RENDER_FAIL, str(exc))


class ExportSignals(QObject):
    finished = Signal(dict)
    failed = Signal(int, str, str, str)


class ExportWorker(QRunnable):
    def __init__(self, index: int, entry: PageEntry, plan: DeskewPlan,
                 options: ExportOptions, cancel_event, signals: ExportSignals):
        super().__init__()
        self.index = index
        self.entry = entry
        self.plan = plan
        self.options = options
        self.cancel_event = cancel_event
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        t0 = time.perf_counter()
        if self.cancel_event is not None and self.cancel_event.is_set():
            self.signals.failed.emit(self.index, str(self.entry.path), E_CANCELED, "已取消")
            return
        try:
            bgr, probe = decode_bgr(self.entry.path, self.entry.probe)
            analysis = self.entry.analysis or analyze_image(bgr, str(self.entry.path))
            plan = self.plan
            # 未测角的页：导出前补测，并按与预览一致的口径自动应用
            if self.entry.analysis is None and plan.auto_angle_deg == 0 \
                    and not plan.reconstruction and analysis.estimate.applied:
                from dataclasses import replace
                plan = replace(plan, auto_angle_deg=round(float(analysis.estimate.angle_deg), 2))
                if not plan.reconstruct_manual and analysis.page_frame.valid:
                    plan = replace(
                        plan,
                        reconstruct_angle_deg=round(float(analysis.page_frame.angle_deg), 2),
                        reconstruct_source=analysis.page_frame.source,
                    )
            icc = read_icc(self.entry.path) if probe.has_icc else None
            outcome = render_and_export(bgr, self.entry.path, probe, plan,
                                        analysis, self.options, icc)
            self.signals.finished.emit({
                "index": self.index,
                "path": str(self.entry.path),
                "output": str(outcome.path),
                "sidecar": str(outcome.sidecar) if outcome.sidecar else "",
                "skipped": outcome.skipped,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                "analysis": analysis if self.entry.analysis is None else None,
                "warnings": list(analysis.estimate.warnings),
                "plan": plan,
            })
        except DeskewError as exc:
            self.signals.failed.emit(self.index, str(self.entry.path), exc.code, exc.message)
        except Exception as exc:
            traceback.print_exc()
            self.signals.failed.emit(self.index, str(self.entry.path), E_RENDER_FAIL, str(exc))
