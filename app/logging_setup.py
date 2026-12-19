"""操作日志：JSONL 按日轮转，内存保留最近记录供面板筛选与导出 CSV。"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from app.settings import Settings

FIELDS = ["time", "level", "action", "file", "path", "auto_angle", "manual_angle",
          "final_angle", "confidence", "reconstruct", "reconstruct_angle",
          "reconstruct_source", "fill", "crop", "selection", "elapsed_ms",
          "result", "error", "batch_id"]


class LogService(QObject):
    appended = Signal(dict)

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.dir = settings.log_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._records: deque[dict] = deque(maxlen=5000)
        self._lock = threading.Lock()
        self._cleanup()

    def _path_for_today(self) -> Path:
        return self.dir / f"app-{time.strftime('%Y%m%d')}.jsonl"

    def _cleanup(self) -> None:
        days = int(self.settings.get("log", "retention_days", 30) or 30)
        cutoff = time.time() - days * 86400
        try:
            for p in self.dir.glob("app-*.jsonl"):
                if p.stat().st_mtime < cutoff:
                    p.unlink()
        except OSError:
            pass

    def log(self, action: str, level: str = "INFO", **fields) -> dict:
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "level": level.upper(), "action": action}
        for key in FIELDS:
            if key in ("time", "level", "action"):
                continue
            if key in fields and fields[key] is not None:
                value = fields[key]
                if isinstance(value, float):
                    value = round(value, 4)
                record[key] = value
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            self._records.appendleft(record)
            try:
                with open(self._path_for_today(), "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        self.appended.emit(record)
        return record

    def records(self, level: str | None = None, keyword: str = "") -> list[dict]:
        with self._lock:
            data = list(self._records)
        if level and level not in ("全部", "ALL"):
            data = [r for r in data if r.get("level") == level]
        if keyword:
            kw = keyword.lower()
            data = [r for r in data if kw in json.dumps(r, ensure_ascii=False).lower()]
        return data

    def export_csv(self, path: Path, records: list[dict] | None = None) -> Path:
        data = records if records is not None else self.records()
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for record in data:
            writer.writerow(record)
        path.write_text("\ufeff" + buf.getvalue(), encoding="utf-8")
        return path
