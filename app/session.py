"""会话：页面列表、每页计划、撤销栈、解码缓存、批次状态持久化。"""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QObject, Signal

from app.settings import Settings
from core.errors import DeskewError, REJECTED_EXTS, SUPPORTED_EXTS, unsupported_reason
from core.io.decode import decode_bgr
from core.io.probe import probe_image
from core.models import (AngleEstimate, DeskewPlan, ImageProbe, PageAnalysis,
                         PageFrameEstimate, plan_from_dict, plan_to_dict)


@dataclass
class PageEntry:
    id: int
    path: Path
    probe: ImageProbe | None = None
    plan: DeskewPlan = field(default_factory=DeskewPlan)
    analysis: PageAnalysis | None = None
    status: str = "pending"
    error: str | None = None
    exported_path: str | None = None
    exported_at: str | None = None
    error_code: str | None = None

    @property
    def estimate(self) -> AngleEstimate | None:
        return self.analysis.estimate if self.analysis else None

    @property
    def page_frame(self) -> PageFrameEstimate | None:
        return self.analysis.page_frame if self.analysis else None

    @property
    def confidence(self) -> float:
        return self.analysis.estimate.confidence if self.analysis else 0.0

    @property
    def needs_review(self) -> bool:
        est = self.estimate
        return bool(est and (est.needs_review or est.layout != "single"))

    @property
    def review_reasons(self) -> tuple[str, ...]:
        est = self.estimate
        return est.review_reasons if est else ()

    @property
    def modified(self) -> bool:
        p = self.plan
        return bool(
            abs(p.manual_angle_deg) > 1e-9 or p.reconstruction
            or (p.crop_margins is not None and not p.crop_margins.is_zero)
            or p.selection is not None
        )


