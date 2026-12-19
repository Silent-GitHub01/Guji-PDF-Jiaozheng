"""预览视图：缩放/平移、按住看原图、分屏对比、裁切遮罩、一图一框。"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QGraphicsPixmapItem, QGraphicsRectItem,
                               QGraphicsScene, QGraphicsView)

from core.models import Rect


class PreviewView(QGraphicsView):
    selectionCommitted = Signal(object)     # Rect（输出画布坐标）
    selectionCleared = Signal()
    zoomChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PreviewView")
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(420, 420)

        self._original_item = QGraphicsPixmapItem()
        self._corrected_item = QGraphicsPixmapItem()
        for item in (self._original_item, self._corrected_item):
            item.setTransformationMode(Qt.SmoothTransformation)
            item.setZValue(0)
        self._original_item.setVisible(False)
        self._scene.addItem(self._original_item)
        self._scene.addItem(self._corrected_item)

        self._shade_items = [QGraphicsRectItem() for _ in range(4)]
        for item in self._shade_items:
            item.setBrush(QBrush(QColor(20, 20, 20, 120)))
            item.setPen(QPen(Qt.NoPen))
            item.setZValue(10)
            item.setAcceptedMouseButtons(Qt.NoButton)
            item.setVisible(False)
            self._scene.addItem(item)
        self._crop_border = QGraphicsRectItem()
        self._crop_border.setPen(QPen(QColor(240, 190, 80), 1.5, Qt.DashLine))
        self._crop_border.setBrush(Qt.NoBrush)
        self._crop_border.setZValue(11)
        self._crop_border.setAcceptedMouseButtons(Qt.NoButton)
        self._crop_border.setVisible(False)
        self._scene.addItem(self._crop_border)

        self._sel_item = QGraphicsRectItem()
        self._sel_item.setPen(QPen(QColor(66, 165, 245), 2, Qt.DashLine))
        self._sel_item.setBrush(QBrush(QColor(66, 165, 245, 40)))
        self._sel_item.setZValue(30)
        self._sel_item.setAcceptedMouseButtons(Qt.NoButton)
        self._sel_item.setVisible(False)
        self._scene.addItem(self._sel_item)

        self._handles: list[QGraphicsRectItem] = []
        for _ in range(8):
            handle = QGraphicsRectItem()
            handle.setPen(QPen(QColor(30, 110, 190), 1.5))
            handle.setBrush(QBrush(QColor(255, 255, 255)))
            handle.setZValue(32)
            handle.setAcceptedMouseButtons(Qt.NoButton)
            handle.setVisible(False)
            self._scene.addItem(handle)
            self._handles.append(handle)

        self._drag_item = QGraphicsRectItem()
        self._drag_item.setPen(QPen(QColor(255, 152, 0), 2, Qt.DashLine))
        self._drag_item.setBrush(QBrush(QColor(255, 152, 0, 40)))
        self._drag_item.setZValue(31)
        self._drag_item.setAcceptedMouseButtons(Qt.NoButton)
        self._drag_item.setVisible(False)
        self._scene.addItem(self._drag_item)

        self._split_line = QGraphicsRectItem()
        self._split_line.setBrush(QBrush(QColor(120, 120, 120, 160)))
        self._split_line.setPen(QPen(Qt.NoPen))
        self._split_line.setZValue(5)
        self._split_line.setVisible(False)
        self._split_line.setAcceptedMouseButtons(Qt.NoButton)
        self._scene.addItem(self._split_line)

        self._mode = "single"       # single | split
        self._preview_scale = 1.0
        self._offset_x = 0.0
        self._canvas_size = (1, 1)
        self._image_size = (1, 1)
        self._crop_rect = None
        self._selection_full: Rect | None = None
        self._tool_active = False
        self._square_lock = False
        self._drag_start = None
        self._edit_mode: str | None = None
        self._resize_handle = -1
        self._drag_rect: Rect | None = None
        self._holding_original = False
        self._has_preview = False

    # ---------- 数据 ----------
    def set_preview(self, corrected: QPixmap, original: QPixmap, crop_rect: Rect,
                    scale: float, canvas_size: tuple[int, int], image_size: tuple[int, int],
                    keep_view: bool = True) -> None:
        first = not self._has_preview
        self._has_preview = True
        self._preview_scale = max(1e-6, float(scale))
        self._canvas_size = (max(1, canvas_size[0]), max(1, canvas_size[1]))
        self._image_size = image_size
        self._crop_rect = crop_rect
        self._corrected_item.setPixmap(corrected)
        self._original_item.setPixmap(original)
        self._layout_items()
        self._update_shades()
        self._update_selection_item()
        if not keep_view or first:
            self.fit_view()
        self.zoomChanged.emit(self.zoom_percent())

    def set_selection(self, rect: Rect | None) -> None:
        self._selection_full = rect
        self._update_selection_item()

    def clear(self) -> None:
        self._has_preview = False
        self._corrected_item.setPixmap(QPixmap())
        self._original_item.setPixmap(QPixmap())
        self._crop_rect = None
        self._selection_full = None
        self._sel_item.setVisible(False)
        self._drag_item.setVisible(False)
        for handle in self._handles:
            handle.setVisible(False)
        for item in self._shade_items:
            item.setVisible(False)
        self._crop_border.setVisible(False)
        self._scene.setSceneRect(QRectF(0, 0, 1, 1))
        self.resetTransform()

    def current_selection(self) -> Rect | None:
        return self._selection_full

    def set_tool_active(self, active: bool) -> None:
        self._tool_active = active
        self.setDragMode(QGraphicsView.NoDrag if active else QGraphicsView.ScrollHandDrag)
        self.viewport().setCursor(Qt.CrossCursor if active else Qt.ArrowCursor)
        self._update_selection_item()

    def set_square_lock(self, locked: bool) -> None:
        self._square_lock = locked

    def set_mode(self, mode: str) -> None:
        self._mode = "split" if mode == "split" else "single"
        self._layout_items()
        self._update_shades()
        self._update_selection_item()
        self.fit_view()

    def show_original(self, show: bool) -> None:
        if self._mode == "split":
            return
        self._holding_original = show
        self._corrected_item.setVisible(not show)
        self._original_item.setVisible(show)
        for item in self._shade_items:
            item.setVisible(not show and self._crop_rect is not None)
        self._crop_border.setVisible(not show and self._crop_rect is not None)
        self._sel_item.setVisible(not show and self._selection_full is not None)
        for handle in self._handles:
            handle.setVisible(not show and self._tool_active
                              and self._selection_full is not None)
        if show:
            self._drag_item.setVisible(False)

    # ---------- 布局 ----------
    def _layout_items(self) -> None:
        cw = self._corrected_item.pixmap().width()
        ch = self._corrected_item.pixmap().height()
        ow = self._original_item.pixmap().width()
        oh = self._original_item.pixmap().height()
        if self._mode == "split":
            gap = 28
            self._original_item.setPos(0, 0)
            self._original_item.setVisible(True)
            self._corrected_item.setPos(ow + gap, 0)
            self._corrected_item.setVisible(True)
            self._offset_x = float(ow + gap)
            self._split_line.setRect(ow + gap / 2 - 1, 0, 2, max(ch, oh))
            self._split_line.setVisible(True)
            self._scene.setSceneRect(QRectF(0, 0, ow + gap + cw, max(ch, oh)))
        else:
            self._original_item.setPos(0, 0)
            self._original_item.setVisible(self._holding_original)
            self._corrected_item.setPos(0, 0)
            self._corrected_item.setVisible(not self._holding_original)
            self._offset_x = 0.0
            self._split_line.setVisible(False)
            self._scene.setSceneRect(QRectF(0, 0, max(ow, cw), max(oh, ch)))

    def _update_shades(self) -> None:
        visible = self._crop_rect is not None and not self._holding_original
        for item in self._shade_items:
            item.setVisible(visible)
        self._crop_border.setVisible(visible)
        if not visible or self._crop_rect is None:
            return
        s = self._preview_scale
        base = self._offset_x
        r = QRectF(self._crop_rect.x * s + base, self._crop_rect.y * s,
                   self._crop_rect.w * s, self._crop_rect.h * s)
        cw = self._canvas_size[0] * s
        ch = self._canvas_size[1] * s
        self._shade_items[0].setRect(QRectF(base, 0, cw, max(0.0, r.top())))
        self._shade_items[1].setRect(QRectF(base, r.bottom(), cw,
                                            max(0.0, ch - r.bottom())))
        self._shade_items[2].setRect(QRectF(base, r.top(), max(0.0, r.left() - base),
                                            r.height()))
        self._shade_items[3].setRect(QRectF(r.right(), r.top(),
                                            max(0.0, base + cw - r.right()), r.height()))
        self._crop_border.setRect(r)

    def _update_selection_item(self) -> None:
        if self._selection_full is None or self._holding_original:
            self._sel_item.setVisible(False)
            for handle in self._handles:
                handle.setVisible(False)
            return
        s = self._preview_scale
        r = self._selection_full
        self._sel_item.setRect(QRectF(r.x * s + self._offset_x, r.y * s, r.w * s, r.h * s))
        self._sel_item.setVisible(True)
        points = [
            (r.x, r.y), (r.x + r.w / 2, r.y), (r.x + r.w, r.y),
            (r.x + r.w, r.y + r.h / 2), (r.x + r.w, r.y + r.h),
            (r.x + r.w / 2, r.y + r.h), (r.x, r.y + r.h), (r.x, r.y + r.h / 2),
        ]
        for item, (hx, hy) in zip(self._handles, points):
            item.setRect(QRectF(hx * s + self._offset_x - 9, hy * s - 9, 18, 18))
            item.setVisible(self._tool_active)

    # ---------- 坐标 ----------
    def output_point(self, scene_pos: QPointF) -> tuple[float, float]:
        return ((scene_pos.x() - self._offset_x) / self._preview_scale,
                scene_pos.y() / self._preview_scale)

    def _clamp_output(self, x: float, y: float) -> tuple[float, float]:
        return (max(0.0, min(float(self._canvas_size[0]), x)),
                max(0.0, min(float(self._canvas_size[1]), y)))

    # ---------- 缩放 ----------
    def zoom_percent(self) -> float:
        return self.transform().m11() * self._preview_scale * 100.0

    def fit_view(self) -> None:
        rect = self._scene.sceneRect()
        if rect.width() > 1 and rect.height() > 1:
            self.fitInView(rect, Qt.KeepAspectRatio)
            self.zoomChanged.emit(self.zoom_percent())

    def zoom_actual(self) -> None:
        if not self._has_preview:
            return
        scale = 1.0 / self._preview_scale
        scale = max(0.05, min(8.0, scale))
        self.resetTransform()
        self.scale(scale, scale)
        self.zoomChanged.emit(self.zoom_percent())

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.05
        else:
            factor = 1.18
        current = self.transform().m11()
        if event.angleDelta().y() > 0:
            if current * factor > 40:
                return
            self.scale(factor, factor)
        else:
            if current / factor < 0.025:
                return
            self.scale(1 / factor, 1 / factor)
        self.zoomChanged.emit(self.zoom_percent())

    # ---------- 框选 ----------
    def _handle_at(self, scene_pos: QPointF) -> int:
        if self._selection_full is None:
            return -1
        scale = self._preview_scale
        r = self._selection_full
        points = [
            (r.x, r.y), (r.x + r.w / 2, r.y), (r.x + r.w, r.y),
            (r.x + r.w, r.y + r.h / 2), (r.x + r.w, r.y + r.h),
            (r.x + r.w / 2, r.y + r.h), (r.x, r.y + r.h), (r.x, r.y + r.h / 2),
        ]
        threshold = 16.0 / max(0.05, self.transform().m11())
        for i, (hx, hy) in enumerate(points):
            px = hx * scale + self._offset_x
            py = hy * scale
            if (scene_pos.x() - px) ** 2 + (scene_pos.y() - py) ** 2 <= threshold ** 2:
                return i
        return -1

    def mousePressEvent(self, event) -> None:
        if (self._tool_active and event.button() == Qt.LeftButton
                and self._has_preview and not self._holding_original):
            pos = self.mapToScene(event.position().toPoint())
            x, y = self.output_point(pos)
            x, y = self._clamp_output(x, y)
            for handle in self._handles:
                handle.setVisible(False)
            if self._selection_full is not None:
                handle = self._handle_at(pos)
                if handle >= 0:
                    self._edit_mode = "resize"
                    self._resize_handle = handle
                    self._drag_rect = self._selection_full
                    self._drag_start = (x, y)
                    self._drag_item.setRect(self._sel_item.rect())
                    self._drag_item.setVisible(True)
                    event.accept()
                    return
                if (self._selection_full.x <= x <= self._selection_full.x2
                        and self._selection_full.y <= y <= self._selection_full.y2):
                    self._edit_mode = "move"
                    self._drag_rect = self._selection_full
                    self._drag_start = (x, y)
                    self._drag_item.setRect(self._sel_item.rect())
                    self._drag_item.setVisible(True)
                    event.accept()
                    return
            self._edit_mode = "new"
            self._resize_handle = -1
            self._drag_rect = None
            self._drag_start = (x, y)
            self._drag_item.setRect(QRectF(pos.x() - self._offset_x, pos.y(), 0, 0))
            self._drag_item.setVisible(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def _resized_rect(self, x: float, y: float) -> Rect:
        r = self._drag_rect or Rect(0, 0, 8, 8)
        left, top, right, bottom = r.x, r.y, r.x2, r.y2
        h = self._resize_handle
        if h in (0, 6, 7):
            left = min(x, right - 8)
        if h in (2, 3, 4):
            right = max(x, left + 8)
        if h in (0, 1, 2):
            top = min(y, bottom - 8)
        if h in (4, 5, 6):
            bottom = max(y, top + 8)
        left = max(0.0, min(float(self._canvas_size[0]) - 8, left))
        top = max(0.0, min(float(self._canvas_size[1]) - 8, top))
        right = max(left + 8, min(float(self._canvas_size[0]), right))
        bottom = max(top + 8, min(float(self._canvas_size[1]), bottom))
        return Rect(left, top, right - left, bottom - top)

    def mouseMoveEvent(self, event) -> None:
        if self._edit_mode is not None and self._drag_start is not None:
            pos = self.mapToScene(event.position().toPoint())
            x, y = self.output_point(pos)
            x, y = self._clamp_output(x, y)
            s = self._preview_scale
            if self._edit_mode == "move" and self._drag_rect is not None:
                x0, y0 = self._drag_start
                dx, dy = x - x0, y - y0
                r = self._drag_rect
                nx = max(0.0, min(float(self._canvas_size[0]) - r.w, r.x + dx))
                ny = max(0.0, min(float(self._canvas_size[1]) - r.h, r.y + dy))
                rect_out = Rect(nx, ny, r.w, r.h)
            elif self._edit_mode == "resize":
                rect_out = self._resized_rect(x, y)
            else:
                x0, y0 = self._drag_start
                dx, dy = x - x0, y - y0
                if event.modifiers() & Qt.ControlModifier or self._square_lock:
                    side = max(abs(dx), abs(dy))
                    dx = side if dx >= 0 else -side
                    dy = side if dy >= 0 else -side
                x1, y1 = self._clamp_output(x0 + dx, y0 + dy)
                rect_out = Rect(min(x0, x1), min(y0, y1),
                                abs(x1 - x0), abs(y1 - y0))
            self._drag_item.setRect(QRectF(rect_out.x * s + self._offset_x, rect_out.y * s,
                                           rect_out.w * s, rect_out.h * s))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._edit_mode is not None and event.button() == Qt.LeftButton:
            rect = self._drag_item.rect()
            x0 = (rect.left() - self._offset_x) / self._preview_scale
            y0 = rect.top() / self._preview_scale
            w = rect.width() / self._preview_scale
            h = rect.height() / self._preview_scale
            self._drag_item.setVisible(False)
            self._edit_mode = None
            self._drag_start = None
            self._drag_rect = None
            self._resize_handle = -1
            if w >= 8 and h >= 8:
                self.selectionCommitted.emit(Rect(round(x0, 2), round(y0, 2),
                                                  round(w, 2), round(h, 2)))
            self._update_selection_item()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape and self._edit_mode is not None:
            self._edit_mode = None
            self._drag_start = None
            self._drag_rect = None
            self._resize_handle = -1
            self._drag_item.setVisible(False)
            self._update_selection_item()
            event.accept()
            return
        super().keyPressEvent(event)
