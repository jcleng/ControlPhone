"""Start-up mode chooser: control all phones (grid) or show only one phone (pick from the list)."""
from __future__ import annotations

import threading
from typing import Callable

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import adb
from .i18n import T
from .ui.widgets import btn, icon, label


class ModeWindow(QDialog):
    """single_addr: None = all phones; otherwise the chosen adb address (serial / ip:port)."""

    def __init__(self, store=None, start_with_list: bool = False, parent=None):
        super().__init__(parent)
        self._store_obj = store
        self.setWindowTitle("ControlPhone")
        self.resize(760, 560)
        self.single_addr: str | None = None
        self.chosen = False
        self._tracker: adb.TrackDevices | None = None
        self._devices: list[dict] = []
        self._models: dict[str, str] = {}
        self._usb_serials: dict[str, str] = {}
        self._tracking = False
        self._closed = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.root_lay = root
        if start_with_list:
            QTimer.singleShot(0, self._show_list)
        else:
            self._show_choices()

    # ---------- page 1 ----------
    def _clear(self):
        while self.root_lay.count():
            it = self.root_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def _show_choices(self):
        self._clear()
        page = QWidget()
        outer = QVBoxLayout()
        page.setLayout(outer)
        outer.setAlignment(Qt.AlignCenter)
        outer.setSpacing(6)
        title = QLabel("ControlPhone")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 24px; font-weight: 700;")
        sub = QLabel(T("Chọn cách làm việc"))
        sub.setObjectName("muted")
        sub.setAlignment(Qt.AlignCenter)
        outer.addWidget(title)
        outer.addWidget(sub)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._card(
            icon("grid"), T("Điều khiển tất cả máy"),
            T("Kết nối cả dàn điện thoại, xem lưới, điều khiển đồng bộ nhiều máy cùng lúc."),
            lambda: self._finish(None),
        ))
        row.addWidget(self._card(
            icon("phone"), T("Chỉ hiển thị 1 điện thoại"),
            T("Chọn 1 máy trong danh sách — chỉ kết nối máy đó, hiện 1 màn hình lớn, mượt nhất."),
            self._show_list,
        ))
        outer.addSpacing(14)
        outer.addLayout(row)
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.addWidget(page)
        self.root_lay.addWidget(holder)

    def _card(self, ic_text: str, title: str, text: str, click: Callable) -> QPushButton:
        b = QPushButton()
        b.setMinimumWidth(300)
        b.setMinimumHeight(170)
        b.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(b)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(8)
        ic = QLabel(ic_text)
        ic.setStyleSheet("font-size: 30px;")
        tl = QLabel(title)
        tl.setStyleSheet("font-size: 17px; font-weight: 600;")
        tx = QLabel(text)
        tx.setWordWrap(True)
        tx.setObjectName("muted")
        ti = QLabel(text)
        ti.setWordWrap(True)
        lay.addWidget(ic)
        lay.addWidget(tl)
        lay.addWidget(ti)
        lay.addStretch(1)
        b.clicked.connect(click)
        return b

    # ---------- page 2: pick a phone ----------
    def _show_list(self):
        self._clear()
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 16)
        head = QHBoxLayout()
        back = btn("Quay lại", "back", "", self._show_choices)
        all_btn = btn("Điều khiển tất cả máy", "grid", "", lambda: self._finish(None))
        head.addWidget(back)
        title = QLabel(T("Chọn điện thoại muốn hiển thị"))
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        head.addWidget(title, 1, Qt.AlignCenter)
        head.addWidget(all_btn)
        lay.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText(T("Tìm số, tên, model, serial…"))
        self.search.textChanged.connect(self._render_list)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setSpacing(4)
        self.list.setStyleSheet("QListWidget { background: transparent; border: none; }")
        self.list.itemClicked.connect(self._item_clicked)
        lay.addWidget(self.list, 1)
        self.root_lay.addWidget(page)
        self._start_tracking()
        self.search.setFocus()

    def _start_tracking(self):
        if self._tracking:
            return
        self._tracking = True

        def boot():
            adb.start_server()
            if self._closed:
                return
            self._tracker = adb.TrackDevices(self._on_track, None)
            self._tracker.start()

        threading.Thread(target=boot, daemon=True).start()

    def _on_track(self, lst: list[dict]):
        self._devices = lst
        for d in lst:
            a = d.get("addr") or d["serial"]
            if d["state"] == "device" and a not in self._models:
                self._fetch_model(a)
        QTimer.singleShot(0, self._render_list)

    def _fetch_model(self, addr: str):
        self._models[addr] = ""

        def work():
            net = adb.is_wifi_serial(addr)
            cmd = "getprop ro.product.model"
            if net:
                cmd += "; echo \"USBSN=$(su -c 'cat /config/usb_gadget/*/strings/0x409/serialnumber /sys/class/android_usb/android0/iSerial' 2>/dev/null | head -n1)\""
            m, sn = "", ""
            try:
                out = adb.shell(addr, cmd, 10.0)
                for line in out.splitlines():
                    s = line.strip()
                    if s.startswith("USBSN="):
                        sn = s[6:]
                    elif not m:
                        m = s
            except Exception:  # noqa: BLE001
                pass
            if sn and len(sn) >= 6:
                self._usb_serials[addr] = sn
            self._models[addr] = m
            QTimer.singleShot(0, self._render_list)

        threading.Thread(target=work, daemon=True).start()

    def _meta_of(self, addr: str) -> dict | None:
        store = self._store()
        all_meta = store.state["devices"]
        if not adb.is_wifi_serial(addr):
            serial = adb.parse_addr(addr)[0]
            if serial in all_meta:
                return all_meta[serial]
            for k, v in all_meta.items():
                if k.startswith(serial + "#"):
                    return v
            return None
        sn = self._usb_serials.get(addr)
        if sn:
            if sn in all_meta:
                return all_meta[sn]
            for k, v in all_meta.items():
                if k.startswith(sn + "#"):
                    return v
        hits = [m for m in all_meta.values() if isinstance(m, dict) and m.get("wifi") == addr]
        return hits[0] if len(hits) == 1 else None

    def _store(self):
        if self._store_obj is None:
            from .store import Store

            self._store_obj = Store()
        return self._store_obj

    def _render_list(self):
        if not hasattr(self, "list"):
            return
        q = self.search.text().strip().lower()
        last = self._store().ui.get("lastSingle", "")
        rows = []
        for d in self._devices:
            addr = d.get("addr") or d["serial"]
            meta = self._meta_of(addr) or {}
            num = meta.get("num", 0) or 0
            lbl = meta.get("label", "") or ""
            model = self._models.get(addr, "")
            hay = f"#{num} h{num} {lbl} {model} {addr} {self._usb_serials.get(addr, '')}".lower()
            if q and q not in hay:
                continue
            rows.append((addr, num, lbl, model))
        rows.sort(key=lambda r: (0 if r[0] == last else 1, r[1] if r[1] > 0 else 10**9, r[0]))
        self.list.clear()
        if not self._devices or not rows:
            it = QListWidgetItem(T("Không có máy nào khớp.") if self._devices else T("Đang tìm điện thoại… (cắm USB và bật Gỡ lỗi USB)"))
            it.setFlags(Qt.NoItemFlags)
            self.list.addItem(it)
            return
        for addr, num, lbl, model in rows:
            d = next((x for x in self._devices if (x.get("addr") or x["serial"]) == addr), None)
            state = d["state"] if d else ""
            ready = state == "device"
            last_here = addr == last
            text = f"#{num:02d}  {lbl or model or addr}   ·  {addr}"
            extra = []
            if lbl and model:
                extra.append(model)
            if state != "device":
                extra.append(state)
            else:
                extra.append("WiFi" if adb.is_wifi_serial(addr) else "USB")
            if self._usb_serials.get(addr):
                extra.append("SN " + self._usb_serials[addr])
            if last_here:
                extra.append(T("dùng lần trước"))
            it = QListWidgetItem(text + "\n" + "  ·  ".join(extra))
            it.setData(Qt.UserRole, addr if ready else "")
            if not ready:
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            it.setSizeHint(QSize(0, 48))
            self.list.addItem(it)

    def _item_clicked(self, it: QListWidgetItem):
        addr = it.data(Qt.UserRole)
        if addr:
            self._finish(addr)

    def _finish(self, single: str | None):
        self.single_addr = single
        self.chosen = True
        if single:
            try:
                store = self._store()
                store.ui["lastSingle"] = single
                store.save_ui()
                store.flush_ui()
            except Exception:  # noqa: BLE001
                pass
        self.accept()

    def closeEvent(self, e):
        self._closed = True
        if self._tracker:
            self._tracker.stop()
        super().closeEvent(e)

    def done(self, r: int):
        self._closed = True
        if self._tracker:
            self._tracker.stop()
        super().done(r)
