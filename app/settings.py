"""设置持久化：JSON 文件存于系统配置目录，支持快捷键与导出默认值。"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from core.models import ExportOptions

SHORTCUT_DEFAULTS = {
    "open_files": "Ctrl+O",
    "open_folder": "Ctrl+Shift+O",
    "export_batch": "Ctrl+Shift+S",
    "estimate_current": "A",
    "estimate_all": "Ctrl+Shift+A",
    "angle_minus": "[",
    "angle_plus": "]",
    "angle_minus_coarse": "Shift+[",
    "angle_plus_coarse": "Shift+]",
    "reset_angle": "0",
    "toggle_reconstruct": "R",
    "selection_tool": "B",
    "crop_tool": "C",
    "square_lock": "Ctrl+L",
    "hold_original": "Space",
    "compare_split": "Tab",
    "prev_page": "Left",
    "next_page": "Right",
    "apply_next": "Ctrl+Enter",
    "undo": "Ctrl+Z",
    "redo": "Ctrl+Shift+Z",
    "fit": "F",
    "zoom_100": "1",
    "logs": "F12",
    "settings": "Ctrl+,",
    "help": "F1",
    "collapse_left": "Ctrl+1",
    "collapse_right": "Ctrl+2",
}

DEFAULTS: dict = {
    "general": {
        "language": "zh_CN",
        "restore_last_batch": True,
        "recursive_import": False,
        "thumbnail_size": 96,
    },
    "estimate": {
        "auto_analyze": True,
        "confidence_auto": 0.7,
        "confidence_review": 0.4,
    },
    "correct": {
        "default_reconstruction": False,
        "reconstruct_margin": 0.0,
        "fill": "paper",
    },
    "crop": {
        "unit": "px",
        "max_ratio": 0.2,
    },
    "export": {
        "output_dir": "",
        "format": "keep",
        "jpeg_quality": 95,
        "tiff_lzw": True,
        "suffix": "_deskew",
        "on_exists": "rename",
        "write_sidecar": True,
        "keep_dpi": True,
    },
    "batch": {
        "workers": 2,
    },
    "log": {
        "retention_days": 30,
        "level": "info",
    },
    "shortcuts": SHORTCUT_DEFAULTS,
}


def config_dir() -> Path:
    override = os.environ.get("DESKEW_CONFIG_DIR")
    if override:
        return Path(override)
    base = QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation)
    if not base:
        base = str(Path.home() / ".config" / "AncientBookDeskew")
    return Path(base)


def data_dir() -> Path:
    override = os.environ.get("DESKEW_DATA_DIR")
    if override:
        return Path(override)
    base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
    if not base:
        base = str(Path.home() / ".local" / "share" / "AncientBookDeskew")
    return Path(base)


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or (config_dir() / "settings.json")
        self.data: dict = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.data = _merge(copy.deepcopy(DEFAULTS), raw)
        except (OSError, ValueError):
            self.data = copy.deepcopy(DEFAULTS)
        # 新增快捷键项的默认值补齐
        for key, value in SHORTCUT_DEFAULTS.items():
            self.data["shortcuts"].setdefault(key, value)

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def get(self, section: str, key: str, default=None):
        return self.data.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value) -> None:
        self.data.setdefault(section, {})[key] = value

    def shortcut(self, name: str) -> str:
        return self.data.get("shortcuts", {}).get(name, SHORTCUT_DEFAULTS.get(name, ""))

    def set_shortcut(self, name: str, sequence: str) -> None:
        self.data.setdefault("shortcuts", {})[name] = sequence

    def reset_shortcuts(self) -> None:
        self.data["shortcuts"] = dict(SHORTCUT_DEFAULTS)

    def export_options(self) -> ExportOptions:
        e = self.data.get("export", {})
        return ExportOptions(
            output_dir=e.get("output_dir", ""),
            format=e.get("format", "keep"),
            jpeg_quality=int(e.get("jpeg_quality", 95)),
            tiff_lzw=bool(e.get("tiff_lzw", True)),
            suffix=e.get("suffix", "_deskew"),
            on_exists=e.get("on_exists", "rename"),
            write_sidecar=bool(e.get("write_sidecar", True)),
            keep_dpi=bool(e.get("keep_dpi", True)),
        )

    def session_path(self) -> Path:
        return data_dir() / "session.json"

    def log_dir(self) -> Path:
        return data_dir() / "logs"


def _merge(base: dict, override: dict) -> dict:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _merge(base[key], value)
        else:
            base[key] = value
    return base
