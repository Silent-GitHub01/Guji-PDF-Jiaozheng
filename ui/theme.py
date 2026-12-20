"""古籍宣纸风格主题（全部离线，无外部字体与网络依赖）。"""

APP_QSS = """
QWidget {
    font-family: "Microsoft YaHei UI", "Noto Sans CJK SC", "PingFang SC", sans-serif;
    font-size: 13px;
    color: #2f2a22;
}
QMainWindow, QDialog { background: #f3ede1; }
QMenuBar, QMenu, QToolBar, QStatusBar {
    background: #ece3d2;
    border: none;
}
/* 菜单栏：文字不贴边，选中高亮留出内缩 */
QMenuBar {
    padding: 2px 6px;
    spacing: 2px;
}
QMenuBar::item {
    background: transparent;
    padding: 5px 12px;
    margin: 2px 1px;
    border-radius: 5px;
}
QMenuBar::item:selected { background: #d9c9a8; }
QMenuBar::item:pressed { background: #e3d4b6; }
/* 下拉菜单：上下留白 + 左右内边距，文字/快捷键都不贴边 */
QMenu {
    background: #f7f1e4;
    border: 1px solid #d3c5a8;
    padding: 6px 0px;
}
QMenu::item {
    background: transparent;
    padding: 7px 34px 7px 22px;
    margin: 1px 8px;
    border-radius: 5px;
}
QMenu::item:selected { background: #d9c9a8; }
QMenu::item:disabled { color: #a79c89; background: transparent; }
/* 分隔线左右缩进，不顶到菜单边缘 */
QMenu::separator {
    height: 1px;
    background: #d3c5a8;
    margin: 5px 14px;
}
QMenu::right-arrow {
    width: 10px;
    height: 10px;
    margin-right: 6px;
}
QToolBar { spacing: 6px; padding: 4px 8px; border-bottom: 1px solid #d8cdb8; }
QToolBar QToolButton {
    padding: 5px 10px;
    border: 1px solid transparent;
    border-radius: 5px;
}
QToolBar QToolButton:hover { background: #e2d5bc; border-color: #cdbb98; }
QStatusBar { border-top: 1px solid #d8cdb8; }
QLabel#Muted { color: #7c705c; font-size: 12px; }
QLabel#FileLabel { font-weight: bold; font-size: 14px; color: #4e3d24; }
QLabel#BatchTitle { font-weight: bold; font-size: 15px; color: #4e3d24; }
QLabel#AutoAngle { color: #5b4a2f; }
QLabel#FinalAngle { font-weight: bold; font-size: 15px; color: #7a4b12; }
QLabel#Warn { color: #a35a00; background: #fdf3df; border: 1px solid #f0dcae;
              border-radius: 4px; padding: 5px; }
QLabel#Banner { color: #7a4b12; background: #fbf0d6; border: 1px solid #e4cc95;
                border-radius: 5px; padding: 6px; }
QGroupBox {
    border: 1px solid #d8cdb8;
    border-radius: 6px;
    margin-top: 12px;
    background: #faf6ec;
    font-weight: bold;
    color: #5b4a2f;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    top: 2px;
    padding: 0 5px;
}
QListWidget#PageList {
    background: #fbf8f0;
    border: 1px solid #d8cdb8;
    border-radius: 5px;
    outline: none;
}
QListWidget#PageList::item {
    border-bottom: 1px solid #eee5d3;
    padding: 4px;
}
QListWidget#PageList::item:selected {
    background: #e6d6b4;
    color: #3d2f1a;
}
QGraphicsView#PreviewView {
    background: #2c2a26;
    border: 1px solid #524c40;
    border-radius: 4px;
}
QPushButton, QToolButton {
    background: #f7f1e4;
    border: 1px solid #cbb995;
    border-radius: 5px;
    padding: 5px 10px;
}
QGroupBox QPushButton { padding: 4px 5px; }
QGroupBox QComboBox, QGroupBox QDoubleSpinBox, QGroupBox QSpinBox { padding: 3px 4px; }
QPushButton:hover, QToolButton:hover { background: #efe4cf; }
QPushButton:pressed, QToolButton:pressed { background: #e3d4b6; }
QPushButton:checked { background: #dcc59a; border-color: #a98c56; }
QPushButton:disabled, QToolButton:disabled { color: #a79c89; border-color: #ddd4c4; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {
    background: #fffdf8;
    border: 1px solid #cbb995;
    border-radius: 4px;
    padding: 4px 6px;
    selection-background-color: #d9c9a8;
}
QComboBox::drop-down { border: none; width: 18px; }
QSlider::groove:horizontal {
    height: 6px;
    background: #e2d7c1;
    border-radius: 3px;
}
QSlider::sub-page:horizontal { background: #b99b63; border-radius: 3px; }
QSlider::handle:horizontal {
    width: 14px;
    margin: -5px 0;
    border-radius: 7px;
    background: #8a6a35;
    border: 1px solid #6d5126;
}
QScrollArea { border: none; background: transparent; }
QSplitter::handle { background: #e4dac6; width: 4px; }
QProgressBar {
    border: 1px solid #cbb995;
    border-radius: 4px;
    background: #fffdf8;
    text-align: center;
    font-size: 11px;
}
QProgressBar::chunk { background: #a98c56; border-radius: 3px; }
QTableWidget {
    background: #fffdf8;
    border: 1px solid #d8cdb8;
    gridline-color: #eee5d3;
}
QHeaderView::section {
    background: #ece3d2;
    border: none;
    border-right: 1px solid #d8cdb8;
    padding: 4px;
}
QDockWidget { titlebar-close-icon: none; }
QDockWidget::title {
    background: #ece3d2;
    padding: 6px;
    border-top: 1px solid #d8cdb8;
}
"""
