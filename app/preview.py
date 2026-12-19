"""预览服务：自增 request_id 丢弃过期帧，避免拖拽时旧帧回写。"""

from __future__ import annotations

from PySide6.QtCore import QObject, QThreadPool, Signal


from app.session import PageEntry, SessionService
from app.workers import (PairPreviewWorker, PairSignals, PreviewSignals,
                         PreviewWorker)
from core.geometry.matrix import bbox_after, invert
from core.models import DeskewPlan, PageAnalysis, Rect
from core.render.warp import canvas_geometry


def map_selection(plan_old: DeskewPlan, plan_new: DeskewPlan,
                  analysis: PageAnalysis | None, width: int, height: int,
                  rect: Rect) -> Rect | None:
    """角度变化时把框选从旧画布搬到新画布（bbox 近似，避免用户丢框）。"""
    bbox = analysis.content_bbox if analysis else None
    m_old, size_old, _ = canvas_geometry(width, height, plan_old, bbox)
    m_new, size_new, _ = canvas_geometry(width, height, plan_new, bbox)
    trans = m_new @ invert(m_old)
    x, y, w, h = bbox_after(trans, rect.x, rect.y, rect.w, rect.h)
    x0 = max(0.0, min(float(size_new[0]), x))
    y0 = max(0.0, min(float(size_new[1]), y))
    x1 = max(0.0, min(float(size_new[0]), x + w))
    y1 = max(0.0, min(float(size_new[1]), y + h))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return Rect(round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2))


class PreviewService(QObject):
    rendered = Signal(dict)
    failed = Signal(int, str, str)
    pairReady = Signal(dict)
    pairFailed = Signal(str, str)

    def __init__(self, session: SessionService, max_side: int = 1400):
        super().__init__()
        self.session = session
        self.max_side = max_side
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.pair_pool = QThreadPool(self)
        self.pair_pool.setMaxThreadCount(1)
        self._latest = 0
        self._pair_latest = 0
        self._signals = PreviewSignals(self)
        self._signals.rendered.connect(self._on_rendered)
        self._signals.failed.connect(self._on_failed)
        self._pair_signals = PairSignals(self)
        self._pair_signals.ready.connect(self._on_pair_ready)
        self._pair_signals.failed.connect(self._on_pair_failed)

    def invalidate(self) -> None:
        self._latest += 1

    def request(self, entry: PageEntry, plan: DeskewPlan,
                analysis: PageAnalysis | None, max_side: int | None = None,
                scale_override: float | None = None) -> int:
        self.pool.clear()          # 背压：丢弃尚未开始的过期预览
        self._latest += 1
        rid = self._latest
        worker = PreviewWorker(
            rid, entry, plan, analysis, self.session.image_for,
            max_side or self.max_side, scale_override, self._signals,
        )
        self.pool.start(worker)
        return rid

    def _on_rendered(self, payload: dict) -> None:
        if payload.get("request_id") != self._latest:
            return
        self.rendered.emit(payload)

    def _on_failed(self, request_id: int, code: str, message: str) -> None:
        if request_id != self._latest:
            return
        self.failed.emit(request_id, code, message)

    def request_pair(self, entry: PageEntry, plan_text: DeskewPlan,
                     plan_page: DeskewPlan, analysis: PageAnalysis,
                     max_side: int = 700) -> int:
        self._pair_latest += 1
        rid = self._pair_latest
        worker = PairPreviewWorker(entry, plan_text, plan_page, analysis,
                                   self.session.image_for, max_side, self._pair_signals)
        self.pair_pool.start(worker)
        return rid

    def _on_pair_ready(self, payload: dict) -> None:
        self.pairReady.emit(payload)

    def _on_pair_failed(self, code: str, message: str) -> None:
        self.pairFailed.emit(code, message)
