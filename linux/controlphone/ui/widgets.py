"""Shared UI helpers: icons (SVG-ish text/Unicode), toasts, task cards, flow layout, dialogs base."""
from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..i18n import T

# Simple Unicode glyphs work on any Linux font (no Segoe icon font available).
ICONS = {
    "sidebar": "☰", "phone": "▣", "download": "↓", "eye": "◉", "pause": "▯▯", "play": "▶",
    "grid": "▦", "fit": "⤢", "heart": "♥", "moon": "☾", "sun": "☀", "settings": "⚙",
    "search": "⌕", "checksq": "☑", "square": "☐", "invert": "⇄", "back": "◀", "home": "⌂",
    "recents": "□", "power": "⊗", "voldown": "−", "volup": "+", "unlock": "☖", "screenoff": "⊘",
    "type": "✎", "clipboard": "❐", "apps": "▤", "package": "▣", "upload": "↑", "link": "⇗",
    "terminal": ">_", "camera": "◎", "more": "⋯", "left": "‹", "right": "›", "x": "✕",
    "rotate": "↻", "bell": "♪", "shotcopy": "❐", "folder": "▸", "info": "ℹ", "monitor": "▣",
    "wifi": "≋", "wifioff": "⊘", "usb": "⊞", "scan": "◎", "key": "☖", "refresh": "⟳",
    "eraser": "⌫", "tag": "#", "plus": "+", "plug": "⊞", "hash": "#", "shield": "◈",
    "trash": "⌫", "file": "▢", "check": "✓", "copy": "❐", "zap": "⚡", "stop": "■",
    "maximize": "⤢", "globe": "◎", "up": "⇧", "mute": "⊘", "warn": "⚠", "keyboard": "⌨",
}


def icon(name: str) -> str:
    return ICONS.get(name, "•")


def btn(text: str = "", icon_name: str | None = None, style: str = "", click: Callable | None = None,
        tip: str | None = None, parent=None) -> QPushButton:
    label = (icon(icon_name) + " " if icon_name else "") + (T(text) if text else "")
    b = QPushButton(label, parent)
    if style:
        b.setObjectName(style)
    if click:
        b.clicked.connect(lambda checked=False: click())
    if tip:
        b.setToolTip(T(tip))
    b.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
    return b


def icon_btn(name: str, tip: str = "", style: str = "iconghost", click: Callable | None = None, parent=None) -> QPushButton:
    b = btn("", name, style, click, tip, parent)
    if style in ("icon", "iconghost"):
        b.setFixedSize(30, 26)
    return b


def compact(b: QPushButton) -> QPushButton:
    b.setObjectName("compact")
    b.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return b


def label(text: str = "", obj: str | None = None, wrap: bool = False, parent=None) -> QLabel:
    lb = QLabel(T(text), parent)
    if obj:
        lb.setObjectName(obj)
    if wrap:
        lb.setWordWrap(True)
    lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def sep_v() -> QFrame:
    f = QFrame()
    f.setObjectName("sep")
    f.setFixedWidth(1)
    f.setMinimumHeight(20)
    return f


# ---------------- FlowLayout (wrapping tiles) ----------------
class FlowLayout(QLayout):
    def __init__(self, parent=None, h_spacing=10, v_spacing=10):
        super().__init__(parent)
        self._items = []
        self._h = h_spacing
        self._v = v_spacing
        self.setContentsMargins(6, 6, 6, 6)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        x = rect.x() + m.left()
        y = rect.y() + m.top()
        right = rect.right() - m.right()
        line_h = 0
        for it in self._items:
            w = it.widget() if it.widget() is not None else None
            if w is not None and w.isHidden():
                continue
            hint = it.sizeHint()
            if x + hint.width() > right and line_h > 0:
                x = rect.x() + m.left()
                y += line_h + self._v
                line_h = 0
            if not test_only:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._h
            line_h = max(line_h, hint.height())
        return y + line_h + m.bottom() - rect.y()


