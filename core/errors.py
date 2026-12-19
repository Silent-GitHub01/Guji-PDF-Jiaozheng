"""统一错误码：``Code: message``，便于日志分流与 UI 提示（架构 §3.4）。"""

from __future__ import annotations


class DeskewError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

    @property
    def display(self) -> str:
        return f"{self.code}: {self.message}"


E_IMPORT_UNSUPPORTED = "E_IMPORT_UNSUPPORTED"
E_DECODE_FAIL = "E_DECODE_FAIL"
E_TOO_LARGE = "E_TOO_LARGE"
E_ESTIMATE_LOW_CONF = "E_ESTIMATE_LOW_CONF"
E_RENDER_FAIL = "E_RENDER_FAIL"
E_EXPORT_EXISTS = "E_EXPORT_EXISTS"
E_CANCELED = "E_CANCELED"
E_DISK_FULL = "E_DISK_FULL"
E_NO_PERM = "E_NO_PERM"
E_IO = "E_IO"

SUPPORTED_EXTS = {".tif", ".tiff", ".jpg", ".jpeg", ".png", ".bmp"}

# 文件夹导入时**显式报错**的常见扫描件/图像格式：不再静默跳过（PRD E8 / 验收 D-10）
REJECTED_EXTS = {
    ".pdf", ".gif", ".webp", ".jp2", ".j2k", ".psd", ".svg", ".heic", ".heif",
    ".raw", ".dng", ".cr2", ".nef", ".arw", ".ico", ".tga", ".avif",
}


def unsupported_reason(ext: str) -> str:
    """不支持格式的统一提示语。"""
    ex = (ext or "").lower()
    name = ex.lstrip(".").upper() or "未知格式"
    if ex in REJECTED_EXTS:
        return f"E_IMPORT_UNSUPPORTED: 暂不支持 {name} 格式，请先转换为 JPG/PNG/TIFF 后再导入"
    return f"E_IMPORT_UNSUPPORTED: 暂不支持该格式（{name}）"
