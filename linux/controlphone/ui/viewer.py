"""Viewer pane: large single-device view (HQ stream) + tool column + footer."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..devices import PhoneDevice
from ..i18n import T
from .widgets import btn, icon_btn, label


class ViewerScreen(QWidget):
    """Displays HQ frame; mouse = touch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 200)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._image: QImage | None = None
        self._img_size = (0, 0)
        self.showing_overlay = True
        self._overlay_text = T("Đang mở luồng nét…")
        self.callbacks: dict[str, Callable] = {}
        self.setCursor(Qt.PointingHandCursor)

    def set_overlay_text(self, text: str) -> None:
        self._overlay_text = text
        self.showing_overlay = True
        self.update()

    def set_frame(self, arr) -> bool:
        h, w = arr.shape[:2]
        self._image = QImage(arr.data, w, h, w * 4, QImage.Format_RGB32).copy()
        changed = (w, h) != self._img_size
        self._img_size = (w, h)
        self.showing_overlay = False
        self.update()
        return changed

    def image_size(self) -> tuple[int, int]:
        if self._img_size[0] > 0:
            return self._img_size
        return 9, 19

    def clear_image(self) -> None:
        self._image = None
        self._img_size = (0, 0)
        self.showing_overlay = True
        self.update()

    def norm(self, pos: QPoint, clamp: bool = True) -> tuple[float, float]:
        W, H = self.width(), self.height()
        iw, ih = self.image_size()
        sc = min(W / iw, H / ih)
        w, h = iw * sc, ih * sc
        x = (pos.x() - (W - w) / 2) / w
        y = (pos.y() - (H - h) / 2) / h
        if clamp:
            x = max(0.0, min(1.0, x))
            y = max(0.0, min(1.0, y))
        return x, y

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            W, H = self.width(), self.height()
            p.fillRect(0, 0, W, H, QColor("#000000"))
            if self._image is not None:
                iw, ih = self._image.width(), self._image.height()
                sc = min(W / iw, H / ih)
                dw, dh = iw * sc, ih * sc
                dx, dy = (W - dw) / 2, (H - dh) / 2
                p.drawImage(QRectF(dx, dy, dw, dh), self._image, QRectF(0, 0, iw, ih))
            if self.showing_overlay:
                p.fillRect(0, 0, W, H, QColor(0, 0, 0, 150))
                p.setPen(QColor("#CCD0DD"))
                p.drawText(QRect(12, 0, W - 24, H), Qt.AlignCenter | Qt.TextWordWrap, self._overlay_text)
        finally:
            p.end()

    def mousePressEvent(self, e) -> None:
        if "press" in self.callbacks:
            self.callbacks["press"](self, e, self.norm(e.position().toPoint()))

    def mouseMoveEvent(self, e) -> None:
        if "move" in self.callbacks:
            self.callbacks["move"](self, e, self.norm(e.position().toPoint(), clamp=False))

    def mouseReleaseEvent(self, e) -> None:
        if "release" in self.callbacks:
            self.callbacks["release"](self, e, self.norm(e.position().toPoint()))

    def wheelEvent(self, e) -> None:
        if "wheel" in self.callbacks:
            self.callbacks["wheel"](self, e, self.norm(e.position().toPoint()))


