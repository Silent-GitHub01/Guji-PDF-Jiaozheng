"""批量导出：有界并发、进度、取消、失败清单；每页独立 try 不互相影响。"""

from __future__ import annotations

import copy
import time
from dataclasses import replace

from PySide6.QtCore import QObject, QThreadPool, Signal

from app.session import PageEntry
from app.workers import ExportSignals, ExportWorker
from core.models import ExportOptions


class BatchRunner(QObject):
    started = Signal(int)
    progress = Signal(int, int, str)          # done, total, path
    itemFinished = Signal(dict)
    itemFailed = Signal(dict)
    finished = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self._signals = ExportSignals(self)
        self._signals.finished.connect(self._on_finished)
        self._signals.failed.connect(self._on_failed)
        self._cancel = None
        self._running = False
        self._total = 0
        self._done = 0
        self._ok = 0
        self._failed = 0
        self._skipped = 0
        self._canceled = 0
        self._start_ts = 0.0
        self._failures: list[dict] = []

    @property
    def running(self) -> bool:
        return self._running

    def start(self, tasks: list[tuple[int, PageEntry]], options: ExportOptions,
              workers: int = 2) -> bool:
        if self._running or not tasks:
            return False
        import threading
        self._cancel = threading.Event()
        self._running = True
        self._total = len(tasks)
        self._done = self._ok = self._failed = self._skipped = self._canceled = 0
        self._failures = []
        self._start_ts = time.perf_counter()
        self.pool.setMaxThreadCount(max(1, min(4, int(workers))))
        self.started.emit(self._total)
        for index, entry in tasks:
            clone = copy.copy(entry)
            clone.plan = replace(entry.plan)
            self.pool.start(ExportWorker(index, clone, clone.plan, options,
                                         self._cancel, self._signals))
        return True

    def cancel(self) -> None:
        if not self._running:
            return
        if self._cancel is not None:
            self._cancel.set()
        self.pool.clear()
        # 队列中未启动的任务不会再回信号，直接计入取消并结束批次
        remaining = max(0, self._total - self._done)
        self._canceled += remaining
        self._done = self._total
        self._maybe_finish()

    def _on_finished(self, payload: dict) -> None:
        if not self._running:
            return
        if payload.get("skipped"):
            self._skipped += 1
        else:
            self._ok += 1
        self._done += 1
        self.itemFinished.emit(payload)
        self.progress.emit(self._done, self._total, payload.get("path", ""))
        self._maybe_finish()

    def _on_failed(self, index: int, path: str, code: str, message: str) -> None:
        if not self._running:
            return
        self._done += 1
        if code == "E_CANCELED":
            self._canceled += 1
        else:
            self._failed += 1
            self._failures.append({"path": path, "code": code, "message": message})
            self.itemFailed.emit({"index": index, "path": path, "code": code,
                                  "message": message})
        self.progress.emit(self._done, self._total, path)
        self._maybe_finish()

    def _maybe_finish(self) -> None:
        if self._done < self._total:
            return
        self._running = False
        elapsed = round(time.perf_counter() - self._start_ts, 2)
        self.finished.emit({
            "total": self._total,
            "ok": self._ok,
            "failed": self._failed,
            "skipped": self._skipped,
            "canceled": self._canceled,
            "elapsed_s": elapsed,
            "failures": list(self._failures),
        })
