"""应用入口：QApplication + 依赖装配 + 全局异常记录。"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.batch import BatchRunner
from app.logging_setup import LogService
from app.preview import PreviewService
from app.session import SessionService
from app.settings import Settings
from ui.main_window import MainWindow
from ui.theme import APP_QSS


def _install_exception_hook(log: LogService) -> None:
    def hook(exc_type, exc_value, exc_tb):
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            log.log("未捕获异常", level="ERROR", error=text[:2000])
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = hook


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName("FengZheng")
    app.setApplicationName("AncientBookDeskew")
    app.setApplicationDisplayName("丹梁 · 古籍纠偏")
    app.setStyle("Fusion")
    app.setStyleSheet(APP_QSS)

    settings = Settings()
    log = LogService(settings)
    session = SessionService(settings)
    preview = PreviewService(session)
    batch = BatchRunner()
    window = MainWindow(settings, log, session, preview, batch)
    _install_exception_hook(log)
    window.show()
    log.log("启动", result="应用已打开")
    QTimer.singleShot(250, window.maybe_restore_session)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
