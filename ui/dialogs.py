"""对话框：快捷键、设置、批量导出、画面重构双预览、日志面板、帮助。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDockWidget, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QRadioButton,
                               QSpinBox, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget, QKeySequenceEdit)

from app.logging_setup import LogService
from app.settings import SHORTCUT_DEFAULTS, Settings
from core.models import ExportOptions
from ui.actions import ACTIONS, LABELS


def _pixmap(image: QImage, max_w: int = 360, max_h: int = 520) -> QPixmap:
    pix = QPixmap.fromImage(image)
    if pix.isNull():
        return pix
    return pix.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class ShortcutDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("快捷键设置")
        self.resize(560, 680)
        self._editors: dict[str, QKeySequenceEdit] = {}
        self._conflict_label = QLabel("")
        self._conflict_label.setStyleSheet("color:#c62828;")

        root = QVBoxLayout(self)
        tip = QLabel("点击右侧输入框后按下新组合键。全部动作可改，冲突会即时提示。")
        tip.setWordWrap(True)
        root.addWidget(tip)
        table = QTableWidget(len(ACTIONS), 3)
        table.setHorizontalHeaderLabels(["功能", "分类", "快捷键"])
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, (key, label, category) in enumerate(ACTIONS):
            table.setItem(row, 0, QTableWidgetItem(label))
            table.setItem(row, 1, QTableWidgetItem(category))
            editor = QKeySequenceEdit(QKeySequence(settings.shortcut(key)))
            editor.setMaximumSequenceLength(1)
            editor.editingFinished.connect(self._check_conflicts)
            self._editors[key] = editor
            table.setCellWidget(row, 2, editor)
        root.addWidget(table, 1)
        root.addWidget(self._conflict_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        reset = QPushButton("恢复默认")
        reset.clicked.connect(self._reset)
        buttons.addButton(reset, QDialogButtonBox.ResetRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._check_conflicts()

    def _sequences(self) -> dict[str, str]:
        result = {}
        for key, editor in self._editors.items():
            result[key] = editor.keySequence().toString()
        return result

    def _check_conflicts(self) -> None:
        seen: dict[str, str] = {}
        conflicts = []
        for key, editor in self._editors.items():
            seq = editor.keySequence().toString()
            if not seq:
                continue
            if seq in seen:
                conflicts.append(f"{LABELS[key]} 与 {LABELS[seen[seq]]} 冲突（{seq}）")
            else:
                seen[seq] = key
        if conflicts:
            self._conflict_label.setText("；".join(conflicts[:3]))
            self._conflict_label.setStyleSheet("color:#c62828;")
        else:
            self._conflict_label.setText("无冲突")
            self._conflict_label.setStyleSheet("color:#2e7d32;")

    def _reset(self) -> None:
        for key, editor in self._editors.items():
            editor.setKeySequence(QKeySequence(SHORTCUT_DEFAULTS.get(key, "")))
        self._check_conflicts()

    def _accept(self) -> None:
        seqs = self._sequences()
        values = [s for s in seqs.values() if s]
        if len(values) != len(set(values)):
            QMessageBox.warning(self, "快捷键冲突", "存在重复快捷键，请先修正。")
            return
        for key in ("hold_original", "compare_split"):
            if seqs[key] != SHORTCUT_DEFAULTS[key]:
                answer = QMessageBox.question(
                    self, "确认修改系统键",
                    f"即将把「{LABELS[key]}」改为 {seqs[key] or '空'}。\n"
                    "该键可能与输入或焦点切换冲突，确定继续？",
                )
                if answer != QMessageBox.Yes:
                    return
        for key, seq in seqs.items():
            self.settings.set_shortcut(key, seq)
        self.settings.save()
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("设置")
        self.resize(620, 520)
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs, 1)

        # 通用
        general = QWidget()
        gf = QFormLayout(general)
        self.recursive = QCheckBox("导入文件夹时递归包含子目录")
        self.recursive.setChecked(bool(settings.get("general", "recursive_import", False)))
        gf.addRow(self.recursive)
        self.auto_analyze = QCheckBox("导入后自动测角")
        self.auto_analyze.setChecked(bool(settings.get("estimate", "auto_analyze", True)))
        gf.addRow(self.auto_analyze)
        self.restore = QCheckBox("启动时恢复上次批次")
        self.restore.setChecked(bool(settings.get("general", "restore_last_batch", True)))
        gf.addRow(self.restore)
        tabs.addTab(general, "通用")

        # 测角与重构
        correct = QWidget()
        cf = QFormLayout(correct)
        self.conf_auto = QSpinBox()
        self.conf_auto.setRange(40, 95)
        self.conf_auto.setValue(int(float(settings.get("estimate", "confidence_auto", 0.7)) * 100))
        self.conf_auto.setSuffix(" %")
        cf.addRow("高置信阈值（批量自动应用）", self.conf_auto)
        self.default_reconstruct = QCheckBox("默认开启画面重构")
        self.default_reconstruct.setChecked(bool(settings.get("correct", "default_reconstruction", False)))
        cf.addRow(self.default_reconstruct)
        self.margin_default = QSpinBox()
        self.margin_default.setRange(0, 5)
        self.margin_default.setValue(int(float(settings.get("correct", "reconstruct_margin", 0.0)) * 100))
        self.margin_default.setSuffix(" %")
        cf.addRow("重构留白默认值", self.margin_default)
        self.fill_default = QComboBox()
        self.fill_default.addItem("纸张底色（中位色）", "paper")
        self.fill_default.addItem("白", "white")
        idx = self.fill_default.findData(settings.get("correct", "fill", "paper"))
        self.fill_default.setCurrentIndex(max(0, idx))
        cf.addRow("四角填充", self.fill_default)
        tabs.addTab(correct, "测角与重构")

        # 导出
        export = QWidget()
        ef = QFormLayout(export)
        dir_row = QHBoxLayout()
        self.export_dir = QLineEdit(str(settings.get("export", "output_dir", "")))
        self.export_dir.setPlaceholderText("留空则输出到源文件目录 / deskew_out")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._choose_dir)
        dir_row.addWidget(self.export_dir, 1)
        dir_row.addWidget(browse)
        wrap = QWidget()
        wrap.setLayout(dir_row)
        ef.addRow("默认输出目录", wrap)
        self.format = QComboBox()
        for label, value in (("保持原格式", "keep"), ("TIFF（LZW 无损）", "tiff"),
                             ("JPEG", "jpeg"), ("PNG", "png")):
            self.format.addItem(label, value)
        self.format.setCurrentIndex(max(0, self.format.findData(settings.get("export", "format", "keep"))))
        ef.addRow("默认导出格式", self.format)
        self.quality = QSpinBox()
        self.quality.setRange(60, 100)
        self.quality.setValue(int(settings.get("export", "jpeg_quality", 95)))
        ef.addRow("JPEG 质量", self.quality)
        self.suffix = QLineEdit(str(settings.get("export", "suffix", "_deskew")))
        ef.addRow("文件名后缀", self.suffix)
        self.on_exists = QComboBox()
        for label, value in (("自动加序号", "rename"), ("跳过", "skip"), ("覆盖同名输出（不覆盖源文件）", "overwrite")):
            self.on_exists.addItem(label, value)
        self.on_exists.setCurrentIndex(max(0, self.on_exists.findData(settings.get("export", "on_exists", "rename"))))
        ef.addRow("同名文件", self.on_exists)
        self.sidecar = QCheckBox("写出 .deskew.json 参数记录")
        self.sidecar.setChecked(bool(settings.get("export", "write_sidecar", True)))
        ef.addRow(self.sidecar)
        self.keep_dpi = QCheckBox("保留源 DPI（缺失时按 300）")
        self.keep_dpi.setChecked(bool(settings.get("export", "keep_dpi", True)))
        ef.addRow(self.keep_dpi)
        tabs.addTab(export, "导出")

        # 日志
        logs = QWidget()
        lf = QFormLayout(logs)
        self.retention = QSpinBox()
        self.retention.setRange(1, 3650)
        self.retention.setValue(int(settings.get("log", "retention_days", 30)))
        self.retention.setSuffix(" 天")
        lf.addRow("日志保留", self.retention)
        self.workers = QSpinBox()
        self.workers.setRange(1, 4)
        self.workers.setValue(int(settings.get("batch", "workers", 2)))
        lf.addRow("批量并发数", self.workers)
        open_log = QPushButton("打开日志目录")
        open_log.clicked.connect(self._open_logs)
        lf.addRow(open_log)
        tabs.addTab(logs, "日志与性能")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _choose_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择默认输出目录", self.export_dir.text())
        if path:
            self.export_dir.setText(path)

    def _open_logs(self) -> None:
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.settings.log_dir())))

    def _accept(self) -> None:
        s = self.settings
        s.set("general", "recursive_import", self.recursive.isChecked())
        s.set("general", "restore_last_batch", self.restore.isChecked())
        s.set("estimate", "auto_analyze", self.auto_analyze.isChecked())
        s.set("estimate", "confidence_auto", self.conf_auto.value() / 100.0)
        s.set("correct", "default_reconstruction", self.default_reconstruct.isChecked())
        s.set("correct", "reconstruct_margin", self.margin_default.value() / 100.0)
        s.set("correct", "fill", self.fill_default.currentData())
        s.set("export", "output_dir", self.export_dir.text().strip())
        s.set("export", "format", self.format.currentData())
        s.set("export", "jpeg_quality", self.quality.value())
        s.set("export", "suffix", self.suffix.text())
        s.set("export", "on_exists", self.on_exists.currentData())
        s.set("export", "write_sidecar", self.sidecar.isChecked())
        s.set("export", "keep_dpi", self.keep_dpi.isChecked())
        s.set("log", "retention_days", self.retention.value())
        s.set("batch", "workers", self.workers.value())
        s.save()
        self.accept()


class BatchExportDialog(QDialog):
    def __init__(self, settings: Settings, total: int, selected: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("批量导出")
        self.resize(560, 480)
        root = QVBoxLayout(self)
        self.total = total
        self.selected = selected

        scope_box = QGroupBox("导出范围")
        sl = QVBoxLayout(scope_box)
        self.scope_all = QRadioButton(f"全部页（{total} 页）")
        self.scope_sel = QRadioButton(f"仅选中页（{selected} 页）")
        self.scope_all.setChecked(True)
        if selected <= 0:
            self.scope_sel.setEnabled(False)
        sl.addWidget(self.scope_all)
        sl.addWidget(self.scope_sel)
        root.addWidget(scope_box)

        form_box = QGroupBox("输出参数")
        ff = QFormLayout(form_box)
        dir_row = QHBoxLayout()
        self.output_dir = QLineEdit(str(settings.get("export", "output_dir", "")))
        self.output_dir.setPlaceholderText("留空：源目录 / deskew_out")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._choose)
        dir_row.addWidget(self.output_dir, 1)
        dir_row.addWidget(browse)
        wrap = QWidget()
        wrap.setLayout(dir_row)
        ff.addRow("输出目录", wrap)

        self.format = QComboBox()
        for label, value in (("保持原格式", "keep"), ("TIFF（LZW 无损）", "tiff"),
                             ("JPEG", "jpeg"), ("PNG", "png")):
            self.format.addItem(label, value)
        self.format.setCurrentIndex(max(0, self.format.findData(settings.get("export", "format", "keep"))))
        self.format.currentIndexChanged.connect(self._update_note)
        ff.addRow("格式", self.format)

        self.quality = QSpinBox()
        self.quality.setRange(60, 100)
        self.quality.setValue(int(settings.get("export", "jpeg_quality", 95)))
        ff.addRow("JPEG 质量", self.quality)
        self.suffix = QLineEdit(str(settings.get("export", "suffix", "_deskew")))
        ff.addRow("文件名后缀", self.suffix)
        self.on_exists = QComboBox()
        for label, value in (("自动加序号", "rename"), ("跳过", "skip"), ("覆盖同名输出", "overwrite")):
            self.on_exists.addItem(label, value)
        self.on_exists.setCurrentIndex(max(0, self.on_exists.findData(settings.get("export", "on_exists", "rename"))))
        ff.addRow("同名文件", self.on_exists)
        self.sidecar = QCheckBox("写出 .deskew.json 参数记录")
        self.sidecar.setChecked(bool(settings.get("export", "write_sidecar", True)))
        ff.addRow(self.sidecar)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#8a6d3b;")
        ff.addRow(self.note)
        root.addWidget(form_box)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("开始导出")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._update_note()

    def _choose(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择输出目录", self.output_dir.text())
        if path:
            self.output_dir.setText(path)

    def _update_note(self) -> None:
        if self.format.currentData() == "jpeg" or self.format.currentData() == "keep":
            self.note.setText("提示：JPEG 重编码会轻微损失画质；档案交付建议输出 TIFF（LZW）。")
        else:
            self.note.setText("TIFF 使用 LZW 无损压缩，保持原分辨率与 DPI。")

    def _accept(self) -> None:
        path = self.output_dir.text().strip()
        if path:
            try:
                Path(path).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, "输出目录不可用", str(exc))
                return
        self.accept()

    def scope(self) -> str:
        return "selected" if self.scope_sel.isChecked() else "all"

    def options(self) -> ExportOptions:
        return ExportOptions(
            output_dir=self.output_dir.text().strip(),
            format=self.format.currentData(),
            jpeg_quality=self.quality.value(),
            tiff_lzw=True,
            suffix=self.suffix.text(),
            on_exists=self.on_exists.currentData(),
            write_sidecar=self.sidecar.isChecked(),
            keep_dpi=True,
        )


class ReconstructPromptDialog(QDialog):
    """基准差异 >=1.5° 时的双预览确认。"""

    def __init__(self, text_skew: float, page_skew: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("画面重构 · 基准切换确认")
        self.resize(880, 640)
        root = QVBoxLayout(self)
        msg = QLabel(
            f"检测到纸框倾斜 {page_skew:+.2f}°，文字倾斜 {text_skew:+.2f}°。\n"
            "当前按文字基线矫正。若切换为纸边基准，纸边会摆正、画布紧贴内容外接框，"
            "但文字会随之倾斜，请对照下方双预览确认。"
        )
        msg.setWordWrap(True)
        root.addWidget(msg)

        images = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("<b>文字基准（当前）</b>"))
        self.text_label = QLabel("正在生成双预览…")
        self.text_label.setAlignment(Qt.AlignCenter)
        self.text_label.setMinimumSize(380, 480)
        self.text_label.setStyleSheet("background:#efe9dc;border:1px solid #cfc4ad;")
        left.addWidget(self.text_label, 1)
        images.addLayout(left)

        right = QVBoxLayout()
        right.addWidget(QLabel("<b>纸边基准（画面重构）</b>"))
        self.page_label = QLabel("正在生成双预览…")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.page_label.setMinimumSize(380, 480)
        self.page_label.setStyleSheet("background:#efe9dc;border:1px solid #cfc4ad;")
        right.addWidget(self.page_label, 1)
        images.addLayout(right)
        root.addLayout(images, 1)

        buttons = QDialogButtonBox()
        self.use_page = buttons.addButton("使用纸边基准", QDialogButtonBox.AcceptRole)
        self.keep_text = buttons.addButton("保持文字基准", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def set_images(self, text_image: QImage, page_image: QImage) -> None:
        self.text_label.setText("")
        self.text_label.setPixmap(_pixmap(text_image, 380, 500))
        self.page_label.setText("")
        self.page_label.setPixmap(_pixmap(page_image, 380, 500))


class LogPanel(QDockWidget):
    def __init__(self, log_service: LogService, parent=None):
        super().__init__("操作日志", parent)
        self.log_service = log_service
        self.setObjectName("LogPanel")
        self.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.RightDockWidgetArea)
        widget = QWidget()
        layout = QVBoxLayout(widget)
        bar = QHBoxLayout()
        self.level = QComboBox()
        self.level.addItems(["全部", "INFO", "WARN", "ERROR"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("关键字筛选（文件名 / 操作 / 结果）")
        export = QPushButton("导出 CSV")
        export.clicked.connect(self._export)
        bar.addWidget(self.level)
        bar.addWidget(self.search, 1)
        bar.addWidget(export)
        layout.addLayout(bar)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["时间", "级别", "操作", "文件", "结果", "耗时(ms)"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table, 1)
        self.setWidget(widget)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)
        self.log_service.appended.connect(lambda _r: self._timer.start())
        self.level.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        records = self.log_service.records(self.level.currentText(), self.search.text().strip())
        records = records[:400]
        self.table.setRowCount(len(records))
        for row, record in enumerate(records):
            values = [
                record.get("time", "")[11:19],
                record.get("level", ""),
                record.get("action", ""),
                Path(record.get("path", "")).name if record.get("path") else "",
                record.get("result", "") or record.get("error", ""),
                str(record.get("elapsed_ms", "")),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if record.get("level") == "ERROR":
                    item.setForeground(Qt.red)
                elif record.get("level") == "WARN":
                    item.setForeground(Qt.darkYellow)
                self.table.setItem(row, col, item)

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出日志 CSV",
                                              str(Path.home() / "deskew-logs.csv"),
                                              "CSV (*.csv)")
        if not path:
            return
        records = self.log_service.records(self.level.currentText(), self.search.text().strip())
        try:
            self.log_service.export_csv(Path(path), records)
            self.log_service.log("日志导出", result=f"成功 {len(records)} 条")
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))


class HelpDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("快捷键与使用提示")
        self.resize(560, 700)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "打开即用：拖入图片或文件夹 → 自动测角 → 预览 → 批量导出。\n"
            "原图只读，结果另存；默认不裁切、不改背景。"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        table = QTableWidget(len(ACTIONS), 2)
        table.setHorizontalHeaderLabels(["功能", "快捷键"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, (key, label, _cat) in enumerate(ACTIONS):
            table.setItem(row, 0, QTableWidgetItem(label))
            table.setItem(row, 1, QTableWidgetItem(settings.shortcut(key)))
        layout.addWidget(table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
