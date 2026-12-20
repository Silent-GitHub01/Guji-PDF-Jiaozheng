"""主窗口：三栏布局、角度/裁切/框选/重构参数、实时预览、批量导出与日志。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (QEvent, QSize, QThreadPool, QTimer, Qt)
from PySide6.QtGui import (QAction, QColor, QIcon, QImage, QKeySequence,
                           QPixmap)
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QCheckBox,
                               QComboBox, QDoubleSpinBox, QFileDialog,
                               QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QProgressDialog,
                               QPushButton, QScrollArea, QSlider,
                               QSpinBox, QSplitter, QStatusBar, QTextEdit,
                               QToolBar, QToolButton, QVBoxLayout, QWidget)

from app.batch import BatchRunner
from app.logging_setup import LogService
from app.preview import PreviewService, map_selection
from app.session import PageEntry, SessionService
from app.settings import Settings
from app.workers import AnalyzeSignals, AnalyzeWorker
from core.geometry.angles import normalize_manual_angle
from core.geometry.crop_guard import crop_max_px
from core.models import CropMargins, DeskewPlan, Rect
from core.render.auto_frame import auto_frame
from ui.actions import LABELS
from ui.dialogs import (BatchExportDialog, HelpDialog, LogPanel,
                        ReconstructPromptDialog, SettingsDialog,
                        ShortcutDialog)
from ui.preview_view import PreviewView

STATUS_SYMBOL = {
    "pending": "○", "measuring": "◔", "ready": "✓", "low_confidence": "⚠",
    "review": "⚑", "adjusted": "✎", "exported": "⤓", "failed": "✕", "skipped": "—",
}
STATUS_COLOR = {
    "pending": "#757575", "measuring": "#1565c0", "ready": "#2e7d32",
    "low_confidence": "#e65100", "review": "#f9a825", "adjusted": "#1565c0",
    "exported": "#1b5e20", "failed": "#c62828", "skipped": "#757575",
}


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, log: LogService,
                 session: SessionService, preview: PreviewService,
                 batch: BatchRunner):
        super().__init__()
        self.settings = settings
        self.log = log
        self.session = session
        self.preview = preview
        self.batch = batch
        self.setWindowTitle("丹梁 · 古籍纠偏（Deskew Studio MVP）")
        self.resize(1500, 920)
        self.setMinimumSize(1280, 800)
        self.setAcceptDrops(True)

        self._syncing = False
        self._pending_fit = True
        self._last_payload: dict | None = None
        self._thumbnails: dict[str, QIcon] = {}
        self._analyzing: set[str] = set()
        self._analysis_gen = 0
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(800)
        self._commit_timer.timeout.connect(self._commit_live_edit)
        self._live_edit_index = -1
        self._live_edit_action = ""
        self._holding = False
        self._session_save_timer = QTimer(self)
        self._session_save_timer.setSingleShot(True)
        self._session_save_timer.setInterval(1500)
        self._session_save_timer.timeout.connect(self.session.save_session)
        self._batch_progress: QProgressDialog | None = None
        self._batch_failures: list[dict] = []
        self._log_panel: LogPanel | None = None

        self._analyze_pool = QThreadPool(self)
        self._analyze_pool.setMaxThreadCount(1)
        self._analyze_signals = AnalyzeSignals(self)
        self._analyze_signals.finished.connect(self._on_analysis_finished)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(35)
        self._preview_timer.timeout.connect(self._do_preview)

        self.acts: dict[str, QAction] = {}
        self._build_actions()
        self._build_ui()
        self._connect_signals()
        self._apply_shortcuts()
        self._update_counts()

    # ================= 构建 =================
    def _build_actions(self) -> None:
        specs = {
            "open_files": self.open_files,
            "open_folder": self.open_folder,
            "export_batch": self.open_batch_export,
            "settings": self.open_settings,
            "estimate_current": self.estimate_current,
            "estimate_all": self.estimate_all,
            "angle_minus": lambda: self._nudge(-0.01),
            "angle_plus": lambda: self._nudge(0.01),
            "angle_minus_coarse": lambda: self._nudge(-0.1),
            "angle_plus_coarse": lambda: self._nudge(0.1),
            "reset_angle": lambda: self._nudge(0.0, absolute=True),
            "toggle_reconstruct": self._toggle_reconstruct,
            "selection_tool": lambda: self.sel_button.toggle(),
            "crop_tool": self._focus_crop,
            "square_lock": lambda: self.square_check.toggle(),
            "hold_original": lambda: None,
            "compare_split": self._toggle_split,
            "prev_page": lambda: self._step_page(-1),
            "next_page": lambda: self._step_page(1),
            "fit": lambda: self.view.fit_view(),
            "zoom_100": lambda: self.view.zoom_actual(),
            "apply_next": self._apply_and_next,
            "undo": self._undo,
            "redo": self._redo,
            "logs": self._toggle_logs,
            "collapse_left": self._toggle_left,
            "collapse_right": self._toggle_right,
            "help": self.open_help,
        }
        for name, slot in specs.items():
            action = QAction(LABELS[name], self)
            action.triggered.connect(lambda checked=False, s=slot: s())
            self.acts[name] = action

    def _build_ui(self) -> None:
        # ---- 工具栏 ----
        bar = QToolBar("主工具栏", self)
        bar.setMovable(False)
        bar.setIconSize(QSize(18, 18))
        self.addToolBar(bar)
        for name in ("open_files", "open_folder", "estimate_all", "export_batch"):
            bar.addAction(self.acts[name])
        bar.addSeparator()
        for name in ("undo", "redo", "compare_split", "logs"):
            bar.addAction(self.acts[name])

        # ---- 中央 ----
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 6, 8, 6)
        self.splitter = QSplitter(Qt.Horizontal)
        root.addWidget(self.splitter, 1)

        self.left_panel = self._build_left()
        center = self._build_center()
        self.right_panel = self._build_right()
        self.splitter.addWidget(self.left_panel)
        self.splitter.addWidget(center)
        self.splitter.addWidget(self.right_panel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([250, 870, 380])
        self.setCentralWidget(central)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)

        # ---- 状态栏 ----
        status = QStatusBar()
        self.setStatusBar(status)
        self.status_label = QLabel("就绪 · 拖入图片或文件夹开始")
        status.addWidget(self.status_label, 1)
        self.count_label = QLabel("")
        status.addPermanentWidget(self.count_label)
        self.cancel_analysis_btn = QToolButton()
        self.cancel_analysis_btn.setText("取消测角")
        self.cancel_analysis_btn.setVisible(False)
        self.cancel_analysis_btn.clicked.connect(self._cancel_analysis)
        status.addPermanentWidget(self.cancel_analysis_btn)
        self.batch_bar = QProgressBar()
        self.batch_bar.setFixedWidth(160)
        self.batch_bar.setVisible(False)
        status.addPermanentWidget(self.batch_bar)
        self.log_btn = QToolButton()
        self.log_btn.setText("日志 F12")
        self.log_btn.clicked.connect(self._toggle_logs)
        status.addPermanentWidget(self.log_btn)
        self.settings_btn = QToolButton()
        self.settings_btn.setText("设置 Ctrl+,")
        self.settings_btn.clicked.connect(self.open_settings)
        status.addPermanentWidget(self.settings_btn)

        # ---- 菜单 ----
        self._build_menu()

    def _build_left(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(220)
        panel.setMaximumWidth(430)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.batch_title = QLabel("批次：未命名")
        self.batch_title.setObjectName("BatchTitle")
        self.batch_sub = QLabel("0 张 · 0 待复核")
        self.batch_sub.setObjectName("Muted")
        layout.addWidget(self.batch_title)
        layout.addWidget(self.batch_sub)
        self.list = QListWidget()
        self.list.setObjectName("PageList")
        self.list.setIconSize(QSize(64, 84))
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setSpacing(2)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        add_file = QPushButton("添加文件")
        add_file.clicked.connect(self.open_files)
        add_dir = QPushButton("添加文件夹")
        add_dir.clicked.connect(self.open_folder)
        remove = QPushButton("移除")
        remove.clicked.connect(self._remove_selected)
        row.addWidget(add_file)
        row.addWidget(add_dir)
        row.addWidget(remove)
        layout.addLayout(row)
        return panel

    def _build_center(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.file_label = QLabel("未选择页面")
        self.file_label.setObjectName("FileLabel")
        self.file_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        head.addWidget(self.file_label, 1)
        self.zoom_label = QLabel("缩放 --")
        self.zoom_label.setObjectName("Muted")
        head.addWidget(self.zoom_label)
        fit = QToolButton()
        fit.setText("适应")
        fit.clicked.connect(lambda: self.view.fit_view())
        fit.setToolTip("适应窗口 (F)")
        one = QToolButton()
        one.setText("1:1")
        one.setToolTip("按原图像素 1:1 显示 (1)")
        one.clicked.connect(lambda: self.view.zoom_actual())
        self.compare_combo = QComboBox()
        self.compare_combo.addItem("单视图", "single")
        self.compare_combo.addItem("分屏对比", "split")
        self.compare_combo.currentIndexChanged.connect(
            lambda _i: self.view.set_mode(self.compare_combo.currentData()))
        head.addWidget(fit)
        head.addWidget(one)
        head.addWidget(QLabel("对比"))
        head.addWidget(self.compare_combo)
        layout.addLayout(head)
        self.view = PreviewView()
        self.view.setObjectName("PreviewView")
        layout.addWidget(self.view, 1)
        hint = QLabel("按住 Space 看原图 · 滚轮缩放 · 中键/抓手平移 · Tab 分屏 · B 框选")
        hint.setObjectName("Muted")
        layout.addWidget(hint)
        return panel

    def _group(self, title: str) -> tuple[QGroupBox, QVBoxLayout]:
        box = QGroupBox(title)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        return box, lay

    def _build_right(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(340)
        scroll.setMaximumWidth(460)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(8)

        # ---- 角度 ----
        box, lay = self._group("角度（顺时针为正）")
        self.auto_label = QLabel("自动角  --")
        self.auto_label.setObjectName("AutoAngle")
        self.auto_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.auto_label)
        row = QHBoxLayout()
        row.addWidget(QLabel("微调"))
        self.manual_spin = QDoubleSpinBox()
        # 范围放宽到 ±360，先接住用户原始输入（如 360），再由 _on_manual_spin 归一化，
        # 避免控件先把 360 截成 45（验收 D-11）
        self.manual_spin.setRange(-360.0, 360.0)
        self.manual_spin.setDecimals(2)
        self.manual_spin.setSingleStep(0.01)
        self.manual_spin.setSuffix(" °")
        self.manual_spin.setKeyboardTracking(False)
        self.manual_spin.valueChanged.connect(self._on_manual_spin)
        self.manual_spin.editingFinished.connect(self._commit_live_edit)
        row.addWidget(self.manual_spin, 1)
        lay.addLayout(row)
        self.manual_slider = QSlider(Qt.Horizontal)
        self.manual_slider.setRange(-4500, 4500)
        self.manual_slider.setSingleStep(1)
        self.manual_slider.setPageStep(10)
        self.manual_slider.sliderPressed.connect(self._begin_live_edit)
        self.manual_slider.valueChanged.connect(self._on_manual_slider)
        self.manual_slider.sliderReleased.connect(self._commit_live_edit)
        lay.addWidget(self.manual_slider)
        self.final_label = QLabel("最终  0.00°")
        self.final_label.setObjectName("FinalAngle")
        lay.addWidget(self.final_label)
        row2 = QHBoxLayout()
        for text, delta in (("−0.01", -0.01), ("+0.01", 0.01)):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _c=False, d=delta: self._nudge(d))
            row2.addWidget(btn, 1)
        zero = QPushButton("归零")
        zero.clicked.connect(lambda: self._nudge(0.0, absolute=True))
        row2.addWidget(zero, 1)
        remeasure = QPushButton("重测")
        remeasure.setToolTip("重测本页 (A)")
        remeasure.clicked.connect(self.estimate_current)
        row2.addWidget(remeasure, 1)
        lay.addLayout(row2)
        self.angle_warn = QLabel("")
        self.angle_warn.setWordWrap(True)
        self.angle_warn.setObjectName("Warn")
        lay.addWidget(self.angle_warn)
        layout.addWidget(box)

        # ---- 裁切 ----
        box, lay = self._group("裁切边距（默认 0，不裁切）")
        self.crop_slider = QSlider(Qt.Horizontal)
        self.crop_slider.setRange(0, 200)
        self.crop_slider.setValue(0)
        self.crop_slider.sliderPressed.connect(lambda: self._begin_live_edit("裁切"))
        self.crop_slider.valueChanged.connect(self._on_crop_slider)
        self.crop_slider.sliderReleased.connect(self._commit_live_edit)
        lay.addWidget(self.crop_slider)
        row = QHBoxLayout()
        self.crop_value = QLabel("0 px")
        row.addWidget(self.crop_value)
        row.addStretch(1)
        self.crop_single = QCheckBox("单边")
        self.crop_single.toggled.connect(self._on_crop_single_toggled)
        row.addWidget(self.crop_single)
        reset_crop = QPushButton("归零")
        reset_crop.clicked.connect(self._reset_crop)
        row.addWidget(reset_crop)
        lay.addLayout(row)
        self.crop_edges = QWidget()
        edge_grid = QGridLayout(self.crop_edges)
        edge_grid.setContentsMargins(0, 0, 0, 0)
        self.edge_spins: dict[str, QSpinBox] = {}
        for i, (key, label) in enumerate((("top", "上"), ("right", "右"),
                                          ("bottom", "下"), ("left", "左"))):
            spin = QSpinBox()
            spin.setRange(0, 5000)
            spin.setSuffix(" px")
            spin.valueChanged.connect(self._on_edge_spin)
            self.edge_spins[key] = spin
            edge_grid.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            edge_grid.addWidget(spin, i // 2, (i % 2) * 2 + 1)
        self.crop_edges.setVisible(False)
        lay.addWidget(self.crop_edges)
        self.output_label = QLabel("输出尺寸 --")
        self.output_label.setObjectName("Muted")
        lay.addWidget(self.output_label)
        self.crop_warn = QLabel("")
        self.crop_warn.setWordWrap(True)
        self.crop_warn.setObjectName("Warn")
        lay.addWidget(self.crop_warn)
        layout.addWidget(box)

        # ---- 框选 ----
        box, lay = self._group("框选（一图一框）")
        row = QHBoxLayout()
        self.sel_button = QPushButton("框选")
        self.sel_button.setCheckable(True)
        self.sel_button.toggled.connect(self._on_selection_tool)
        row.addWidget(self.sel_button)
        clear_sel = QPushButton("清除框选")
        clear_sel.clicked.connect(self._clear_selection)
        row.addWidget(clear_sel)
        self.square_check = QCheckBox("锁正方形")
        self.square_check.toggled.connect(self.view.set_square_lock)
        row.addWidget(self.square_check)
        lay.addLayout(row)
        auto_btn = QPushButton("自动框选纸页")
        auto_btn.setToolTip("按纸面外边界框住整张纸页（含纸张留白与安全余量），"
                            "只改变输出范围，不改动图像内容")
        auto_btn.clicked.connect(self._auto_frame)
        lay.addWidget(auto_btn)
        self.frame_hint = QLabel("")
        self.frame_hint.setWordWrap(True)
        self.frame_hint.setObjectName("Muted")
        self.frame_hint.setVisible(False)
        lay.addWidget(self.frame_hint)
        tip = QLabel("按住 Ctrl 拖拽即时锁定正方形；Esc 取消；Delete 清除。")
        tip.setWordWrap(True)
        tip.setObjectName("Muted")
        lay.addWidget(tip)
        layout.addWidget(box)

        # ---- 画面重构 ----
        box, lay = self._group("画面重构（A 方案）")
        self.rec_check = QCheckBox("摆正纸边 + 紧贴内容 + 四角补纸色")
        self.rec_check.toggled.connect(self._on_reconstruct_toggled)
        lay.addWidget(self.rec_check)
        self.rec_source = QLabel("基准：未启用")
        self.rec_source.setObjectName("Muted")
        lay.addWidget(self.rec_source)
        row = QHBoxLayout()
        row.addWidget(QLabel("重构角"))
        self.rec_angle = QDoubleSpinBox()
        self.rec_angle.setRange(-45.0, 45.0)
        self.rec_angle.setDecimals(2)
        self.rec_angle.setSingleStep(0.01)
        self.rec_angle.setSuffix(" °")
        self.rec_angle.setKeyboardTracking(False)
        self.rec_angle.valueChanged.connect(self._on_rec_angle)
        self.rec_angle.editingFinished.connect(self._commit_live_edit)
        self.rec_angle.setEnabled(False)
        row.addWidget(self.rec_angle, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("留白"))
        self.rec_margin = QDoubleSpinBox()
        self.rec_margin.setRange(0.0, 5.0)
        self.rec_margin.setDecimals(1)
        self.rec_margin.setSingleStep(0.1)
        self.rec_margin.setSuffix(" %")
        self.rec_margin.setKeyboardTracking(False)
        self.rec_margin.valueChanged.connect(self._on_rec_margin)
        self.rec_margin.editingFinished.connect(self._commit_live_edit)
        row.addWidget(self.rec_margin, 1)
        row.addWidget(QLabel("填充"))
        self.fill_combo = QComboBox()
        self.fill_combo.addItem("纸色", "paper")
        self.fill_combo.addItem("白", "white")
        self.fill_combo.currentIndexChanged.connect(self._on_fill_changed)
        row.addWidget(self.fill_combo)
        lay.addLayout(row)
        self.rec_banner = QLabel("")
        self.rec_banner.setWordWrap(True)
        self.rec_banner.setObjectName("Banner")
        self.rec_banner.setVisible(False)
        lay.addWidget(self.rec_banner)
        self.rec_switch = QPushButton("切换纸边基准并双预览")
        self.rec_switch.setVisible(False)
        self.rec_switch.clicked.connect(self._prompt_reconstruct_switch)
        lay.addWidget(self.rec_switch)
        layout.addWidget(box)

        # ---- 输出 ----
        box, lay = self._group("输出")
        row = QHBoxLayout()
        row.addWidget(QLabel("格式"))
        self.format_combo = QComboBox()
        for label, value in (("保持原格式", "keep"), ("TIFF（LZW）", "tiff"),
                             ("JPEG", "jpeg"), ("PNG", "png")):
            self.format_combo.addItem(label, value)
        self.format_combo.currentIndexChanged.connect(self._on_output_changed)
        row.addWidget(self.format_combo, 1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("JPEG 质量"))
        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(60, 100)
        self.quality_spin.setValue(95)
        self.quality_spin.valueChanged.connect(self._on_output_changed)
        row.addWidget(self.quality_spin, 1)
        lay.addLayout(row)
        self.export_btn = QPushButton("批量导出…")
        self.export_btn.clicked.connect(self.open_batch_export)
        lay.addWidget(self.export_btn)
        tip = QLabel("默认另存到源目录 / deskew_out；原图只读，不覆盖。")
        tip.setWordWrap(True)
        tip.setObjectName("Muted")
        lay.addWidget(tip)
        layout.addWidget(box)

        layout.addStretch(1)
        scroll.setWidget(inner)
        self._sync_output_controls()
        return scroll

    def _build_menu(self) -> None:
        menubar = self.menuBar()
        file_menu = menubar.addMenu("文件")
        for name in ("open_files", "open_folder", "export_batch", "settings"):
            file_menu.addAction(self.acts[name])
        shortcuts_action = file_menu.addAction("快捷键设置…")
        shortcuts_action.triggered.connect(self.open_shortcuts)
        file_menu.addSeparator()
        quit_action = file_menu.addAction("退出")
        quit_action.triggered.connect(self.close)

        edit_menu = menubar.addMenu("编辑")
        edit_menu.addAction(self.acts["undo"])
        edit_menu.addAction(self.acts["redo"])
        edit_menu.addSeparator()
        edit_menu.addAction(self.acts["estimate_current"])
        edit_menu.addAction(self.acts["estimate_all"])
        edit_menu.addAction(self.acts["reset_angle"])
        reset_all = edit_menu.addAction("重置全部页参数…")
        reset_all.triggered.connect(self._reset_all)

        view_menu = menubar.addMenu("视图")
        view_menu.addAction(self.acts["fit"])
        view_menu.addAction(self.acts["zoom_100"])
        view_menu.addAction(self.acts["compare_split"])
        view_menu.addAction(self.acts["logs"])
        view_menu.addSeparator()
        view_menu.addAction(self.acts["collapse_left"])
        view_menu.addAction(self.acts["collapse_right"])

        help_menu = menubar.addMenu("帮助")
        help_menu.addAction(self.acts["help"])
        about = help_menu.addAction("关于")
        about.triggered.connect(self._about)

    # ================= 连接 =================
    def _connect_signals(self) -> None:
        self.session.pagesReset.connect(self._on_pages_reset)
        self.session.pageChanged.connect(self._on_page_changed)
        self.session.currentChanged.connect(self._on_current_changed)
        self.session.undoStateChanged.connect(self._on_undo_state)
        self.preview.rendered.connect(self._on_preview_rendered)
        self.preview.failed.connect(self._on_preview_failed)
        self.batch.started.connect(self._on_batch_started)
        self.batch.progress.connect(self._on_batch_progress)
        self.batch.itemFinished.connect(self._on_batch_item)
        self.batch.itemFailed.connect(self._on_batch_failed)
        self.batch.finished.connect(self._on_batch_finished)
        self.view.selectionCommitted.connect(self._on_selection_committed)
        self.view.zoomChanged.connect(
            lambda pct: self.zoom_label.setText(f"缩放 {pct:.0f}%"))
        self.list.currentRowChanged.connect(self._on_row_changed)
        self.list.itemSelectionChanged.connect(self._update_counts)
        QApplication.instance().installEventFilter(self)

    def _apply_shortcuts(self) -> None:
        special = {"hold_original", "prev_page", "next_page"}
        for name, action in self.acts.items():
            seq = self.settings.shortcut(name)
            action.setToolTip(f"{LABELS[name]}  ({seq})" if seq else LABELS[name])
            if name in special:
                action.setShortcut(QKeySequence())
                action.setShortcutContext(Qt.WindowShortcut)
                continue
            key_seq = QKeySequence(seq)
            action.setShortcut(key_seq)
            # 单键（无 Ctrl/Alt/Meta）由 eventFilter 统一处理，避免输入框争抢；
            # QAction 仅在菜单/工具栏上下文显示并保留快捷键文案。
            text = key_seq.toString()
            has_modifier = any(text.startswith(p) for p in ("Ctrl+", "Alt+", "Meta+"))
            if has_modifier:
                action.setShortcutContext(Qt.WindowShortcut)
            else:
                action.setShortcutContext(Qt.WidgetShortcut)

    # ================= 事件 =================
    def _is_text_input(self, widget) -> bool:
        return isinstance(widget, (QLineEdit, QAbstractSpinBox, QTextEdit,
                                   QPlainTextEdit))

    def _matches(self, event, sequence: str) -> bool:
        if not sequence:
            return False
        try:
            combo = int(event.modifiers().value) | int(event.key())
            return QKeySequence(combo).toString() == QKeySequence(sequence).toString()
        except Exception:
            return False

    def eventFilter(self, obj, event) -> bool:
        if not self.isVisible() or QApplication.activeModalWidget() is not None:
            return super().eventFilter(obj, event)
        etype = event.type()
        focus = QApplication.focusWidget()
        if etype == QEvent.KeyPress and not event.isAutoRepeat():
            if self._is_text_input(focus):
                return super().eventFilter(obj, event)
            if self._matches(event, self.settings.shortcut("hold_original")):
                if not self._holding:
                    self._holding = True
                    self.view.show_original(True)
                return True
            if self._matches(event, self.settings.shortcut("prev_page")):
                self._step_page(-1)
                return True
            if self._matches(event, self.settings.shortcut("next_page")):
                self._step_page(1)
                return True
            if event.key() == Qt.Key_Delete and self.session.entry() is not None:
                if self.session.entry().plan.selection is not None:
                    self._clear_selection()
                    return True
            mods = event.modifiers()
            if not (mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)):
                for name, action in self.acts.items():
                    if name in ("hold_original", "prev_page", "next_page"):
                        continue
                    if action.isEnabled() and self._matches(event, self.settings.shortcut(name)):
                        action.trigger()
                        return True
        elif etype == QEvent.KeyRelease:
            if self._holding and self._matches(event, self.settings.shortcut("hold_original")):
                self._holding = False
                self.view.show_original(False)
                return True
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._import_paths(paths)
            event.acceptProposedAction()

    def closeEvent(self, event) -> None:
        self._analysis_gen += 1
        self._analyze_pool.clear()
        self.preview.pool.clear()
        if self.batch.running:
            self.batch.cancel()
        self.session.save_session()
        self.settings.save()
        super().closeEvent(event)

    # ================= 导入 =================
    def open_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入扫描页", "",
            "图像 (*.tif *.tiff *.jpg *.jpeg *.png *.bmp);;所有文件 (*)")
        if paths:
            self._import_paths(paths)

    def open_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "导入文件夹")
        if path:
            self._import_paths([path])

    def _import_paths(self, paths: list[str]) -> None:
        before = len(self.session.entries)
        added, errors = self.session.add_paths(
            paths, recursive=bool(self.settings.get("general", "recursive_import", False)))
        self.log.log("导入", result=f"新增 {added} 张，失败 {len(errors)} 张")
        # 每个被拒/失败的文件都写日志，避免"静默跳过"（验收 D-10）
        for p, msg in errors:
            self.log.log("导入失败", level="WARN", file=Path(p).name,
                         path=p, error=msg)
        if errors:
            detail = "\n".join(f"{Path(p).name}: {msg}" for p, msg in errors[:12])
            if len(errors) > 12:
                detail += f"\n… 另有 {len(errors) - 12} 个文件未列出，详见日志"
            title = "部分文件未能导入" if added else "没有可导入的文件"
            QMessageBox.warning(self, title, detail)
        if added:
            self.status_label.setText(f"已导入 {added} 张，正在自动测角…")
            if self.settings.get("estimate", "auto_analyze", True):
                self._start_analysis(list(range(before, len(self.session.entries))))
        self._update_counts()

    def _remove_selected(self) -> None:
        rows = sorted({self.list.row(i) for i in self.list.selectedItems()}, reverse=True)
        if rows:
            self.session.remove_indices(rows)

    # ================= 分析 =================
    def _start_analysis(self, indices: list[int]) -> None:
        generation = self._analysis_gen
        queued = 0
        for index in indices:
            entry = self.session.entry(index)
            if entry is None or str(entry.path) in self._analyzing:
                continue
            self._analyzing.add(str(entry.path))
            entry.status = "measuring"
            self._update_item(index)
            worker = AnalyzeWorker(generation, index, entry, self._analyze_signals)
            self._analyze_pool.start(worker)
            queued += 1
        if queued:
            self.status_label.setText(f"正在测角…（队列 {queued} 张）")
            self.cancel_analysis_btn.setVisible(True)

    def _cancel_analysis(self) -> None:
        self._analysis_gen += 1
        self._analyze_pool.clear()
        self._analyzing.clear()
        for i, entry in enumerate(self.session.entries):
            if entry.status == "measuring":
                self.session.refresh_status(i)
                self._update_item(i)
        self.cancel_analysis_btn.setVisible(False)
        self.status_label.setText("已取消测角")
        self.log.log("取消测角", level="WARN")

    def estimate_current(self) -> None:
        index = self.session.current
        if index < 0:
            return
        self._start_analysis([index])

    def estimate_all(self) -> None:
        if not self.session.entries:
            return
        self._analysis_gen += 1
        self._analyze_pool.clear()
        self._analyzing.clear()
        self._start_analysis(list(range(len(self.session.entries))))
        self.log.log("全部重测", result=f"{len(self.session.entries)} 张")

    def _on_analysis_finished(self, generation: int, index: int, path: str,
                              analysis, thumb: QImage | None, error: str, timings: dict) -> None:
        self._analyzing.discard(path)
        if generation != self._analysis_gen:
            return
        idx = self.session.index_of(Path(path))
        if idx < 0:
            return
        if error:
            code = error.split(":", 1)[0] if ":" in error else "E_DECODE_FAIL"
            message = error.split(":", 1)[1].strip() if ":" in error else error
            self.session.set_error(idx, code, message)
            self.log.log("测角失败", level="ERROR", file=Path(path).name, path=path,
                         error=error)
        else:
            if thumb is not None and not thumb.isNull():
                self._thumbnails[path] = QIcon(QPixmap.fromImage(thumb))
            self.session.apply_analysis(idx, analysis)
            est = analysis.estimate
            level = "WARN" if (est.confidence < 0.4 or est.method == "blank"
                               or est.needs_review) else "INFO"
            self.log.log(
                "测角", level=level, file=Path(path).name, path=path,
                auto_angle=est.angle_deg, confidence=est.confidence,
                elapsed_ms=timings.get("worker_ms"), result=est.method,
                error="; ".join(est.warnings) if est.warnings else None,
            )
        self._update_item(idx)
        self._update_counts()
        if not self._analyzing:
            self.status_label.setText(f"测角完成 · 共 {len(self.session.entries)} 张")
            self.cancel_analysis_btn.setVisible(False)
        if idx == self.session.current:
            self._sync_controls()
            self._schedule_preview()

    # ================= 预览 =================
    def _schedule_preview(self, reset_view: bool = False) -> None:
        self._pending_fit = reset_view
        self._preview_timer.start()

    def _do_preview(self) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        width = self.view.viewport().width()
        height = self.view.viewport().height()
        max_side = max(900, min(1800, int(max(width, height) * 1.25)))
        self.preview.request(entry, entry.plan, entry.analysis, max_side=max_side)

    def _on_preview_rendered(self, payload: dict) -> None:
        entry = self.session.entry()
        if entry is None or payload.get("path") != str(entry.path):
            return
        self._last_payload = payload
        pix = QPixmap.fromImage(payload["image"])
        orig = QPixmap.fromImage(payload["original"])
        self.view.set_preview(
            pix, orig, payload["crop_rect"], payload["scale"],
            payload["canvas_size"], (entry.probe.width if entry.probe else pix.width(),
                                     entry.probe.height if entry.probe else pix.height()),
            keep_view=not self._pending_fit,
        )
        self._pending_fit = False
        if payload.get("analysis") is not None and entry.analysis is None:
            idx = self.session.index_of(Path(payload["path"]))
            if idx >= 0:
                self.session.apply_analysis(idx, payload["analysis"])
                self._schedule_preview()
        self._update_output_geometry(payload)
        self._update_warnings(payload.get("warnings", []))

    def _on_preview_failed(self, request_id: int, code: str, message: str) -> None:
        self.status_label.setText(f"{code}: {message}")
        self.log.log("预览失败", level="ERROR", error=f"{code}: {message}")

    def _update_output_geometry(self, payload: dict) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        cw, ch = payload["canvas_size"]
        max_crop = crop_max_px(cw, ch, float(self.settings.get("crop", "max_ratio", 0.2)))
        self.crop_slider.blockSignals(True)
        self.crop_slider.setRange(0, max(0, max_crop))
        self.crop_slider.blockSignals(False)
        crop = payload["crop_rect"]
        self.output_label.setText(
            f"输出 {int(round(crop.w))}×{int(round(crop.h))} px"
            f"（画布 {cw}×{ch}）")
        self.crop_value.setText(f"{int(round(entry.plan.crop_margins.left)) if entry.plan.crop_margins else 0} px")

    def _update_warnings(self, render_warnings: list[str]) -> None:
        entry = self.session.entry()
        warnings: list[str] = []
        if entry and entry.analysis:
            warnings.extend(entry.analysis.estimate.warnings)
            warnings.extend(entry.analysis.page_frame.warnings)
        crop_msgs = [w for w in (render_warnings or []) if "裁切" in w]
        warnings.extend(w for w in (render_warnings or []) if "裁切" not in w)
        text = "；".join(dict.fromkeys(w for w in warnings if w))
        self.angle_warn.setText(text)
        self.angle_warn.setVisible(bool(text))
        if entry and entry.plan.selection is not None:
            self.crop_warn.setText("已由框选接管输出范围")
        else:
            crop_text = "；".join(dict.fromkeys(w for w in crop_msgs if w))
            self.crop_warn.setText(crop_text)
        self.crop_warn.setVisible(bool(self.crop_warn.text()))

    # ================= 页面/控件同步 =================
    def _on_pages_reset(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for i, entry in enumerate(self.session.entries):
            item = QListWidgetItem(self._item_text(i, entry))
            item.setToolTip(str(entry.path))
            icon = self._thumbnails.get(str(entry.path))
            if icon:
                item.setIcon(icon)
            item.setSizeHint(QSize(220, 96))
            self.list.addItem(item)
            self._decorate_item(i, entry)
        self.list.blockSignals(False)
        if self.session.entries:
            row = max(0, self.session.current)
            self.list.setCurrentRow(row)
            if self.session.current < 0:
                self.session.set_current(row)
        else:
            self.file_label.setText("未选择页面")
            self.view.clear()
        self._update_counts()
        self._on_undo_state()
        if self.session.entries:
            self._session_save_timer.start()

    def _item_text(self, index: int, entry: PageEntry) -> str:
        conf = entry.confidence
        angle = entry.plan.total_angle_deg
        symbol = STATUS_SYMBOL.get(entry.status, "○")
        return (f"{index + 1:03d}  {entry.path.name}\n"
                f"{angle:+.2f}°   {symbol} {conf:.2f}")

    def _decorate_item(self, index: int, entry: PageEntry) -> None:
        item = self.list.item(index)
        if item is None:
            return
        item.setText(self._item_text(index, entry))
        color = QColor(STATUS_COLOR.get(entry.status, "#333333"))
        item.setForeground(color)
        icon = self._thumbnails.get(str(entry.path))
        if icon:
            item.setIcon(icon)
        tip = [str(entry.path), f"状态：{entry.status}"]
        if entry.error:
            tip.append(entry.error)
        item.setToolTip("\n".join(tip))

    def _update_item(self, index: int) -> None:
        entry = self.session.entry(index)
        if entry is not None:
            self._decorate_item(index, entry)

    def _on_page_changed(self, index: int) -> None:
        self._update_item(index)
        self._update_counts()
        if index == self.session.current:
            self._sync_controls()
        self._on_undo_state()
        self._session_save_timer.start()

    def _on_current_changed(self, index: int) -> None:
        if index < 0:
            self.view.clear()
            self.file_label.setText("未选择页面")
            return
        if self.list.currentRow() != index:
            self.list.blockSignals(True)
            self.list.setCurrentRow(index)
            self.list.blockSignals(False)
        entry = self.session.entry(index)
        if entry:
            size = entry.probe.width if entry.probe else 0
            height = entry.probe.height if entry.probe else 0
            self.file_label.setText(f"{entry.path.name}   {size}×{height}")
        self._sync_controls()
        self.view.set_selection(entry.plan.selection if entry else None)
        self.frame_hint.setVisible(False)
        self._schedule_preview(reset_view=True)
        if entry is not None and entry.analysis is None and str(entry.path) not in self._analyzing:
            if (self.settings.get("estimate", "auto_analyze", True)
                    and not entry.exported_path):
                self._start_analysis([index])

    def _on_row_changed(self, row: int) -> None:
        if not self._syncing and row >= 0:
            self.session.set_current(row)

    def _sync_controls(self) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        self._syncing = True
        try:
            plan = entry.plan
            est = entry.estimate
            if est:
                if est.method == "blank":
                    self.auto_label.setText("自动角  --（未检测到文字）")
                else:
                    suffix = "" if est.applied else "（未自动应用）"
                    if est.needs_review or est.layout != "single":
                        suffix = "（待复核）" if est.applied else "（待复核，未自动应用）"
                    self.auto_label.setText(
                        f"自动角  {est.angle_deg:+.2f}°   置信度 {est.confidence:.2f}{suffix}")
            else:
                self.auto_label.setText("自动角  --")
            self.manual_spin.setValue(plan.manual_angle_deg)
            self.manual_slider.setValue(int(round(plan.manual_angle_deg * 100)))
            self.final_label.setText(f"最终  {plan.total_angle_deg:+.2f}°")

            margins = plan.crop_margins or CropMargins()
            linked = margins.left
            self.crop_slider.setValue(int(round(linked)))
            self.crop_value.setText(f"{int(round(linked))} px")
            for key in ("top", "right", "bottom", "left"):
                self.edge_spins[key].blockSignals(True)
                self.edge_spins[key].setValue(int(round(getattr(margins, key))))
                self.edge_spins[key].blockSignals(False)
            has_selection = plan.selection is not None
            self.crop_slider.setEnabled(not has_selection)
            for spin in self.edge_spins.values():
                spin.setEnabled(not has_selection)
            self.crop_warn.setText("已由框选接管输出范围" if has_selection else "")

            self.view.set_selection(plan.selection)

            self.rec_check.setChecked(plan.reconstruction)
            self.rec_angle.setEnabled(plan.reconstruction)
            self.rec_angle.setValue(plan.reconstruct_angle_deg)
            self.rec_margin.setEnabled(plan.reconstruction)
            self.fill_combo.setEnabled(plan.reconstruction)
            self.rec_margin.setValue(plan.reconstruct_margin * 100.0)
            idx = self.fill_combo.findData(plan.fill)
            self.fill_combo.setCurrentIndex(max(0, idx))
            source_map = {"outline": "纸边轮廓", "contentBox": "内容外接框",
                          "manual": "手动", "none": "未识别"}
            self.rec_source.setText(
                f"基准：{source_map.get(plan.reconstruct_source, '未识别')}"
                + (f"（{plan.reconstruct_angle_deg:+.2f}°）" if plan.reconstruction else ""))

            frame = entry.page_frame
            if est and frame and frame.source != "none":
                diff = abs(frame.skew_deg - est.skew_deg)
            else:
                diff = 0.0
            if diff >= 1.5 and not plan.reconstruction:
                self.rec_banner.setText(
                    f"检测到纸框倾斜 {frame.skew_deg:+.2f}°，文字倾斜 {est.skew_deg:+.2f}°"
                    f"（差 {diff:.2f}°）。若希望页边摆正，可切换『画面重构』；文字会随之倾斜，"
                    "请对照双预览确认。")
                self.rec_banner.setVisible(True)
                self.rec_switch.setVisible(True)
            else:
                self.rec_banner.setVisible(False)
                self.rec_switch.setVisible(False)
        finally:
            self._syncing = False

    def _update_counts(self) -> None:
        entries = self.session.entries
        total = len(entries)
        low = sum(1 for e in entries
                  if e.status in ("low_confidence", "review")
                  or (e.confidence and e.confidence < 0.5))
        exported = sum(1 for e in entries if e.exported_path)
        self.batch_sub.setText(f"{total} 张 · {low} 待复核 · {exported} 已导出")
        self.count_label.setText(f"批次 {total} 张 · 待复核 {low} · 已导出 {exported}")
        self._update_actions_state()

    def _on_undo_state(self) -> None:
        self.acts["undo"].setEnabled(self.session.can_undo())
        self.acts["redo"].setEnabled(self.session.can_redo())

    def _update_actions_state(self) -> None:
        has = bool(self.session.entries)
        for name in ("export_batch", "estimate_all", "estimate_current"):
            self.acts[name].setEnabled(has)

    # ================= 计划编辑 =================
    def _apply_plan(self, plan: DeskewPlan, record_undo: bool = False) -> None:
        index = self.session.current
        entry = self.session.entry(index)
        if entry is None:
            return
        if entry.plan.selection is not None and abs(plan.total_angle_deg
                                                    - entry.plan.total_angle_deg) > 1e-9:
            new_sel = map_selection(entry.plan, plan, entry.analysis,
                                    entry.probe.width if entry.probe else 0,
                                    entry.probe.height if entry.probe else 0,
                                    entry.plan.selection)
            if new_sel is None:
                plan = replace(plan, selection=None)
                self.status_label.setText("角度变化较大，框选已清除，请重新框选。")
            else:
                old_area = entry.plan.selection.area
                if old_area > 0 and abs(new_sel.area - old_area) / old_area > 0.2:
                    self.status_label.setText("角度已变更，框选已按比例跟随，请复核。")
                plan = replace(plan, selection=new_sel)
        self.session.set_plan(index, plan, record_undo=record_undo)
        self.final_label.setText(f"最终  {plan.total_angle_deg:+.2f}°")
        self._schedule_preview()

    def _begin_live_edit(self, action: str = "改角") -> None:
        index = self.session.current
        if index < 0:
            return
        if self._live_edit_index != index:
            self.session.begin_edit(index)
            self._live_edit_index = index
        self._live_edit_action = action

    def _commit_live_edit(self) -> None:
        index = self.session.current
        if index < 0 or self._live_edit_index != index:
            return
        self.session.commit_edit(index)
        self._live_edit_index = -1
        entry = self.session.entry(index)
        if entry is None:
            return
        if self._live_edit_action == "裁切":
            margins = entry.plan.crop_margins
            self.log.log("裁切", file=entry.path.name, path=str(entry.path),
                         crop=f"{margins.left:.0f},{margins.top:.0f},"
                              f"{margins.right:.0f},{margins.bottom:.0f}"
                              if margins else "0")
        elif self._live_edit_action == "重构":
            self.log.log("画面重构", file=entry.path.name, path=str(entry.path),
                         reconstruct=True, reconstruct_angle=entry.plan.reconstruct_angle_deg,
                         reconstruct_source=entry.plan.reconstruct_source,
                         final_angle=entry.plan.total_angle_deg)
        elif self._live_edit_action == "框选":
            sel = entry.plan.selection
            self.log.log("框选", file=entry.path.name, path=str(entry.path),
                         selection=f"{sel.x:.0f},{sel.y:.0f},{sel.w:.0f},{sel.h:.0f}"
                         if sel else "清除")
        else:
            self.log.log("改角", file=entry.path.name, path=str(entry.path),
                         auto_angle=entry.plan.auto_angle_deg,
                         manual_angle=entry.plan.manual_angle_deg,
                         final_angle=entry.plan.total_angle_deg,
                         confidence=entry.confidence)

    def _manual_value(self) -> float:
        entry = self.session.entry()
        return entry.plan.manual_angle_deg if entry else 0.0

    def _on_manual_spin(self, value: float) -> None:
        if self._syncing:
            return
        normalized, wrapped, clamped = normalize_manual_angle(value)
        if wrapped:
            # 归一化后回写控件，让界面显示等效角（360 → 0）
            self.manual_spin.blockSignals(True)
            self.manual_spin.setValue(normalized)
            self.manual_spin.blockSignals(False)
            self.manual_slider.blockSignals(True)
            self.manual_slider.setValue(int(round(normalized * 100)))
            self.manual_slider.blockSignals(False)
            text = f"手动角 {value:+.2f}° 已归一为 {normalized:+.2f}°"
            if clamped:
                text += "（等效角超出 ±45°，已按边界处理）"
                self.log.log("改角", level="WARN", file=self.session.entry().path.name,
                             result=text)
            self.status_label.setText(text)
        self._begin_live_edit("改角")
        self._apply_plan(replace(self.session.entry().plan,
                                 manual_angle_deg=round(normalized, 2)))
        self._commit_timer.start()

    def _on_manual_slider(self, value: int) -> None:
        if self._syncing:
            return
        if self._live_edit_index != self.session.current:
            self._begin_live_edit("改角")
        self.manual_spin.blockSignals(True)
        self.manual_spin.setValue(value / 100.0)
        self.manual_spin.blockSignals(False)
        self._apply_plan(replace(self.session.entry().plan,
                                 manual_angle_deg=round(value / 100.0, 2)))

    def _nudge(self, delta: float, absolute: bool = False) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        index = self.session.current
        self.session.begin_edit(index)
        base = 0.0 if absolute else entry.plan.manual_angle_deg
        value = round(max(-45.0, min(45.0, base + delta)), 2)
        self._apply_plan(replace(entry.plan, manual_angle_deg=value))
        self.session.commit_edit(index)
        self.log.log("改角", file=entry.path.name, path=str(entry.path),
                     auto_angle=entry.plan.auto_angle_deg, manual_angle=value,
                     final_angle=entry.plan.total_angle_deg, confidence=entry.confidence)

    def _focus_crop(self) -> None:
        self.crop_slider.setFocus()

    def _on_crop_slider(self, value: int) -> None:
        if self._syncing:
            return
        if self._live_edit_index != self.session.current:
            self._begin_live_edit("裁切")
        entry = self.session.entry()
        if entry is None:
            return
        margins = CropMargins(float(value), float(value), float(value), float(value))
        self._apply_plan(replace(entry.plan, crop_margins=margins))
        self.crop_value.setText(f"{value} px")
        for key in ("top", "right", "bottom", "left"):
            self.edge_spins[key].blockSignals(True)
            self.edge_spins[key].setValue(value)
            self.edge_spins[key].blockSignals(False)
        self._commit_timer.start()

    def _on_edge_spin(self, _value: int) -> None:
        if self._syncing:
            return
        if self._live_edit_index != self.session.current:
            self._begin_live_edit("裁切")
        entry = self.session.entry()
        if entry is None:
            return
        margins = CropMargins(
            left=float(self.edge_spins["left"].value()),
            top=float(self.edge_spins["top"].value()),
            right=float(self.edge_spins["right"].value()),
            bottom=float(self.edge_spins["bottom"].value()),
        )
        self._apply_plan(replace(entry.plan, crop_margins=margins))
        self._commit_timer.start()

    def _on_crop_single_toggled(self, checked: bool) -> None:
        self.crop_edges.setVisible(checked)

    def _reset_crop(self) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        self._apply_plan(replace(entry.plan, crop_margins=None), record_undo=True)
        self._sync_controls()
        self.log.log("裁切", file=entry.path.name, path=str(entry.path), crop="0")

    # ================= 框选 =================
    def _on_selection_tool(self, checked: bool) -> None:
        self.view.set_tool_active(checked)
        if checked:
            self.status_label.setText("框选：在画布上拖拽；按住 Ctrl 锁定正方形。")

    def _on_selection_committed(self, rect: Rect) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        index = self.session.current
        self.session.begin_edit(index)
        self._apply_plan(replace(entry.plan, selection=rect))
        self.session.commit_edit(index)
        self.view.set_selection(rect)
        self.log.log("框选", file=entry.path.name, path=str(entry.path),
                     selection=f"{rect.x:.0f},{rect.y:.0f},{rect.w:.0f},{rect.h:.0f}")
        self._sync_controls()

    def _clear_selection(self) -> None:
        entry = self.session.entry()
        if entry is None or entry.plan.selection is None:
            return
        self._apply_plan(replace(entry.plan, selection=None), record_undo=True)
        self.view.set_selection(None)
        self.frame_hint.setVisible(False)
        self._sync_controls()
        self.log.log("框选", file=entry.path.name, path=str(entry.path), selection="清除")

    def _auto_frame(self) -> None:
        """自动框选「整张纸页」：只改变裁切/输出范围，不改动图像内容。"""
        entry = self.session.entry()
        if entry is None:
            self.status_label.setText("请先导入并选择一页，再使用自动框选。")
            return
        if entry.analysis is None:
            text = "自动框选需要先完成测角，请稍候或按 A 重测本页。"
            self.frame_hint.setText(text)
            self.frame_hint.setVisible(True)
            self.status_label.setText(text)
            return
        width = entry.probe.width if entry.probe else 0
        height = entry.probe.height if entry.probe else 0
        result = auto_frame(entry.analysis, entry.plan, width, height)
        if result.rect is None:
            text = result.warnings[0] if result.warnings else "未能识别纸面边界。"
            self.frame_hint.setText(f"⚠ {text}")
            self.frame_hint.setVisible(True)
            self.status_label.setText(text)
            self.log.log("自动框选", level="WARN", file=entry.path.name,
                         path=str(entry.path), result=text)
            return
        rect = result.rect
        self.sel_button.setChecked(True)      # 打开控制点，便于立即微调四角
        self._apply_plan(replace(entry.plan, selection=rect), record_undo=True)
        self.view.set_selection(rect)
        text = f"自动框选：{result.label}  {rect.w:.0f}×{rect.h:.0f} px"
        warn = "；".join(result.warnings)
        self.frame_hint.setText(f"⚠ {warn}" if warn else text)
        self.frame_hint.setVisible(True)
        self.status_label.setText(f"{text}（{warn}）" if warn else text)
        self.log.log("自动框选", file=entry.path.name, path=str(entry.path),
                     selection=f"{rect.x:.0f},{rect.y:.0f},{rect.w:.0f},{rect.h:.0f}",
                     result=f"{result.source}: {warn or 'ok'}")

    # ================= 画面重构 =================
    def _toggle_reconstruct(self) -> None:
        self.rec_check.toggle()

    def _prompt_reconstruct_switch(self) -> None:
        self.rec_check.setChecked(True)

    def _on_reconstruct_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        entry = self.session.entry()
        if entry is None:
            return
        if not checked:
            self._apply_plan(replace(entry.plan, reconstruction=False, reference="text"),
                             record_undo=True)
            self.rec_angle.setEnabled(False)
            self.log.log("画面重构", file=entry.path.name, path=str(entry.path),
                         reconstruct=False)
            return
        analysis = entry.analysis
        if analysis is None:
            QMessageBox.information(self, "尚未测角", "请先完成本页测角，再开启画面重构。")
            self._set_rec_check_silently(False)
            return
        frame = analysis.page_frame
        if not frame.valid:
            QMessageBox.information(
                self, "未能识别纸张边界",
                "未能可靠识别纸边或内容框，已切换为手动重构：只摆正 + 外扩画布，不执行紧贴，"
                "避免误裁。你可以在右侧输入重构角。")
            plan = replace(entry.plan, reconstruction=True, reference="page",
                           reconstruct_manual=True, reconstruct_source="manual",
                           reconstruct_angle_deg=entry.plan.reconstruct_angle_deg,
                           reconstruct_margin=float(self.settings.get("correct", "reconstruct_margin", 0.0)),
                           fill=self.fill_combo.currentData())
            self._apply_plan(plan, record_undo=True)
            self._sync_controls()
            return
        diff = abs(frame.skew_deg - analysis.estimate.skew_deg)
        if diff >= 1.5:
            plan_text = replace(entry.plan, reconstruction=False, reference="text")
            plan_page = replace(
                plan_text, reconstruction=True, reference="page",
                reconstruct_angle_deg=frame.angle_deg,
                reconstruct_source=frame.source,
                reconstruct_margin=float(self.settings.get("correct", "reconstruct_margin", 0.0)),
                fill=self.fill_combo.currentData(),
            )
            dlg = ReconstructPromptDialog(analysis.estimate.skew_deg,
                                          frame.skew_deg, self)
            handler = lambda p: dlg.set_images(p["text_image"], p["page_image"])
            self.preview.pairReady.connect(handler)
            self.preview.request_pair(entry, plan_text, plan_page, analysis)
            accepted = dlg.exec() == ReconstructPromptDialog.Accepted
            try:
                self.preview.pairReady.disconnect(handler)
            except (RuntimeError, TypeError):
                pass
            if not accepted:
                self._set_rec_check_silently(False)
                return
        plan = replace(
            entry.plan, reconstruction=True, reference="page",
            reconstruct_angle_deg=frame.angle_deg,
            reconstruct_source=frame.source,
            reconstruct_manual=False,
            reconstruct_margin=float(self.settings.get("correct", "reconstruct_margin", 0.0)),
            fill=self.fill_combo.currentData(),
        )
        self._apply_plan(plan, record_undo=True)
        self._sync_controls()
        self.log.log("画面重构", file=entry.path.name, path=str(entry.path),
                     reconstruct=True, reconstruct_angle=frame.angle_deg,
                     reconstruct_source=frame.source,
                     final_angle=plan.total_angle_deg)

    def _set_rec_check_silently(self, checked: bool) -> None:
        self._syncing = True
        self.rec_check.setChecked(checked)
        self._syncing = False

    def _on_rec_angle(self, value: float) -> None:
        if self._syncing:
            return
        entry = self.session.entry()
        if entry is None:
            return
        self._begin_live_edit("重构")
        self._apply_plan(replace(entry.plan, reconstruct_angle_deg=round(value, 2),
                                 reconstruct_manual=True, reconstruct_source="manual"))
        self._commit_timer.start()

    def _on_rec_margin(self, value: float) -> None:
        if self._syncing:
            return
        entry = self.session.entry()
        if entry is None:
            return
        self._begin_live_edit("重构")
        self._apply_plan(replace(entry.plan, reconstruct_margin=value / 100.0))
        self._commit_timer.start()

    def _on_fill_changed(self, _index: int) -> None:
        if self._syncing:
            return
        entry = self.session.entry()
        if entry is None:
            return
        self._apply_plan(replace(entry.plan, fill=self.fill_combo.currentData()),
                         record_undo=True)

    # ================= 输出/批量 =================
    def _sync_output_controls(self) -> None:
        self._syncing = True
        try:
            self.format_combo.setCurrentIndex(
                max(0, self.format_combo.findData(self.settings.get("export", "format", "keep"))))
            self.quality_spin.setValue(int(self.settings.get("export", "jpeg_quality", 95)))
        finally:
            self._syncing = False

    def _on_output_changed(self) -> None:
        if self._syncing:
            return
        self.settings.set("export", "format", self.format_combo.currentData())
        self.settings.set("export", "jpeg_quality", self.quality_spin.value())
        self.settings.save()

    def open_batch_export(self) -> None:
        if not self.session.entries:
            QMessageBox.information(self, "没有可导出的页", "请先导入扫描页。")
            return
        if self.batch.running:
            QMessageBox.information(self, "导出进行中", "当前批次尚未完成，请等待或取消。")
            return
        selected_rows = sorted({self.list.row(i) for i in self.list.selectedItems()})
        dlg = BatchExportDialog(self.settings, len(self.session.entries),
                                len(selected_rows), self)
        if dlg.exec() != BatchExportDialog.Accepted:
            return
        options = dlg.options()
        self.settings.set("export", "output_dir", options.output_dir)
        self.settings.set("export", "format", options.format)
        self.settings.set("export", "suffix", options.suffix)
        self.settings.set("export", "on_exists", options.on_exists)
        self.settings.save()
        indices = selected_rows if dlg.scope() == "selected" else list(range(len(self.session.entries)))
        if not indices:
            return
        tasks = [(i, self.session.entries[i]) for i in indices]
        self._batch_failures = []
        self._batch_progress = QProgressDialog("正在导出…", "取消", 0, len(tasks), self)
        self._batch_progress.setWindowTitle("批量导出")
        self._batch_progress.setWindowModality(Qt.WindowModal)
        self._batch_progress.setMinimumDuration(0)
        self._batch_progress.canceled.connect(self.batch.cancel)
        self.batch.start(tasks, options,
                         workers=int(self.settings.get("batch", "workers", 2)))
        self.log.log("批量导出开始", result=f"{len(tasks)} 张")

    def _on_batch_started(self, total: int) -> None:
        self.batch_bar.setVisible(True)
        self.batch_bar.setRange(0, total)
        self.batch_bar.setValue(0)
        if self._batch_progress:
            self._batch_progress.setMaximum(total)
            self._batch_progress.show()

    def _on_batch_progress(self, done: int, total: int, path: str) -> None:
        self.batch_bar.setMaximum(total)
        self.batch_bar.setValue(done)
        if self._batch_progress:
            self._batch_progress.setValue(done)
            self._batch_progress.setLabelText(f"正在导出… {done}/{total}")

    def _on_batch_item(self, payload: dict) -> None:
        index = self.session.index_of(Path(payload.get("path", "")))
        if index < 0:
            index = int(payload.get("index", -1))
        if index < 0:
            return
        if payload.get("analysis") is not None:
            self.session.apply_analysis(index, payload["analysis"])
        if payload.get("plan") is not None:
            self.session.set_plan(index, payload["plan"], record_undo=False)
        self.session.mark_exported(index, payload.get("output", ""))
        entry = self.session.entry(index)
        if entry:
            self.log.log("导出", file=entry.path.name, path=str(entry.path),
                         auto_angle=entry.plan.auto_angle_deg,
                         manual_angle=entry.plan.manual_angle_deg,
                         final_angle=entry.plan.total_angle_deg,
                         confidence=entry.confidence,
                         reconstruct=entry.plan.reconstruction,
                         reconstruct_angle=entry.plan.reconstruct_angle_deg,
                         reconstruct_source=entry.plan.reconstruct_source,
                         elapsed_ms=payload.get("elapsed_ms"),
                         result=payload.get("output", ""))
        self._update_item(index)

    def _on_batch_failed(self, payload: dict) -> None:
        index = self.session.index_of(Path(payload.get("path", "")))
        if index < 0:
            index = int(payload.get("index", -1))
        code = payload.get("code", "E_IO")
        message = payload.get("message", "")
        if index >= 0:
            self.session.set_error(index, code, message)
        self._batch_failures.append(payload)
        self.log.log("导出失败", level="ERROR", file=Path(payload.get("path", "")).name,
                     path=payload.get("path"), error=f"{code}: {message}")
        if index >= 0:
            self._update_item(index)

    def _on_batch_finished(self, summary: dict) -> None:
        self.batch_bar.setVisible(False)
        if self._batch_progress:
            self._batch_progress.close()
            self._batch_progress = None
        self.log.log("批量导出完成", result=(
            f"成功 {summary['ok']}，失败 {summary['failed']}，跳过 {summary['skipped']}，"
            f"取消 {summary['canceled']}，耗时 {summary['elapsed_s']}s"))
        self._update_counts()
        lines = [f"成功 {summary['ok']} 张", f"失败 {summary['failed']} 张",
                 f"跳过 {summary['skipped']} 张", f"耗时 {summary['elapsed_s']} 秒"]
        if self._batch_failures:
            lines.append("")
            lines.append("失败清单：")
            for item in self._batch_failures[:8]:
                lines.append(f"{Path(item['path']).name}: {item['code']} {item['message']}")
        QMessageBox.information(self, "导出完成", "\n".join(lines))

    # ================= 设置/日志/帮助 =================
    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() == SettingsDialog.Accepted:
            self._apply_shortcuts()
            self._sync_output_controls()
            self.log.log("设置")
            self._schedule_preview()

    def open_shortcuts(self) -> None:
        dlg = ShortcutDialog(self.settings, self)
        if dlg.exec() == ShortcutDialog.Accepted:
            self._apply_shortcuts()
            self.log.log("快捷键设置")
            self.status_label.setText("快捷键已更新并保存")

    def open_help(self) -> None:
        HelpDialog(self.settings, self).exec()

    def _about(self) -> None:
        QMessageBox.about(
            self, "关于",
            "丹梁 · 古籍纠偏 MVP\n"
            "离线运行，不发起任何网络请求。\n"
            "原图只读；默认不裁切、不改背景，仅做一次几何重采样。")

    def _toggle_logs(self) -> None:
        if self._log_panel is None:
            self._log_panel = LogPanel(self.log, self)
            self.addDockWidget(Qt.BottomDockWidgetArea, self._log_panel)
        self._log_panel.setVisible(not self._log_panel.isVisible())

    # ================= 撤销/导航 =================
    def _undo(self) -> None:
        index = self.session.undo()
        if index >= 0:
            self._schedule_preview()
            self._sync_controls()
            self.log.log("撤销", file=self.session.entry(index).path.name
                         if self.session.entry(index) else None)

    def _redo(self) -> None:
        index = self.session.redo()
        if index >= 0:
            self._schedule_preview()
            self._sync_controls()
            self.log.log("重做", file=self.session.entry(index).path.name
                         if self.session.entry(index) else None)

    def _step_page(self, delta: int) -> None:
        if not self.session.entries:
            return
        index = max(0, min(len(self.session.entries) - 1, self.session.current + delta))
        self.session.set_current(index)

    def _apply_and_next(self) -> None:
        entry = self.session.entry()
        if entry is None:
            return
        self.log.log("确认本页", file=entry.path.name, path=str(entry.path),
                     auto_angle=entry.plan.auto_angle_deg,
                     manual_angle=entry.plan.manual_angle_deg,
                     final_angle=entry.plan.total_angle_deg,
                     confidence=entry.confidence)
        self._step_page(1)

    def _reset_all(self) -> None:
        if not self.session.entries:
            return
        answer = QMessageBox.question(
            self, "重置全部页参数",
            "将清空全部页的微调角、裁切、框选与画面重构状态，回到自动角。\n"
            "该操作可用 Ctrl+Z 逐页撤销。是否继续？")
        if answer != QMessageBox.Yes:
            return
        self.session.reset_all()
        for i in range(len(self.session.entries)):
            self._update_item(i)
        self._sync_controls()
        self._schedule_preview()
        self.log.log("重置全部参数", result=f"{len(self.session.entries)} 张")

    def _toggle_split(self) -> None:
        idx = 1 if self.compare_combo.currentData() == "single" else 0
        self.compare_combo.setCurrentIndex(idx)

    def _toggle_left(self) -> None:
        self.left_panel.setVisible(not self.left_panel.isVisible())

    def _toggle_right(self) -> None:
        self.right_panel.setVisible(not self.right_panel.isVisible())

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        QTimer.singleShot(0, self.view.fit_view)

    # ================= 恢复会话 =================
    def maybe_restore_session(self) -> None:
        import os
        if os.environ.get("DESKEW_NO_RESUME"):
            return
        if self.session.entries or not self.session.has_saved_session():
            return
        if not self.settings.get("general", "restore_last_batch", True):
            return
        try:
            data = json.loads(self.settings.session_path().read_text(encoding="utf-8"))
            count = len(data.get("pages", []))
        except (OSError, ValueError):
            return
        if count <= 0:
            return
        answer = QMessageBox.question(
            self, "恢复上次批次",
            f"检测到上次未完成的批次（{count} 页）。是否继续？\n"
            "已导出的页不会重复处理。")
        if answer != QMessageBox.Yes:
            return
        loaded = self.session.load_session()
        if loaded:
            self.log.log("恢复批次", result=f"{loaded} 页")
            indices = [i for i, e in enumerate(self.session.entries)
                       if not e.exported_path]
            self._start_analysis(indices)