class ViewerPane(QFrame):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.main = main_window
        self.setObjectName("viewer")
        self.setMinimumWidth(360)
        self.device_id: str | None = None
        self._focus_mode = False
        self._sidebar_offset = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # header
        self.head = QWidget()
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(6, 5, 6, 5)
        hl.setSpacing(4)
        self.v_prev = icon_btn("left", "Máy trước", click=lambda: self.step(-1))
        hl.addWidget(self.v_prev)
        self.title = QLabel("—")
        self.title.setStyleSheet("font-weight: 700;")
        self.sub = label("", "muted")
        head_text = QVBoxLayout()
        head_text.setSpacing(0)
        head_text.addWidget(self.title)
        head_text.addWidget(self.sub)
        hl.addLayout(head_text, 1)
        self.sync_hint = QLabel("")
        self.sync_hint.setStyleSheet("background: #26FF9F1C; color: #FF9F1C; border-radius: 9px; padding: 2px 8px;")
        self.sync_hint.hide()
        hl.addWidget(self.sync_hint)
        self.v_next = icon_btn("right", "Máy sau", click=lambda: self.step(1))
        hl.addWidget(self.v_next)
        self.v_close = icon_btn("x", "Đóng (Esc)", click=self.main.close_viewer)
        hl.addWidget(self.v_close)
        self._nav_widgets = [self.v_prev, self.v_next, self.v_close]
        root.addWidget(self.head)
        from .widgets import sep_v
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: rgba(128,128,128,60);")
        root.addWidget(line)

        # footer
        self.foot = QWidget()
        fl = QHBoxLayout(self.foot)
        fl.setContentsMargins(8, 6, 8, 6)
        fl.setSpacing(6)
        for text, ic, cb in [
            ("Ứng dụng", "apps", lambda: self.main.viewer_apps()),
            ("Tệp", "folder", lambda: self.main.viewer_files()),
            ("Thông tin", "info", lambda: self.main.viewer_info()),
            ("scrcpy", "monitor", lambda: self.main.viewer_scrcpy()),
        ]:
            b = btn(text, ic, "", cb, parent=self.foot)
            b.setMinimumHeight(28)
            fl.addWidget(b)
        fl.addStretch(1)
        root.addWidget(self.foot)

        # body: screen + tools
        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(8, 8, 8, 8)
        bl.setSpacing(8)
        self.screen = ViewerScreen()
        bl.addWidget(self.screen, 1)
        tools_scroll = QScrollArea()
        tools_scroll.setWidgetResizable(True)
        tools_scroll.setFixedWidth(52)
        tools_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        tools_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tools_w = QWidget()
        tl = QVBoxLayout(tools_w)
        tl.setContentsMargins(6, 0, 0, 0)
        tl.setSpacing(4)
        tools = [
            ("back", "back", "Quay lại (chuột phải)"), ("home", "home", "Màn hình chính (chuột giữa)"),
            ("recents", "recents", "Đa nhiệm"), None,
            ("power", "power", "Nguồn"), ("volup", "volup", "Tăng âm lượng"),
            ("voldown", "voldown", "Giảm âm lượng"), ("rotate", "rotate", "Xoay màn hình"), None,
            ("notif", "bell", "Kéo thanh thông báo"), ("unlock", "unlock", "Bật màn hình + vuốt mở khoá"),
            ("screenoff", "screenoff", "Tắt màn hình thật (vẫn xem)"), ("screenon", "sun", "Bật màn hình thật"), None,
            ("@paste", "clipboard", "Dán clipboard máy tính (Ctrl+V)"),
            ("@shotclip", "shotcopy", "Chụp màn hình vào clipboard (dán bằng Ctrl+V)"),
            ("@shot", "camera", "Chụp và tải ảnh"),
        ]
        for t in tools:
            if t is None:
                sp = QWidget()
                sp.setFixedHeight(4)
                tl.addWidget(sp)
                continue
            act_name, ic, tip = t
            b = icon_btn(ic, tip, "icon", lambda checked=False, a=act_name: self.main.viewer_tool(a), self)
            b.setFixedSize(38, 34)
            tl.addWidget(b)
        tl.addStretch(1)
        tools_scroll.setWidget(tools_w)
        bl.addWidget(tools_scroll)
        root.addWidget(body, 1)

        self.screen.callbacks = {
            "press": self._on_press,
            "move": self._on_move,
            "release": self._on_release,
            "wheel": self._on_wheel,
        }
        self.hide()

    # ---------- mouse ----------
    def _on_press(self, screen, e, pxy):
        d = self.main.manager.get(self.device_id) if self.device_id else None
        if not d:
            return
        screen.setFocus()
        targets = self.main.targets_for(d)
        if e.button() in (Qt.RightButton, Qt.BackButton):
            self.main.phone_act(targets, "back")
            return
        if e.button() == Qt.MiddleButton:
            self.main.phone_act(targets, "home")
            return
        if e.button() != Qt.LeftButton:
            return
        self.main.start_touch(targets, None, screen, pxy, viewer=True)

    def _on_move(self, screen, e, pxy):
        self.main.drag_touch(pxy, viewer=True)

    def _on_release(self, screen, e, pxy):
        self.main.end_touch(pxy, viewer=True)

    def _on_wheel(self, screen, e, pxy):
        d = self.main.manager.get(self.device_id) if self.device_id else None
        if not d:
            return
        v = max(-16.0, min(16.0, e.angleDelta().y() / 120.0))
        for x in self.main.targets_for(d):
            if x.in_recovery:
                continue
            s = x.control_session
            if s:
                s.scroll(pxy[0], pxy[1], 0, v)

    # ---------- open/close ----------
    def open(self, device_id: str) -> None:
        d = self.main.manager.get(device_id)
        if not d or d.pending:
            return
        if self.device_id == device_id:
            return
        if self.device_id:
            old = self.main.manager.get(self.device_id)
            if old:
                self.main.manager.release_hq(old)
                old.active = False
        self.device_id = device_id
        self.screen.clear_image()
        self.screen.set_overlay_text(T("Đang mở luồng nét…"))
        self.main.manager.acquire_hq(d)
        if d.hq_frames is not None:
            d.hq_frames.mark_dirty()
        d.active = True
        self.show()
        single = self.main.single is not None
        for w in self._nav_widgets:
            w.setVisible(not single)
        self.update_head()
        self.set_focus_mode(bool(self.main.store.settings.get("focusViewer", True)) or single)
        self.layout_viewer()
        self.screen.setFocus()
        self.main.notify_viewer_changed()

    def close(self) -> None:
        if self.device_id:
            d = self.main.manager.get(self.device_id)
            if d:
                self.main.manager.release_hq(d)
                d.active = False
        self.device_id = None
        self.screen.clear_image()
        self.hide()
        self.set_focus_mode(False)
        self.main.notify_viewer_changed()

    def step(self, direction: int) -> None:
        ids = [d.id for d in self.main.visible_devices() if not d.pending]
        if not ids:
            return
        cur = self.device_id
        i = ids.index(cur) if cur in ids else -1
        self.open(ids[(i + direction) % len(ids)])

    def update_head(self) -> None:
        d = self.main.manager.get(self.device_id) if self.device_id else None
        if not d:
            return
        if self.main.single is not None:
            # single mode: show connection status until the phone comes online
            self.title.setText(T("Đang kết nối…") if not d.is_online else f"#{d.num:02d} {d.display_name}")
            self.sub.setText(self.main.single or "")
        else:
            self.title.setText(f"#{d.num:02d} {d.display_name}")
            parts = [d.model]
            if not d.in_recovery:
                parts.append(f"Android {d.android}")
            parts.append((d.transport or "—").upper())
            if d.battery is not None:
                parts.append(f"{d.battery}%")
            self.sub.setText(" · ".join(p for p in parts if p))
        n = len(self.main.targets_for(d))
        show_sync = n > 1 and self.main.single is None
        self.sync_hint.setVisible(show_sync)
        if show_sync:
            self.sync_hint.setText(T("Đồng bộ {0} máy", n))

    def layout_viewer(self) -> None:
        if self.device_id is None or not self.isVisible():
            return
        self.screen.updateGeometry()
        if not self.main._focus_mode:
            # side-by-side: give the viewer a sensible width
            total = self.main.body.width() - (self.main.sidebar.width() if self.main.sidebar.isVisible() else 0)
            target = max(360, int(total * 0.45))
            if self.maximumWidth() != target:
                self.setFixedWidth(target)

    def set_focus_mode(self, on: bool) -> None:
        if on:
            self.setMinimumWidth(0)
            self.setMaximumWidth(16777215)
        self.main._focus_mode = on
        self.main.apply_focus_mode(on)

    def is_focus_mode(self) -> bool:
        return self._focus_mode

    def update_frame(self) -> None:
        d = self.main.manager.get(self.device_id) if self.device_id else None
        if not d:
            return
        fb = d.hq_frames
        if fb is None:
            return
        if d.in_recovery:
            n = d.recovery.frames
            if getattr(self.screen, "_rec_frames", None) == n:
                return
            self.screen._rec_frames = n
        item = fb.take()
        if item is None:
            return
        arr, _ = item
        self.screen.set_frame(arr)