class SessionService(QObject):
    pagesReset = Signal()
    pageChanged = Signal(int)
    currentChanged = Signal(int)
    undoStateChanged = Signal()

    MAX_UNDO = 50
    CACHE_SIZE = 3

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.entries: list[PageEntry] = []
        self.current = -1
        self._next_id = 1
        self._undo: list[tuple[str, DeskewPlan]] = []
        self._redo: list[tuple[str, DeskewPlan]] = []
        self._edit_snapshot: tuple[str, DeskewPlan] | None = None
        self._cache: OrderedDict[str, object] = OrderedDict()
        self._cache_lock = threading.Lock()

    # ---------- 列表 ----------
    def add_paths(self, paths: Iterable[str | Path], recursive: bool = False
                  ) -> tuple[int, list[tuple[str, str]]]:
        """返回 (新增数, [(路径, 错误信息)])，不阻塞整批。"""
        existing = {str(e.path.resolve()) for e in self.entries}
        collected: list[Path] = []
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                pattern = "**/*" if recursive else "*"
                collected.extend(sorted(
                    q for q in p.glob(pattern)
                    if q.is_file()
                    and (q.suffix.lower() in SUPPORTED_EXTS
                         or q.suffix.lower() in REJECTED_EXTS)
                    and not q.name.startswith(".")
                    and "deskew_out" not in q.parts
                ))
            elif p.is_file():
                collected.append(p)
        added = 0
        errors: list[tuple[str, str]] = []
        for p in collected:
            key = str(p.resolve())
            if key in existing:
                continue
            if p.suffix.lower() not in SUPPORTED_EXTS:
                # 不支持的格式要显式列出（含文件夹批量导入），不假装成功（验收 D-10）
                errors.append((str(p), unsupported_reason(p.suffix)))
                continue
            try:
                probe = probe_image(p)
            except DeskewError as exc:
                errors.append((str(p), exc.display))
                continue
            except Exception as exc:  # 防御：损坏文件不阻塞整批
                errors.append((str(p), f"E_DECODE_FAIL: {exc}"))
                continue
            entry = PageEntry(id=self._next_id, path=p, probe=probe, status="pending")
            self._next_id += 1
            self.entries.append(entry)
            existing.add(key)
            added += 1
        if added:
            self.pagesReset.emit()
            if self.current < 0:
                self.set_current(0)
        return added, errors

    def remove_indices(self, indices: list[int]) -> None:
        for idx in sorted(set(indices), reverse=True):
            if 0 <= idx < len(self.entries):
                self.entries.pop(idx)
        self._undo.clear()
        self._redo.clear()
        self.undoStateChanged.emit()
        if self.entries:
            self.set_current(max(0, min(self.current, len(self.entries) - 1)))
        else:
            self.current = -1
            self.currentChanged.emit(-1)
        self.pagesReset.emit()

    def clear(self) -> None:
        self.entries.clear()
        self.current = -1
        self._undo.clear()
        self._redo.clear()
        with self._cache_lock:
            self._cache.clear()
        self.undoStateChanged.emit()
        self.pagesReset.emit()
        self.currentChanged.emit(-1)

    def set_current(self, index: int) -> None:
        if index == self.current:
            return
        self.current = index if 0 <= index < len(self.entries) else -1
        self.currentChanged.emit(self.current)

    def entry(self, index: int | None = None) -> PageEntry | None:
        i = self.current if index is None else index
        if 0 <= i < len(self.entries):
            return self.entries[i]
        return None

    def index_of(self, path: Path) -> int:
        key = str(path)
        for i, e in enumerate(self.entries):
            if str(e.path) == key:
                return i
        return -1

    # ---------- 计划 ----------
    def set_plan(self, index: int, plan: DeskewPlan, record_undo: bool = True) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        if record_undo and plan != entry.plan:
            self._undo.append((str(entry.path), entry.plan))
            if len(self._undo) > self.MAX_UNDO:
                self._undo.pop(0)
            self._redo.clear()
            self.undoStateChanged.emit()
        entry.plan = plan
        self._refresh_status(entry)
        self.pageChanged.emit(index)

    def begin_edit(self, index: int) -> None:
        """连续拖拽（滑杆）前记录快照，松手时合并为一个撤销点。"""
        entry = self.entry(index)
        self._edit_snapshot = (str(entry.path), entry.plan) if entry else None

    def commit_edit(self, index: int) -> None:
        snapshot = getattr(self, "_edit_snapshot", None)
        self._edit_snapshot = None
        entry = self.entry(index)
        if not snapshot or entry is None or snapshot[0] != str(entry.path):
            return
        if snapshot[1] != entry.plan:
            self._undo.append(snapshot)
            if len(self._undo) > self.MAX_UNDO:
                self._undo.pop(0)
            self._redo.clear()
            self.undoStateChanged.emit()

    def refresh_status(self, index: int) -> None:
        entry = self.entry(index)
        if entry is not None:
            self._refresh_status(entry)
            self.pageChanged.emit(index)

    def reset_page(self, index: int) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        self.set_plan(index, entry.plan.cleared())

    def reset_all(self) -> None:
        changed = False
        for i, entry in enumerate(self.entries):
            cleared = entry.plan.cleared()
            if cleared == entry.plan:
                continue
            self._undo.append((str(entry.path), entry.plan))
            if len(self._undo) > self.MAX_UNDO:
                self._undo.pop(0)
            entry.plan = cleared
            self._refresh_status(entry)
            self.pageChanged.emit(i)
            changed = True
        if changed:
            self._redo.clear()
            self.undoStateChanged.emit()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> int:
        if not self._undo:
            return -1
        path, plan = self._undo.pop()
        idx = self.index_of(Path(path))
        if idx < 0:
            return self.undo()
        entry = self.entries[idx]
        self._redo.append((path, entry.plan))
        entry.plan = plan
        self._refresh_status(entry)
        self.set_current(idx)
        self.pageChanged.emit(idx)
        self.undoStateChanged.emit()
        return idx

    def redo(self) -> int:
        if not self._redo:
            return -1
        path, plan = self._redo.pop()
        idx = self.index_of(Path(path))
        if idx < 0:
            return self.redo()
        entry = self.entries[idx]
        self._undo.append((path, entry.plan))
        entry.plan = plan
        self._refresh_status(entry)
        self.set_current(idx)
        self.pageChanged.emit(idx)
        self.undoStateChanged.emit()
        return idx

    # ---------- 分析 ----------
    def apply_analysis(self, index: int, analysis: PageAnalysis) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        entry.analysis = analysis
        entry.error = None
        entry.error_code = None
        if entry.status == "failed":
            entry.status = "pending"
        est = analysis.estimate
        applied = est.angle_deg if est.applied else 0.0
        plan = replace(entry.plan, auto_angle_deg=round(float(applied), 2))
        if not plan.reconstruct_manual and analysis.page_frame.valid:
            plan = replace(
                plan,
                reconstruct_angle_deg=round(float(analysis.page_frame.angle_deg), 2),
                reconstruct_source=analysis.page_frame.source,
            )
        entry.plan = plan
        self._refresh_status(entry)
        self.pageChanged.emit(index)

    def set_error(self, index: int, code: str, message: str) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        entry.status = "failed"
        entry.error_code = code
        entry.error = message
        self.pageChanged.emit(index)

    @staticmethod
    def _refresh_status(entry: PageEntry) -> None:
        if entry.status == "failed":
            return
        if entry.exported_path:
            entry.status = "exported"
            return
        if entry.analysis is None:
            entry.status = "pending"
            return
        est = entry.analysis.estimate
        if est.method == "blank" or est.confidence < 0.4:
            entry.status = "low_confidence"
        elif est.needs_review or est.layout != "single":
            entry.status = "review"
        elif entry.modified:
            entry.status = "adjusted"
        else:
            entry.status = "ready"

    def mark_exported(self, index: int, output: str) -> None:
        entry = self.entry(index)
        if entry is None:
            return
        entry.exported_path = output
        entry.exported_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry.status = "exported"
        entry.error = None
        entry.error_code = None
        self.pageChanged.emit(index)

    # ---------- 解码缓存 ----------
    def image_for(self, entry: PageEntry):
        key = str(entry.path)
        with self._cache_lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        bgr, probe = decode_bgr(entry.path, entry.probe)
        if entry.probe is None:
            entry.probe = probe
        with self._cache_lock:
            self._cache[key] = bgr
            self._cache.move_to_end(key)
            while len(self._cache) > self.CACHE_SIZE:
                self._cache.popitem(last=False)
        return bgr

    # ---------- 持久化 ----------
    def save_session(self) -> None:
        if not self.settings.get("general", "restore_last_batch", True):
            return
        data = {
            "version": 1,
            "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "current": self.current,
            "pages": [
                {
                    "path": str(e.path),
                    "plan": plan_to_dict(e.plan),
                    "status": e.status,
                    "exported_path": e.exported_path,
                    "exported_at": e.exported_at,
                }
                for e in self.entries
            ],
        }
        try:
            path = self.settings.session_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            import os
            os.replace(tmp, path)
        except OSError:
            pass

    def has_saved_session(self) -> bool:
        return self.settings.session_path().exists()

    def load_session(self) -> int:
        path = self.settings.session_path()
        if not path.exists():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        entries: list[PageEntry] = []
        for item in data.get("pages", []):
            p = Path(item.get("path", ""))
            try:
                if not p.exists():
                    continue
                probe = probe_image(p)
            except Exception:
                continue
            entry = PageEntry(id=self._next_id, path=p, probe=probe,
                              plan=plan_from_dict(item.get("plan", {})),
                              status=item.get("status", "pending"),
                              exported_path=item.get("exported_path"),
                              exported_at=item.get("exported_at"))
            self._next_id += 1
            entries.append(entry)
        self.entries = entries
        if self.entries:
            self.current = max(0, min(int(data.get("current", 0)), len(self.entries) - 1))
        self.pagesReset.emit()
        self.currentChanged.emit(self.current)
        return len(entries)
