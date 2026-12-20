"""菜单排版回归：内边距、快捷键留白、分隔线缩进、选中高亮内缩。

用离屏渲染逐像素量测，避免只断言样式表字符串（那样无法发现 Qt 未生效）。
"""

from __future__ import annotations

import os
from collections import Counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DESKEW_NO_RESUME", "1")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QAction, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

from app.batch import BatchRunner  # noqa: E402
from app.logging_setup import LogService  # noqa: E402
from app.preview import PreviewService  # noqa: E402
from app.session import SessionService  # noqa: E402
from app.settings import Settings  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import APP_QSS  # noqa: E402

MIN_LEFT_PAD = 14        # 文字距菜单左边缘的最小留白（px）
MIN_RIGHT_PAD = 18       # 快捷键/文字距右边缘的最小留白（px）
MIN_VERTICAL_PAD = 8     # 单项高度相对字高的最小增量（上下内边距之和，px）
MIN_SEPARATOR_INSET = 8  # 分隔线左右最小缩进
MIN_HIGHLIGHT_INSET = 5  # 选中高亮距菜单左右边缘的最小内缩


@pytest.fixture(scope="module")
def themed_app():
    application = QApplication.instance() or QApplication([])
    previous = application.styleSheet()
    application.setStyle("Fusion")
    application.setStyleSheet(APP_QSS)
    yield application
    application.setStyleSheet(previous)


@pytest.fixture()
def window(themed_app, tmp_path):
    os.environ["DESKEW_CONFIG_DIR"] = str(tmp_path / "cfg")
    os.environ["DESKEW_DATA_DIR"] = str(tmp_path / "data")
    settings = Settings(path=tmp_path / "cfg" / "settings.json")
    session = SessionService(settings)
    window = MainWindow(settings, LogService(settings), session,
                        PreviewService(session), BatchRunner())
    window.show()
    themed_app.processEvents()
    yield window
    window.close()


def _grab(menu: QMenu, app: QApplication) -> QImage:
    menu.popup(QPoint(40, 40))
    for _ in range(3):
        app.processEvents()
    menu.adjustSize()
    app.processEvents()
    return menu.grab().toImage().convertToFormat(QImage.Format_RGB32)


def _background(image: QImage) -> tuple[int, int, int]:
    """菜单底色：取整幅出现次数最多的颜色（文字/边框占比很小）。"""
    counter = Counter()
    for y in range(0, image.height(), 3):
        for x in range(0, image.width(), 3):
            counter[image.pixelColor(x, y).getRgb()[:3]] += 1
    return counter.most_common(1)[0][0]


def _diff(color, background) -> int:
    return sum(abs(a - b) for a, b in zip(color, background))


def _ink_span(image: QImage, rect, background) -> tuple[int, int] | None:
    xs: list[int] = []
    for y in range(rect.top() + 3, rect.bottom() - 2):
        for x in range(2, image.width() - 1):
            if _diff(image.pixelColor(x, y).getRgb()[:3], background) > 60:
                xs.append(x)
    return (min(xs), max(xs)) if xs else None


def _assert_menu_padding(menu: QMenu, app: QApplication) -> None:
    image = _grab(menu, app)
    background = _background(image)
    items = [a for a in menu.actions() if not a.isSeparator()]
    assert items, "菜单应至少有一个可点击项"
    # 字高随平台字体不同（Windows 微软雅黑比 Linux Noto 矮），垂直留白按字高度量
    font_height = menu.fontMetrics().height()
    for action in items:
        geometry = menu.actionGeometry(action)
        span = _ink_span(image, geometry, background)
        assert span is not None, f"{action.text()} 未渲染出文字"
        left, right = span
        assert left >= MIN_LEFT_PAD, f"{action.text()} 左内边距过小：{left}px"
        assert image.width() - 1 - right >= MIN_RIGHT_PAD, (
            f"{action.text()} 右侧留白过小：{image.width() - 1 - right}px")
        assert geometry.height() >= font_height + MIN_VERTICAL_PAD, (
            f"{action.text()} 上下内边距过小：{geometry.height()}px（字高 {font_height}px）")
    menu.close()
    app.processEvents()


def test_menubar_menus_have_comfortable_padding(window, themed_app):
    menus = [action.menu() for action in window.menuBar().actions() if action.menu()]
    assert [action.text() for action in window.menuBar().actions()][:4] == [
        "文件", "编辑", "视图", "帮助"]
    for menu in menus:
        _assert_menu_padding(menu, themed_app)


def test_separator_is_indented(window, themed_app):
    menu = window.menuBar().actions()[0].menu()      # 文件
    separators = [a for a in menu.actions() if a.isSeparator()]
    assert separators, "文件菜单应包含分隔线"
    image = _grab(menu, themed_app)
    background = _background(image)
    geometry = menu.actionGeometry(separators[0])
    best: list[int] = []
    for y in range(geometry.top(), geometry.bottom() + 1):
        xs = [x for x in range(2, image.width() - 2)
              if _diff(image.pixelColor(x, y).getRgb()[:3], background) > 12]
        if len(xs) > len(best) and len(xs) > image.width() // 2:
            best = xs
    assert best, "未找到分隔线像素"
    assert min(best) >= MIN_SEPARATOR_INSET
    assert max(best) <= image.width() - 1 - MIN_SEPARATOR_INSET
    menu.close()
    themed_app.processEvents()


def test_selected_highlight_is_inset(window, themed_app):
    menu = window.menuBar().actions()[0].menu()
    target = next(a for a in menu.actions() if not a.isSeparator() and a.isEnabled())
    _grab(menu, themed_app)
    menu.setActiveAction(target)
    themed_app.processEvents()
    image = menu.grab().toImage().convertToFormat(QImage.Format_RGB32)
    background = _background(image)
    row = menu.actionGeometry(target).center().y()
    xs = [x for x in range(2, image.width() - 2)     # 跳过 1px 边框
          if _diff(image.pixelColor(x, row).getRgb()[:3], background) > 12]
    assert xs, "选中项未绘制高亮"
    assert min(xs) >= MIN_HIGHLIGHT_INSET
    assert max(xs) <= image.width() - 1 - MIN_HIGHLIGHT_INSET
    assert max(xs) - min(xs) < image.width() - 2 * MIN_HIGHLIGHT_INSET
    menu.close()
    themed_app.processEvents()


def test_context_menu_uses_same_padding(window, themed_app):
    """右键菜单（普通 QMenu）沿用全局样式，与菜单栏下拉一致。"""
    menu = QMenu(window)
    menu.addAction(QAction("复制参数", menu))
    menu.addAction(QAction("粘贴参数", menu))
    menu.addSeparator()
    menu.addAction(QAction("导出当前页…", menu))
    _assert_menu_padding(menu, themed_app)
    menu.deleteLater()
