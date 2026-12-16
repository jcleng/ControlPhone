"""PhoneTile: custom-painted device tile (header + live screen with overlays)."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..devices import PhoneDevice
from ..i18n import T

HEADER_H = 26
MARGIN = 5
SCREEN_PAD = 2


class PhoneTile(QWidget):
    # raw mouse callbacks provided by MainWindow
    on_press: Callable | None = None
    on_move: Callable | None = None
    on_release: Callable | None = None
    on_wheel: Callable | None = None
    on_double_click_header: Callable | None = None
    on_hover_enter: Callable | None = None
    on_hover_leave: Callable | None = None

    tile_w = 180.0

    def __init__(self, device: PhoneDevice, parent=None):
        super().__init__(parent)
        self.device = device
        self._image: QImage | None = None
        self._img_size = (0, 0)
        self._last_frame_count = -1
        self._spinning = False
        self._spin_angle = 0
        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(60)
        self._spin_timer.timeout.connect(self._tick_spin)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.setFixedWidth(int(round(self.tile_w)))
        self._fit_height()
        self.setFixedWidth(int(round(self.tile_w)))

    # ---------- geometry ----------
    def aspect(self) -> float:
        if self._image is not None and self._image.width() > 0:
            return self._image.height() / self._image.width()
        d = self.device
        if d.video_w > 0 and d.video_h > 0:
            return d.video_h / d.video_w
        return 2.055

    def screen_rect(self) -> QRect:
        w = self.width() - 2 * MARGIN
        sw = max(40, w - 2 * SCREEN_PAD)
        sh = max(40, int(round(sw * self.aspect())))
        x = MARGIN + SCREEN_PAD
        y = MARGIN + HEADER_H + SCREEN_PAD
        return QRect(x, y, sw, sh)

    def _fit_height(self) -> None:
        sr = self.screen_rect()
        total = sr.y() + sr.height() + SCREEN_PAD + MARGIN
        self.setFixedHeight(total)
        self._update_spin()

    def set_tile_width(self, w: float) -> None:
        w = max(110.0, min(520.0, round(float(w))))
        if int(round(w)) == self.width():
            return
        self.setFixedWidth(int(round(w)))
        self._fit_height()
        self.update()

    def norm(self, pos: QPoint, clamp: bool = True) -> tuple[float, float]:
        """Normalised 0..1 coordinates within the drawn phone screen rect (letterboxed)."""
        sr = self.screen_rect()
        iw, ih = self._img_size
        if iw <= 0 or ih <= 0:
            iw, ih = 9, 18.5
        W, H = sr.width(), sr.height()
        sc = min(W / iw, H / ih)
        w, h = iw * sc, ih * sc
        x = (pos.x() - (sr.x() + (W - w) / 2)) / w
        y = (pos.y() - (sr.y() + (H - h) / 2)) / h
        if clamp:
            x = max(0.0, min(1.0, x))
            y = max(0.0, min(1.0, y))
        return x, y

    def in_screen(self, pos: QPoint) -> bool:
        return self.screen_rect().contains(pos)

    # ---------- frames ----------
    def update_frame(self) -> bool:
        d = self.device
        fb = d.frames if d else None
        if fb is None or not d.live or not d.visible:
            return False
        if d.in_recovery:
            if d.recovery.frames == self._last_frame_count:
                return False
            self._last_frame_count = d.recovery.frames
        item = fb.take()
        if item is None:
            return False
        arr, _count = item
        h, w = arr.shape[:2]
        img = QImage(arr.data, w, h, w * 4, QImage.Format_RGB32).copy()
        self._image = img
        new_size = (w, h) != self._img_size
        self._img_size = (w, h)
        if not d.has_frame:
            d.has_frame = True
        if new_size:
            self._fit_height()
        self.update()
        return True

    def invalidate_image(self) -> None:
        self._image = None
        self._img_size = (0, 0)
        self._fit_height()
        self.update()

    # ---------- spin ----------
    def _update_spin(self) -> None:
        d = self.device
        want = bool(d and d.overlay_kind == "spin")
        if want and not self._spinning:
            self._spinning = True
            self._spin_timer.start()
        elif not want and self._spinning:
            self._spinning = False
            self._spin_timer.stop()

    def _tick_spin(self) -> None:
        self._spin_angle = (self._spin_angle + 36) % 360
        self.update()

    # ---------- painting ----------
    def paintEvent(self, ev) -> None:
        d = self.device
        if d is None:
            return
        p = QPainter(self)
        try:
            self._paint(p, d)
        finally:
            p.end()

    def _paint(self, p: QPainter, d) -> None:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        from . import theme

        bg2 = QColor(theme.color("Bg2"))
        bg3 = QColor(theme.color("Bg3"))
        line = QColor(theme.color("Line"))
        text = QColor(theme.color("Text"))
        muted = QColor(theme.color("Muted"))
        accent = QColor(theme.color("Accent"))
        warn = QColor(theme.color("Warn"))
        sel_color = QColor(theme.color("SelBrush")) if d.selected else None

        w, h = self.width(), self.height()
        # card background
        p.setPen(QPen(line, 1))
        p.setBrush(bg2)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 7, 7)
        if sel_color is not None:
            p.setPen(QPen(sel_color, 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 7, 7)

        # header: number + name + battery
        hy = MARGIN + 4
        num = QColor(theme.color("Accent")) if not d.pending else muted
        f = QFont(self.font())
        f.setBold(True)
        f.setPointSizeF(max(8.0, f.pointSizeF()))
        p.setFont(f)
        p.setPen(num)
        p.drawText(QRect(MARGIN + 2, hy, 30, 18), Qt.AlignLeft | Qt.AlignVCenter, d.num_text)
        name = d.display_name
        batt = d.battery_text
        batt_w = 38 if batt else 0
        f2 = QFont(self.font())
        f2.setBold(False)
        p.setFont(f2)
        p.setPen(text)
        fm = p.fontMetrics()
        # right side badges: phone keyboard off (PC input only), USB, WiFi, root
        badges: list[tuple[str, str, bool]] = []
        if d.pc_keyboard_on:
            badges.append(("⌨", accent.name(), True))
        if d.has_usb:
            badges.append(("⊞", (text if d.transport == "usb" else muted).name(), d.transport == "usb"))
        if d.has_wifi:
            badges.append(("≋", (accent if d.transport == "wifi" else muted).name(), d.transport == "wifi"))
        if d.root:
            badges.append(("R", warn.name(), True))
        bx = w - MARGIN - batt_w - 4
        fb = QFont(self.font())
        fb.setPointSizeF(max(8.0, fb.pointSizeF() - 1.0))
        p.setFont(fb)
        for ch, col, strong in reversed(badges):
            bw = 14
            bx -= bw
            p.setPen(QColor(col))
            if not strong:
                p.setOpacity(0.55)
            p.drawText(QRect(bx, hy, bw, 18), Qt.AlignCenter, ch)
            p.setOpacity(1.0)
        badges_w = len(badges) * 14
        p.setFont(f2)
        fm = p.fontMetrics()
        name = fm.elidedText(name, Qt.ElideRight, max(10, w - (MARGIN + 2 + 30) - batt_w - badges_w - 12))
        p.drawText(QRect(MARGIN + 34, hy, w - (MARGIN + 34) - batt_w - badges_w - 6, 18), Qt.AlignLeft | Qt.AlignVCenter, name)
        if batt:
            bcol = accent if d.charging else (QColor(theme.color("Bad")) if d.battery is not None and d.battery <= 20 else muted)
            p.setPen(bcol)
            p.drawText(QRect(w - MARGIN - batt_w - 4, hy, batt_w, 18), Qt.AlignRight | Qt.AlignVCenter, batt)

        # screen background
        sr = self.screen_rect()
        p.fillRect(sr.adjusted(-1, -1, 1, 1), QColor(theme.color("Screen")))
        if self._image is not None:
            iw, ih = self._image.width(), self._image.height()
            sc = min(sr.width() / iw, sr.height() / ih)
            dw, dh = iw * sc, ih * sc
            dx = sr.x() + (sr.width() - dw) / 2
            dy = sr.y() + (sr.height() - dh) / 2
            p.drawImage(QRectF(dx, dy, dw, dh), self._image, QRectF(0, 0, iw, ih))
            # connection badges bottom-left
            self._paint_conn(p, sr, d, muted)
        else:
            # overlay when no frame
            self._paint_overlay(p, sr, d, muted, text, warn=QColor(theme.color("Warn")), bad=QColor(theme.color("Bad")))

        if self._image is not None and d.overlay_kind in ("soft", "pause", "spin"):
            # soft dark overlay for zoomed/paused/spinning
            if d.overlay_kind == "soft":
                p.fillRect(sr, QColor(0, 0, 0, 110))
                title = "Đang xem ở màn hình lớn" if d.zoomed else "Tạm dừng xem"
                if d.paused and not d.zoomed:
                    title = "Tạm dừng xem"
                p.setPen(QColor("#CCD0DD"))
                p.drawText(sr, Qt.AlignCenter, T(title))

    def _paint_conn(self, p: QPainter, sr: QRect, d: PhoneDevice, muted: QColor) -> None:
        # small overlay icons: transport + root
        marks = []
        if d.transport == "usb":
            marks.append("USB")
        elif d.transport == "wifi":
            marks.append("WiFi")
        if d.root:
            marks.append("root")
        if not marks:
            return
        f = QFont(self.font())
        f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
        p.setFont(f)
        p.setPen(QColor("#D0D4E0"))
        txt = " · ".join(marks)
        r = QRect(sr.x() + 4, sr.bottom() - 18, sr.width() - 8, 16)
        p.fillRect(QRect(r.x() - 2, r.y(), p.fontMetrics().horizontalAdvance(txt) + 6, 15), QColor(0, 0, 0, 140))
        p.drawText(r, Qt.AlignLeft | Qt.AlignVCenter, txt)

    def _paint_overlay(self, p: QPainter, sr: QRect, d: PhoneDevice, muted: QColor, text: QColor, warn: QColor, bad: QColor) -> None:
        p.fillRect(sr, QColor("#11141A"))
        kind = d.overlay_kind
        if kind == "spin":
            # spinner arc
            cx, cy = sr.center().x(), sr.center().y() - 8
            rad = 14
            pen = QPen(QColor("#CCD0DD"), 3)
            p.setPen(pen)
            p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), int((90 - self._spin_angle) * 16), 100 * 16)
            title = T("Đang kết nối…") if d.is_online else T(d.error) if d.error else T("Đang kết nối…")
            p.setPen(QColor("#CCD0DD"))
            p.setFont(self.font())
            fm = p.fontMetrics()
            lines = self._wrap(fm, title, sr.width() - 16, 3)
            y = cy + rad + 12
            for ln in lines:
                p.drawText(QRect(sr.x() + 8, y, sr.width() - 16, 16), Qt.AlignHCenter | Qt.AlignVCenter, ln)
                y += 16
            return
        title = d.overlay_title or ""
        title = T(title, d.android) if title else ""
        sub = d.overlay_sub or ""
        sub = T(sub) if sub else ""
        if kind == "spin" and not title:
            title = T("Đang kết nối…")
        col = QColor("#CCD0DD")
        if kind == "err":
            col = bad if d.pending else warn
        p.setPen(col)
        p.setFont(self.font())
        fm = p.fontMetrics()
        lines = self._wrap(fm, title, sr.width() - 16, 8)
        sub_lines = self._wrap(fm, sub, sr.width() - 16, 5) if sub else []
        total = len(lines) * 16 + (8 + len(sub_lines) * 14 if sub_lines else 0)
        y = sr.center().y() - total // 2
        for ln in lines:
            p.drawText(QRect(sr.x() + 8, y, sr.width() - 16, 16), Qt.AlignHCenter | Qt.AlignVCenter, ln)
            y += 16
        if sub_lines:
            y += 6
            f3 = QFont(self.font())
            f3.setPointSizeF(max(7.5, f3.pointSizeF() - 1.0))
            p.setFont(f3)
            p.setPen(QColor("#AAB0C0"))
            for ln in sub_lines:
                p.drawText(QRect(sr.x() + 8, y, sr.width() - 16, 14), Qt.AlignHCenter | Qt.AlignVCenter, ln)
                y += 14

    @staticmethod
    def _wrap(fm, text: str, width: int, max_lines: int) -> list[str]:
        out: list[str] = []
        for para in str(text).split("\n"):
            line = ""
            for word in para.split(" "):
                cand = (line + " " + word).strip()
                if fm.horizontalAdvance(cand) > width and line:
                    out.append(line)
                    line = word
                else:
                    line = cand
            out.append(line)
        if len(out) > max_lines:
            out = out[:max_lines]
            if out:
                out[-1] = out[-1][: max(0, len(out[-1]) - 1)] + "…"
        return out

    # ---------- input ----------
    def mousePressEvent(self, e) -> None:
        pos = e.position().toPoint()
        in_screen = self.in_screen(pos)
        if self.on_press:
            self.on_press(self, e, in_screen, self.norm(pos))

    def mouseMoveEvent(self, e) -> None:
        pos = e.position().toPoint()
        if self.on_move:
            self.on_move(self, e, self.in_screen(pos), self.norm(pos, clamp=False))

    def mouseReleaseEvent(self, e) -> None:
        pos = e.position().toPoint()
        if self.on_release:
            self.on_release(self, e, self.in_screen(pos), self.norm(pos))

    def mouseDoubleClickEvent(self, e) -> None:
        pos = e.position().toPoint()
        if not self.in_screen(pos) and e.button() == Qt.LeftButton and self.on_double_click_header:
            self.on_double_click_header(self)

    def wheelEvent(self, e) -> None:
        pos = e.position().toPoint()
        if self.on_wheel:
            self.on_wheel(self, e, self.in_screen(pos), self.norm(pos))

    def enterEvent(self, e) -> None:
        if self.on_hover_enter:
            self.on_hover_enter(self)

    def leaveEvent(self, e) -> None:
        if self.on_hover_leave:
            self.on_hover_leave(self)