# ---------------- Toast ----------------
class Toast(QLabel):
    def __init__(self, parent: QWidget, text: str, kind: str, ms: int):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setMinimumWidth(260)
        self.setMaximumWidth(360)
        bg = {"ok": "#1E7A4C", "err": "#A83A38"}.get(kind, "#2B3140")
        self.setStyleSheet(
            f"background: {bg}; color: white; border-radius: 9px; padding: 9px 12px; font-size: 12.5px;"
        )
        self.adjustSize()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close)
        self._timer.start(max(500, ms))
        self.mousePressEvent = lambda e: self.close()

    def close(self):
        if self.parent() is not None:
            host = self.parent()
            super().close()
            self.deleteLater()
            if hasattr(host, "relayout_toasts"):
                try:
                    host.relayout_toasts()
                except Exception:  # noqa: BLE001
                    pass


class ToastHost(QWidget):
    """Bottom-right toast + task card overlay inside the main window."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self._toasts: list[Toast] = []
        self._tasks: dict[int, TaskCard] = {}
        self._task_order: list[int] = []
        self._task_timers: dict[int, QTimer] = {}
        self.setFixedWidth(350)

    def toast(self, msg: str, kind: str = "", ms: int = 3200) -> None:
        t = Toast(self, T(msg), kind, ms)
        t.show()
        t.raise_()
        self._toasts.append(t)
        while len(self._toasts) > 5:
            old = self._toasts.pop(0)
            old.close()
        self.relayout_toasts()

    def relayout_toasts(self) -> None:
        self._toasts = [t for t in self._toasts if t.isVisible()]
        h = self.height()
        w = self.width()
        y = h - 12
        for t in reversed(self._toasts):
            t.adjustSize()
            t.setFixedWidth(min(350, max(260, t.sizeHint().width())))
            t.adjustSize()
            y -= t.height() + 6
            t.move(w - t.width() - 4, y)
            t.raise_()
        # tasks are laid above (toasts overlay on top); in this simplified layout toasts are placed at bottom
        # and task cards start from the bottom too when no toasts, so reposition tasks after toasts
        ty = y - 6
        for tid in reversed(self._task_order):
            card = self._tasks.get(tid)
            if not card or not card.isVisible():
                continue
            card.adjustSize()
            ty -= card.height() + 6
            card.move(w - card.width() - 4, ty)
            card.raise_()

    def add_task(self, task) -> "TaskCard | None":
        card = self._tasks.get(task.id)
        if card is None:
            card = TaskCard(self, task)
            self._tasks[task.id] = card
            self._task_order.insert(0, task.id)
            card.show()
            while len(self._task_order) > 6:
                old = self._task_order.pop()
                oldc = self._tasks.pop(old, None)
                if oldc:
                    oldc.deleteLater()
        card.update_task(task)
        self.relayout_toasts()
        return card

    def hide_task(self, task_id: int) -> None:
        card = self._tasks.pop(task_id, None)
        if task_id in self._task_order:
            self._task_order.remove(task_id)
        timer = self._task_timers.pop(task_id, None)
        if timer:
            timer.stop()
        if card:
            card.hide()
            card.deleteLater()
        self.relayout_toasts()

    def schedule_expire(self, task_id: int, ms: int) -> None:
        if task_id in self._task_timers:
            return
        t = QTimer(self)
        t.setSingleShot(True)
        t.timeout.connect(lambda: self.hide_task(task_id))
        t.start(ms)
        self._task_timers[task_id] = t


class TaskCard(QFrame):
    clicked = Signal(object)

    def __init__(self, host: ToastHost, task):
        super().__init__(host)
        self.host = host
        self.task = task
        self.setObjectName("taskCard")
        self.setFixedWidth(340)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 10, 9)
        lay.setSpacing(5)
        head = QHBoxLayout()
        self.title = QLabel(T(task.title), self)
        f = self.title.font()
        f.setWeight(QFont.DemiBold)
        self.title.setFont(f)
        close_btn = icon_btn("x", "Đóng", "iconghost", self._dismiss, self)
        close_btn.setFixedSize(22, 20)
        head.addWidget(self.title, 1)
        head.addWidget(close_btn)
        lay.addLayout(head)
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 100)
        self.bar.setFixedHeight(8)
        lay.addWidget(self.bar)
        self.info = QLabel("", self)
        self.info.setObjectName("muted")
        lay.addWidget(self.info)
        self._dismissed = False
        self.mousePressEvent = lambda e: self.clicked.emit(task)

    def _dismiss(self):
        self._dismissed = True
        self.hide()
        self.host.hide_task(self.task.id)

    def update_task(self, task):
        self.task = task
        self.title.setText(T(task.title))
        self.bar.setValue(int(task.progress))
        parts = [f"{task.done}/{task.total}", f"✓ {task.ok_count}"]
        if task.fail > 0:
            parts.append(f"✗ {task.fail}")
        status = T("Xong · bấm để xem") if task.finished else T("Đang chạy…")
        parts.append(status)
        self.info.setText("   ".join(parts))
        if task.finished:
            self.setObjectName("taskCardFail" if task.fail > 0 else "taskCardDone")
            self.style().unpolish(self)
            self.style().polish(self)
        self.adjustSize()


def result_row(ok: bool, name: str, msg: str) -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 6)
    ic = QLabel("✓" if ok else "✕")
    ic.setObjectName("ok" if ok else "bad")
    ic.setFixedWidth(18)
    nm = QLabel(name)
    nm.setWordWrap(True)
    nm.setFixedWidth(190)
    nm.setStyleSheet("font-weight: 600;")
    tx = QPlainTextEdit(msg)
    tx.setReadOnly(True)
    tx.setFixedHeight(min(160, max(34, 16 * (msg.count("\n") + 1) + 12)))
    h.addWidget(ic, 0, Qt.AlignTop)
    h.addWidget(nm, 0)
    h.addWidget(tx, 1)
    return w


def confirm(parent, title: str, text: str, ok_text: str = "Đồng ý", danger: bool = False) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(T(title))
    box.setText(T(text))
    yes = box.addButton(T(ok_text), QMessageBox.AcceptRole)
    box.addButton(T("Huỷ"), QMessageBox.RejectRole)
    if danger:
        yes.setObjectName("dangerFill")
    box.exec()
    return box.clickedButton() is yes


class Dlg(QDialog):
    """Unified dialog: title, scrollable body + field/input/check helpers, button row."""

    def __init__(self, parent, title: str, width: int = 520, height: int | None = None):
        super().__init__(parent)
        self._post = getattr(parent, "_post", None)
        self.setWindowTitle(T(title))
        self.setModal(False)
        self.resize(width, height or 200)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        outer = QVBoxLayout()
        outer.setContentsMargins(18, 14, 18, 6)
        self.body = QVBoxLayout()
        outer.addLayout(self.body)
        self._body_widget = QWidget()
        self._body_widget.setLayout(outer)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self._body_widget)
        root.addWidget(self.scroll, 1)
        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(18, 8, 18, 14)
        self.actions.addStretch(1)
        root.addLayout(self.actions)
        self._buttons: list[tuple[QPushButton, Callable]] = []

    def add_text(self, text: str, obj: str | None = None, size: float | None = None) -> QLabel:
        lb = label(text, obj, wrap=True, parent=self)
        if size:
            lb.setStyleSheet(f"font-size: {size}px;")
        self.body.addWidget(lb)
        return lb

    def add_note(self, text: str) -> QLabel:
        frame = QFrame(self)
        frame.setObjectName("noteBox")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(10, 8, 10, 8)
        lb = label(text, "muted", wrap=True, parent=frame)
        lay.addWidget(lb)
        self.body.addWidget(frame)
        return lb

    def field(self, label_text: str, control: QWidget) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 10)
        lay.setSpacing(5)
        if label_text:
            lay.addWidget(label(label_text, "muted", wrap=True))
        lay.addWidget(control)
        return w

    def add_field(self, label_text: str, control: QWidget) -> QWidget:
        w = self.field(label_text, control)
        self.body.addWidget(w)
        return w

    def add_input(self, label_text: str, value: str = "", placeholder: str = "", multiline: bool = False):
        if multiline:
            w = QPlainTextEdit()
            w.setPlainText(value)
            w.setPlaceholderText(T(placeholder) if placeholder else "")
            w.setFixedHeight(110)
        else:
            w = QLineEdit(value)
            w.setPlaceholderText(T(placeholder) if placeholder else "")
        self.add_field(label_text, w)
        return w

    def add_check(self, text: str, value: bool = False, enabled: bool = True) -> QCheckBox:
        cb = QCheckBox(T(text), self)
        cb.setChecked(value)
        cb.setEnabled(enabled)
        self.body.addWidget(cb)
        return cb

    def add_combo(self, label_text: str, items: list[tuple[str, str]], value: str) -> QComboBox:
        cb = QComboBox(self)
        for val, text in items:
            cb.addItem(T(text), val)
        idx = cb.findData(value)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        self.add_field(label_text, cb)
        return cb

    def add_action(self, text: str, style: str = "", on_click: Callable[[], bool | None] | None = None,
                   icon_name: str | None = None) -> QPushButton:
        obj = "primary" if style == "Primary" else ("dangerFill" if style == "DangerFill" else "")
        b = btn(text, icon_name, obj, None, None, self)
        b.setMinimumWidth(76)
        self.actions.addWidget(b)

        def clicked():
            close = True if on_click is None else on_click()
            if close:
                self.accept()

        b.clicked.connect(clicked)
        self._buttons.append((b, clicked))
        return b

    def add_action_async(self, text: str, style: str, fn, icon_name: str | None = None) -> QPushButton:
        obj = "primary" if style == "Primary" else ""
        b = btn(text, icon_name, obj, None, None, self)
        b.setMinimumWidth(76)

        def clicked():
            import threading

            b.setEnabled(False)

            def work():
                import traceback

                try:
                    close = fn()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    close = False
                def done():
                    b.setEnabled(True)
                    if close:
                        self.accept()

                post = getattr(self, "_post", None)
                if post:
                    post(done)
                else:
                    QTimer.singleShot(0, done)

            threading.Thread(target=work, daemon=True).start()

        b.clicked.connect(clicked)
        return b

    def add_widget(self, w: QWidget) -> None:
        self.body.addWidget(w)

    def add_stretch(self) -> None:
        self.body.addStretch(1)

    def show_results(self, task) -> None:  # hook set by MainWindow
        parent = self.parent()
        if parent is not None and hasattr(parent, "show_task_results"):
            parent.show_task_results(task)


def make_menu(parent, items: list[tuple | None], target_widget: QWidget | None = None) -> QMenu:
    """items: (label, icon_name, callback, [danger]) or None (separator)."""
    menu = QMenu(parent)
    for it in items:
        if it is None:
            menu.addSeparator()
            continue
        text = it[0]
        ic = it[1] if len(it) > 1 else ""
        cb = it[2] if len(it) > 2 else None
        danger = it[3] if len(it) > 3 else False
        act = menu.addAction((icon(ic) + " " if ic else "") + T(text))
        if danger:
            act.setProperty("danger", True)
        if cb:
            act.triggered.connect(lambda checked=False, f=cb: f())
    return menu


def show_menu(menu: QMenu, global_pos: QPoint | None = None) -> None:
    if global_pos is not None:
        menu.exec(global_pos)
    else:
        menu.exec()
