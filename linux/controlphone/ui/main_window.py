"""Main window assembly: top bar, sidebar, action bar, grid, viewer, toasts, input handling."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, adb
from ..actions import Actions
from ..bridge import Bridge
from ..devices import DeviceManager, PhoneDevice
from ..i18n import LANGS, T, i18n
from ..store import Store
from . import theme
from .dialogs import DialogsMixin
from .tile import PhoneTile
from .viewer import ViewerPane
from .widgets import Dlg, FlowLayout, ToastHost, btn, compact, confirm, icon, icon_btn, label, make_menu, sep_v, show_menu


class MarqueeLayer(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.rect: QRect | None = None
        self.hide()

    def paintEvent(self, ev):
        if not self.rect:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(theme.color("Accent")), 1))
        p.setBrush(QColor(79, 124, 255, 50))
        p.drawRoundedRect(self.rect, 3, 3)
        p.end()


class MainWindow(QWidget, DialogsMixin):
    def __init__(self, store: Store | None = None, manager: DeviceManager | None = None,
                 actions: Actions | None = None, bridge: Bridge | None = None, single: str | None = None):
        super().__init__()
        self.store = store or Store()
        self.bridge = bridge or Bridge()
        self.single = single
        self._fake_mode = manager is not None
        self.manager = manager or DeviceManager(self.store, self.bridge, log=self._on_log, clipboard=self._on_phone_clipboard)
        if single is not None:
            self.manager.single_addr = single
        self.actions = actions or Actions(self.manager, self.bridge, self.store)
        self.selected: set[str] = set(self.store.ui.get("selected") or [])
        self.filter = self.store.ui.get("filter", "all")
        self.search = ""
        self.sort = self.store.ui.get("sort", "num")
        self.sync_off = bool(self.store.ui.get("syncOff"))
        self.hide_offline = bool(self.store.ui.get("hideOffline"))
        self.tiles: dict[str, PhoneTile] = {}
        self.visible_ids: list[str] = []
        self.last_clicked_id: str | None = None
        self._last_plain_click: tuple[str, set[str], float] | None = None
        self.hover_dev: PhoneDevice | None = None
        self._drag: dict | None = None
        self._touch: dict | None = None
        self._text_buf = ""
        self._text_targets: list[PhoneDevice] | None = None
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.setInterval(25)
        self._text_timer.timeout.connect(self.flush_text)
        self._focus_mode = False
        self._sidebar_visible = bool(self.store.ui.get("sidebar", True))
        self._live_on = True
        self._last_bytes = 0
        self._stats_clock = time.monotonic()
        self._render_next = 0
        self._last_sel_col: str | None = None
        self._closing = False

        self.setWindowTitle("ControlPhone")
        self.resize(1500, 920)
        self.setMinimumSize(900, 560)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_InputMethodEnabled, True)

        self._build_ui()
        self._apply_mode_ui()
        self._wire_signals()
        self.apply_theme_from_store()
        self._apply_tile_width(self.store.ui.get("tileW", 180.0), save=False)
        self._update_sync_ui()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(60)
        self._refresh_timer.timeout.connect(self.render_all)
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(2000)
        self._stats_timer.timeout.connect(self.update_bandwidth)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(500)
        self._tick_timer.timeout.connect(self._tick)
        self._frame_timer = QTimer(self)
        self._frame_timer.setInterval(60)
        self._frame_timer.timeout.connect(self._on_frames)

        self.render_all()

    # ================= UI construction =================
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- top bar ----
        top = QWidget()
        top.setObjectName("topbar")
        top.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        tl = QHBoxLayout(top)
        tl.setContentsMargins(8, 6, 8, 6)
        tl.setSpacing(6)
        self.btn_sidebar = icon_btn("sidebar", "Ẩn/hiện thanh bên", "iconghost", self.toggle_sidebar)
        tl.addWidget(self.btn_sidebar)
        logo = QLabel(icon("phone"))
        logo.setAlignment(Qt.AlignCenter)
        logo.setFixedSize(24, 24)
        logo.setStyleSheet(f"background: {theme.color('Accent')}; color: #FFFFFF; border-radius: 6px;")
        tl.addWidget(logo)
        brand = QLabel("ControlPhone")
        brand.setObjectName("brand")
        tl.addWidget(brand)

        pill1 = QWidget()
        pill1.setObjectName("pill")
        p1l = QHBoxLayout(pill1)
        p1l.setContentsMargins(9, 3, 9, 3)
        p1l.setSpacing(4)
        dot = QLabel("●")
        dot.setObjectName("ok")
        self.stat_online = QLabel("0")
        self.stat_online.setStyleSheet("font-weight: 700;")
        self.stat_total = QLabel("/0 online")
        self.stat_total.setObjectName("muted")
        p1l.addWidget(dot)
        p1l.addWidget(self.stat_online)
        p1l.addWidget(self.stat_total)
        pill1.setToolTip(T("Máy đang hoạt động / tổng"))
        tl.addWidget(pill1)

        self.stat_sel = QLabel(T("0 đã chọn"))
        self.stat_sel.setObjectName("pill")
        self.stat_sel.setFixedHeight(24)
        self.stat_sel.setToolTip(T("Số máy đang chọn"))
        tl.addWidget(self.stat_sel)

        self.stat_bw = QLabel("0 kbps")
        self.stat_bw.setObjectName("pill")
        self.stat_bw.setToolTip(T("Tổng băng thông video từ tất cả điện thoại"))
        tl.addWidget(self.stat_bw)

        # sync toggle
        self.btn_sync = QPushButton()
        self.btn_sync.setObjectName("syncBtn")
        sl = QHBoxLayout(self.btn_sync)
        sl.setContentsMargins(8, 2, 8, 2)
        sl.setSpacing(6)
        self.sync_sw = QLabel()
        self.sync_sw.setFixedSize(26, 14)
        self.sync_label = QLabel(T("Đồng bộ"))
        sl.addWidget(self.sync_sw)
        sl.addWidget(self.sync_label)
        self.btn_sync.clicked.connect(lambda: self.set_sync_off(not self.sync_off))
        tl.addWidget(self.btn_sync)

        self.btn_solo = btn("", "eye", "primary", lambda: self.set_solo(None))
        self.btn_solo.hide()
        tl.addWidget(self.btn_solo)

        # another adb server is holding phones: report via a button (no modal dialog mid-work)
        self.btn_other_adb = btn("", "warn", "topbtnGhost", self._release_other_adb)
        self.btn_other_adb.hide()
        tl.addWidget(self.btn_other_adb)
        self._other_adb: list[dict] = []
        self._other_adb_busy = False
        # mode switch buttons (all / single phone)
        self.btn_single_mode = btn("Chỉ 1 máy", "phone", "topbtnGhost", lambda: self._switch_mode("pick"),
                                   "Chỉ kết nối và hiển thị 1 điện thoại (mượt nhất)")
        tl.addWidget(self.btn_single_mode)
        self.btn_pick_phone = btn("Chọn máy khác", "phone", "topbtnGhost", lambda: self._switch_mode("pick"),
                                  "Chọn điện thoại khác để hiển thị")
        self.btn_pick_phone.hide()
        tl.addWidget(self.btn_pick_phone)
        self.btn_all_mode = btn("Điều khiển tất cả", "grid", "primary", lambda: self._switch_mode("all"),
                                "Kết nối và điều khiển cả dàn điện thoại")
        self.btn_all_mode.hide()
        tl.addWidget(self.btn_all_mode)
        for w in (self.btn_other_adb, self.btn_single_mode, self.btn_pick_phone, self.btn_all_mode):
            w.setObjectName("topbtnGhost" if w is not self.btn_all_mode else "primary")
            w.setStyleSheet("padding: 3px 6px; min-height: 22px; font-size: 11.5px;")

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tl.addWidget(spacer)

        # right side
        self.btn_live = btn("Đang xem", "eye", "topbtnGhost", lambda: self.set_live(not self._live_on),
                            "Tạm dừng/tiếp tục hiển thị TẤT CẢ máy trên máy tính. Muốn tạm dừng riêng 1 máy hoặc 1 nhóm: chuột phải vào máy → Tạm dừng xem")
        tl.addWidget(self.btn_live)
        size_box = QWidget()
        sbl = QHBoxLayout(size_box)
        sbl.setContentsMargins(2, 0, 2, 0)
        sbl.setSpacing(6)
        sb_ic = QLabel(icon("grid"))
        sb_ic.setObjectName("muted")
        self.size_slider = QSlider(Qt.Horizontal)
        self.size_slider.setRange(110, 520)
        self.size_slider.setValue(int(self.store.ui.get("tileW", 180)))
        self.size_slider.setFixedWidth(110)
        self.size_slider.valueChanged.connect(lambda v: self._apply_tile_width(v))
        sbl.addWidget(sb_ic)
        sbl.addWidget(self.size_slider)
        size_box.setToolTip(T("Kích thước ô"))
        tl.addWidget(size_box)
        self.btn_fit = icon_btn("fit", "Vừa khít màn hình", "iconghost", self.fit_tiles)
        tl.addWidget(self.btn_fit)
        self.btn_hide_off = btn("Ẩn máy mất kết nối", "plug", "topbtnGhost", lambda: self.set_hide_offline(not self.hide_offline),
                                "Chỉ hiển thị máy đang kết nối: ẩn các máy mất kết nối khỏi lưới (máy kết nối lại sẽ tự hiện). Bấm lại để hiện tất cả.")
        tl.addWidget(self.btn_hide_off)
        self.sort_sel = QComboBox()
        self.sort_sel.setFixedWidth(132)
        for val, text in [("num", "Theo số thứ tự"), ("name", "Theo tên"), ("status", "Theo trạng thái"), ("battery", "Theo pin")]:
            self.sort_sel.addItem(T(text), val)
        idx = self.sort_sel.findData(self.sort)
        if idx >= 0:
            self.sort_sel.setCurrentIndex(idx)
        self.sort_sel.currentIndexChanged.connect(self._on_sort_changed)
        self.sort_sel.setToolTip(T("Sắp xếp"))
        tl.addWidget(self.sort_sel)
        self.lang_sel = QComboBox()
        self.lang_sel.setFixedWidth(104)
        self.lang_sel.setToolTip(T("Ngôn ngữ / Language"))
        for code, name in LANGS:
            self.lang_sel.addItem(name, code)
        idx = self.lang_sel.findData(i18n.lang)
        if idx >= 0:
            self.lang_sel.setCurrentIndex(idx)
        self.lang_sel.currentIndexChanged.connect(self._on_lang_changed)
        tl.addWidget(self.lang_sel)
        self.btn_donate = icon_btn("heart", "Ủng hộ tác giả", "iconghost", self.dlg_donate)
        tl.addWidget(self.btn_donate)
        self.btn_theme = icon_btn("sun", "Sáng/Tối", "iconghost", self.toggle_theme)
        tl.addWidget(self.btn_theme)
        self.btn_settings = icon_btn("settings", "Cài đặt", "iconghost", self.dlg_settings)
        tl.addWidget(self.btn_settings)

        # Hide less important topbar widgets on narrow windows
        self._topbar_extra = [self.btn_live, size_box, self.btn_hide_off]
        self._topbar_more = [self.sort_sel, self.lang_sel, self.btn_donate]

        root.addWidget(top)

        # ---- body ----
        body = QWidget()
        self.body = body
        self.body_lay = bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        root.addWidget(body, 1)

        # sidebar
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(258)
        sb_outer = QVBoxLayout(self.sidebar)
        sb_outer.setContentsMargins(10, 10, 10, 8)
        sb_outer.setSpacing(8)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText(T("Tìm số, tên, IP, serial…"))
        self.search_box.textChanged.connect(self._on_search)
        sb_outer.addWidget(self.search_box)
        self.side_scroll = QScrollArea()
        self.side_scroll.setWidgetResizable(True)
        self.side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side_content = QWidget()
        self.side_lay = QVBoxLayout(side_content)
        self.side_lay.setContentsMargins(0, 0, 0, 0)
        self.side_lay.setSpacing(4)
        self.side_scroll.setWidget(side_content)
        sb_outer.addWidget(self.side_scroll, 1)

        self.side_lay.addWidget(label("Bộ lọc", "muted"))
        self.filters_box = QWidget()
        self.filters_lay = QVBoxLayout(self.filters_box)
        self.filters_lay.setContentsMargins(0, 0, 0, 0)
        self.filters_lay.setSpacing(2)
        self.side_lay.addWidget(self.filters_box)

        groups_head = QWidget()
        ghl = QHBoxLayout(groups_head)
        ghl.setContentsMargins(4, 4, 0, 0)
        ghl.addWidget(label("Nhóm", "muted"))
        ghl.addStretch(1)
        bng = icon_btn("plus", "Tạo nhóm", "iconghost", self.new_group)
        bng.setFixedSize(24, 22)
        ghl.addWidget(bng)
        self.side_lay.addWidget(groups_head)
        self.groups_box = QWidget()
        self.groups_lay = QVBoxLayout(self.groups_box)
        self.groups_lay.setContentsMargins(0, 0, 0, 0)
        self.groups_lay.setSpacing(2)
        self.side_lay.addWidget(self.groups_box)

        self.side_lay.addWidget(label("Kết nối", "muted"))
        conn_row = QWidget()
        crl = QHBoxLayout(conn_row)
        crl.setContentsMargins(0, 0, 0, 0)
        crl.setSpacing(6)
        self.conn_addr = QLineEdit()
        self.conn_addr.setPlaceholderText("192.168.1.10:5555")
        self.conn_addr.returnPressed.connect(self.connect_addr)
        conn_go = btn("", "wifi", "primary", self.connect_addr, "Kết nối qua WiFi")
        conn_go.setFixedSize(36, 30)
        crl.addWidget(self.conn_addr, 1)
        crl.addWidget(conn_go)
        self.side_lay.addWidget(conn_row)
        for text, ic, cb in [
            ("USB → WiFi (máy đã chọn)", "wifi", lambda: self.to_wifi(self.sel_ids())),
            ("Quét mạng LAN", "scan", self.dlg_scan),
            ("Ghép nối mã (Android 11+)", "key", self.dlg_pair),
            ("Chế độ OTG (scrcpy)", "usb", self.dlg_otg),
            ("Khởi động lại ADB", "refresh", self._adb_restart),
            ("Chẩn đoán kết nối", "info", self.dlg_diag),
            ("Xoá máy mất kết nối", "eraser", lambda: (self.manager.remove_offline(), self.toast("Đã xoá các máy mất kết nối khỏi danh sách"))),
        ]:
            b = btn(text, ic, "", cb)
            b.setStyleSheet("text-align: left; padding: 3px 8px;")
            self.side_lay.addWidget(b)
        self.side_lay.addStretch(1)
        self.side_foot = QLabel("")
        self.side_foot.setObjectName("muted")
        self.side_foot.setWordWrap(True)
        self.side_foot.setStyleSheet("font-size: 11px;")
        sb_outer.addWidget(self.side_foot)
        bl.addWidget(self.sidebar)
        self.sidebar.setVisible(self._sidebar_visible)

        # main column
        self.main_col = QWidget()
        ml = QVBoxLayout(self.main_col)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        bl.addWidget(self.main_col, 1)

        # action bar (horizontal scroll when narrow)
        self.action_bar = ab = QWidget()
        abl = QHBoxLayout(ab)
        abl.setContentsMargins(8, 5, 8, 5)
        abl.setSpacing(3)
        self.ab_count = QLabel(T("Áp dụng cho 0 máy:"))
        self.ab_count.setObjectName("muted")
        self.ab_count.setMinimumWidth(70)
        abl.addWidget(self.ab_count)
        abl.setSpacing(3)

        def icon_act(ic, tip, cb):
            b = icon_btn(ic, tip, "icon", cb)
            b.setFixedSize(30, 26)
            abl.addWidget(b)

        icon_act("checksq", "Chọn tất cả (Ctrl+A)", lambda: self.select_where(self.match_filter))
        icon_act("square", "Bỏ chọn (Esc)", self.clear_selection)
        icon_act("invert", "Đảo chọn", self.invert_selection)
        abl.addWidget(sep_v())
        for act_name, ic, tip in [
            ("back", "back", "Quay lại"), ("home", "home", "Màn hình chính"), ("recents", "recents", "Đa nhiệm"),
            ("power", "power", "Nút nguồn"), ("voldown", "voldown", "Giảm âm lượng"), ("volup", "volup", "Tăng âm lượng"),
            ("unlock", "unlock", "Bật màn hình + vuốt mở khoá"),
            ("screenoff", "screenoff", "Tắt màn hình thật (vẫn xem được, tiết kiệm pin)"),
            ("screenon", "sun", "Bật lại màn hình thật"),
        ]:
            icon_act(ic, tip, lambda a=act_name: self.phone_act(self.sel_online(), a))
        abl.addWidget(sep_v())
        for text, ic, tip, cb in [
            ("Văn bản", "type", "Gửi văn bản (hỗ trợ tiếng Việt)", self.dlg_text),
            ("Dán", "clipboard", "Dán clipboard máy tính vào tất cả máy đang chọn (Ctrl+V)", self.paste_action),
            ("Ứng dụng", "apps", "Mở / dừng / gỡ ứng dụng", self.action_apps),
            ("Cài APK", "package", "Cài APK (hoặc kéo thả file .apk vào cửa sổ)", lambda: self.pick_apks(None)),
            ("Gửi tệp", "upload", "Gửi tệp vào điện thoại", lambda: self.dlg_push(None, None)),
            ("URL", "link", "Mở đường dẫn", self.dlg_url),
            ("Shell", "terminal", "Chạy lệnh ADB shell", lambda: self.dlg_shell(None)),
            ("Chụp", "camera", "Chụp màn hình các máy đã chọn", lambda: self.batch("screenshot", self.sel_ids(), None, "Chụp màn hình")),
        ]:
            b = btn(text, ic, "", cb, tip)
            b.setStyleSheet("padding: 2px 6px; font-size: 11.5px;")
            abl.addWidget(b)
        self.btn_more = icon_btn("more", "Thêm", "icon")
        self.btn_more.clicked.connect(self._show_more_menu)
        abl.addWidget(self.btn_more)
        abl.addStretch(1)
        ab_scroll = QScrollArea()
        ab_scroll.setWidgetResizable(True)
        ab_scroll.setFrameShape(QFrame.NoFrame)
        ab_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        ab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        ab_scroll.setWidget(ab)
        ab_scroll.setFixedHeight(42)
        ml.addWidget(ab_scroll)

        # grid scroll + empty state overlay
        self.grid_scroll = QScrollArea()
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_wrap = QWidget()
        self.grid_layout = FlowLayout(self.grid_wrap, 10, 10)
        self.grid_scroll.setWidget(self.grid_wrap)
        self.grid_area = QWidget()
        ga = QVBoxLayout(self.grid_area)
        ga.setContentsMargins(0, 0, 0, 0)
        ga.addWidget(self.grid_scroll)
        self.empty = QWidget(self.grid_area)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        el = QVBoxLayout(self.empty)
        el.setAlignment(Qt.AlignCenter)
        self.empty_icon = QLabel("📱")
        self.empty_icon.setAlignment(Qt.AlignCenter)
        self.empty_icon.setStyleSheet(f"font-size: 42px; color: {theme.color('Muted')};")
        self.empty_title = QLabel("")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.empty_text = QLabel("")
        self.empty_text.setObjectName("muted")
        self.empty_text.setAlignment(Qt.AlignCenter)
        self.empty_text.setWordWrap(True)
        el.addWidget(self.empty_icon)
        el.addWidget(self.empty_title)
        el.addWidget(self.empty_text)
        self.marquee = MarqueeLayer(self.grid_area)
        self.marquee.raise_()
        ml.addWidget(self.grid_area, 1)

        # viewer pane lives in body alongside sidebar, hidden until opened
        self.viewer = ViewerPane(self)
        self.viewer.hide()
        self.viewer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # toast/task host overlay
        self.toast_host = ToastHost(self)
        self.toast_host.setFixedWidth(350)
        self.toast_host.setGeometry(1150, 0, 350, 920)
        self.toast_host.show()
        self.toast_host.raise_()

    def _apply_mode_ui(self):
        one = self.single is not None
        self.btn_single_mode.setVisible(not one)
        self.btn_pick_phone.setVisible(one)
        self.btn_all_mode.setVisible(one)
        if not one:
            return
        self.setWindowTitle("ControlPhone — " + T("Chỉ hiển thị 1 điện thoại"))
        for w in (self.btn_sidebar, self.sidebar, self.btn_sync, self.btn_solo, self.sort_sel,
                  self.btn_hide_off, self.btn_fit, self.btn_live, self._topbar_extra[1] if self._topbar_extra else None,
                  self.btn_other_adb, self.btn_single_mode):
            if w is not None:
                w.setVisible(False)
        self.stat_sel.hide()
        self._attach_viewer(True)
        self.viewer.device_id = None
        self.viewer.screen.clear_image()
        self.viewer.title.setText(T("Đang kết nối…"))
        self.viewer.sub.setText(self.single or "")
        self.viewer.screen.set_overlay_text(T("Đang chờ điện thoại… (cắm USB và bật Gỡ lỗi USB)"))

    def _switch_mode(self, mode: str):
        import subprocess
        import sys

        from .. import __version__

        cmd = [sys.executable, "-m", "controlphone", "--mode", mode, "--data-dir", str(self.store.data_dir)]
        env = dict(os.environ)
        if self.store.ui.get("lang"):
            cmd += ["--lang", str(self.store.ui["lang"])]
        try:
            subprocess.Popen(cmd, env=env, start_new_session=True)
        except OSError as e:
            self.toast(str(e), "err")
            return
        self.close()

    def _check_other_adb(self):
        if self._other_adb_busy or not self.isVisible() or self._fake_mode:
            return
        self._other_adb_busy = True

        def work():
            try:
                found = adb.find_other_servers()
            except Exception:  # noqa: BLE001
                found = []

            def done():
                self._other_adb_busy = False
                self._other_adb = found
                n = sum(len(o["serials"]) for o in found)
                self.btn_other_adb.setText(icon("warn") + " " + T("{0} máy bị chương trình khác giữ — Giải phóng", n))
                self.btn_other_adb.setVisible(n > 0 and self.single is None)

            self._post(done)

        threading.Thread(target=work, name="other-adb", daemon=True).start()

    def _release_other_adb(self):
        for o in list(self._other_adb):
            import time as _time

            started = _time.strftime("%H:%M %d/%m", _time.localtime(o.get("started") or 0))
            msg = (
                T("Có {0} máy đang bị một adb server khác giữ (cổng {1}, mở lúc {2}). Mỗi máy chỉ kết nối được với 1 adb server nên ControlPhone không thấy các máy này.",
                  len(o["serials"]), o["port"], started)
                + "\n\n"
                + T("Giải phóng để ControlPhone nhận đủ máy? Chương trình đang dùng adb server đó (nếu có) sẽ mất kết nối tới các máy này.")
            )
            if not confirm(self, T("Có máy bị chương trình khác giữ"), msg, T("Giải phóng")):
                continue
            ok = adb.kill_server_on_port(o["port"])
            self.toast(
                T("Đã giải phóng {0} máy — ControlPhone sẽ nhận trong vài giây", len(o["serials"])) if ok
                else T("Không tắt được adb server ở cổng {0}", o["port"]),
                "ok" if ok else "err", 6000,
            )
        self._check_other_adb()

    def _wire_signals(self):
        self.bridge.devicesChanged.connect(self._schedule_refresh)
        self.bridge.log.connect(lambda lvl, m: self.toast(m, "err" if lvl in ("err", "error") else ""))
        self.bridge.clipboard.connect(self._on_phone_clipboard)
        self.bridge.taskUpdated.connect(self._on_task)
        self.bridge.toast.connect(lambda m, k, ms: self.toast(m, k, ms))
        self.bridge.callMain.connect(lambda fn: fn())

    def _post(self, fn):
        self.bridge.callMain.emit(fn)

    # ================= events =================
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.marquee.setGeometry(self.grid_area.rect())
        self.empty.setGeometry(self.grid_area.rect())
        self.toast_host.setGeometry(self.width() - 354, 0, 350, self.height() - 4)
        self.toast_host.relayout_toasts()
        # collapse some top bar widgets when narrow
        narrow = self.width() < 1340
        for w in self._topbar_extra:
            w.setVisible(not narrow)
        for w in getattr(self, "_topbar_more", []):
            w.setVisible(self.width() >= 1140)
        if self.single is None:
            self.btn_single_mode.setVisible(self.width() >= 1380)
        if hasattr(self, "viewer"):
            self.viewer.layout_viewer()
        if self.isVisible():
            self._update_visibility()

    def eventFilter(self, obj, ev):
        if obj is self.grid_scroll.viewport() and ev.type() == QEvent.Resize:
            self.marquee.setGeometry(self.grid_area.rect())
            self.empty.setGeometry(self.grid_area.rect())
        return super().eventFilter(obj, ev)

    def showEvent(self, e):
        super().showEvent(e)
        self._stats_timer.start()
        self._tick_timer.start()
        self._frame_timer.start()
        if not self._fake_mode:
            if not getattr(self, "_manager_started", False):
                self._manager_started = True
                self.manager.start()
            if not hasattr(self, "_other_adb_timer"):
                self._other_adb_timer = QTimer(self)
                self._other_adb_timer.setInterval(20000)
                self._other_adb_timer.timeout.connect(self._check_other_adb)
                self._other_adb_timer.start()
            QTimer.singleShot(6000, self._check_other_adb)
        QTimer.singleShot(0, self._update_visibility)

    def closeEvent(self, e):
        if self._closing:
            e.accept()
            return
        self._closing = True
        self._stats_timer.stop()
        self._tick_timer.stop()
        self._frame_timer.stop()
        if not self._fake_mode:
            if self.viewer.device_id:
                vd = self.manager.get(self.viewer.device_id)
                if vd:
                    self.manager.release_hq(vd)
            self.manager.stop()
            self.store.ui["selected"] = list(self.selected)
            self.store.ui["tileW"] = self.tile_width()
            self.store.flush_ui()
            self.store.flush()
            if self.store.settings.get("killAdbOnExit"):
                def kill():
                    time.sleep(1.5)
                    if not self.actions.scrcpy_children:
                        try:
                            adb.stop_server_if_unused()
                        except Exception:  # noqa: BLE001
                            pass

                import threading
                threading.Thread(target=kill, daemon=True).start()
        e.accept()
        app = QApplication.instance()
        if app:
            app.quit()

    # ================= timers =================
    def _tick(self):
        self._update_visibility()
        self.manager.watch_tick()

    def _on_frames(self):
        if self.viewer.device_id:
            self.viewer.update_frame()
        if self._focus_mode:
            return
        tiles = [self.tiles[i] for i in self.visible_ids if i in self.tiles]
        if not tiles:
            return
        start = time.monotonic()
        if self._render_next >= len(tiles):
            self._render_next = 0
        for k in range(len(tiles)):
            idx = (self._render_next + k) % len(tiles)
            tiles[idx].update_frame()
            if (k & 7) == 7 and (time.monotonic() - start) > 0.010:
                self._render_next = (idx + 1) % len(tiles)
                return
        self._render_next = 0

    def update_bandwidth(self):
        total = 0
        for d in self.manager.list():
            if d.thumb:
                total += d.thumb.bytes_received
            if d.hq:
                total += d.hq.bytes_received
        sec = max(0.001, time.monotonic() - self._stats_clock)
        self._stats_clock = time.monotonic()
        kbps = max(0.0, (total - self._last_bytes) * 8 / sec / 1000)
        self._last_bytes = total
        self.stat_bw.setText(f"{kbps / 1000:.1f} Mbps" if kbps >= 1000 else f"{kbps:.0f} kbps")
        self._render_stats()

    def _update_visibility(self):
        if self._focus_mode or not self.isVisible() or self.isMinimized():
            for d in self.manager.list():
                self.manager.set_visible(d, False)
            return
        vp = self.grid_scroll.viewport().rect().adjusted(0, -150, 0, 150)
        shown = set()
        for hw_id in self.visible_ids:
            tile = self.tiles.get(hw_id)
            if not tile or not tile.isVisible():
                continue
            top_left = tile.mapTo(self.grid_scroll.viewport(), QPoint(0, 0))
            if QRect(top_left, tile.size()).intersects(vp):
                shown.add(hw_id)
        for d in self.manager.list():
            self.manager.set_visible(d, d.id in shown)

    # ================= log / toasts / tasks =================
    def _on_log(self, level: str, msg: str):
        self.bridge.log.emit(level, msg)

    def toast(self, msg: str, kind: str = "", ms: int = 3200):
        if not self.isVisible():
            return
        self.toast_host.toast(msg, kind, ms)

    def _on_task(self, task):
        self.toast_host.add_task(task)
        card = self.toast_host._tasks.get(task.id)
        if card and not getattr(card, "_connected", False):
            card._connected = True
            card.clicked.connect(lambda t: self.show_task_results(t))
        if task.finished and not getattr(task, "_notified", False):
            task._notified = True
            if task.open_results:
                self.show_task_results(task)
            if task.op == "screenshot" and task.ok_count > 0:
                self.toast(T("Đã lưu {0} ảnh chụp", task.ok_count), "ok")
            if task.fail == 0:
                self.toast_host.schedule_expire(task.id, 8000)

    # ================= theme / language =================
    def _apply_theme(self, sel_color: str | None = None):
        app = QApplication.instance()
        if app:
            theme.apply_palette(app, theme.current())
            app.setStyleSheet(theme.build_qss(theme.current(), sel_color))

    def toggle_theme(self):
        new = "light" if theme.current() == "dark" else "dark"
        theme._current = new
        self.store.ui["theme"] = new
        self.store.save_ui()
        self._apply_theme(self._last_sel_col)
        self.update_theme_icon()
        self.empty_icon.setStyleSheet(f"font-size: 42px; color: {theme.color('Muted')};")
        self.logo_update()
        for t in self.tiles.values():
            t.update()
        self._render_sidebar()

    def logo_update(self):
        self.empty_icon.setStyleSheet(f"font-size: 42px; color: {theme.color('Muted')};")

    def apply_theme_from_store(self):
        t = self.store.ui.get("theme", "dark")
        theme._current = "light" if t == "light" else "dark"
        self._apply_theme()
        self.update_theme_icon()

    def update_theme_icon(self):
        self.btn_theme.setText(icon("moon" if theme.current() == "light" else "sun"))

    def _on_lang_changed(self):
        code = self.lang_sel.currentData()
        if not code or code == i18n.lang:
            return
        self.store.ui["lang"] = code
        self.store.flush_ui()
        self.toast("Đã đổi ngôn ngữ — khởi động lại ứng dụng để áp dụng", "ok", 5000)

    # ================= device list =================
    def _schedule_refresh(self):
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def match_filter(self, d: PhoneDevice) -> bool:
        if self.manager.is_solo_hidden(d):
            return False
        if self.hide_offline and d.status == "offline":
            return False
        f = self.filter
        if f == "sel" and d.id not in self.selected:
            return False
        if f == "usb" and d.transport != "usb":
            return False
        if f == "wifi" and d.transport != "wifi":
            return False
        if f == "bad" and d.is_online:
            return False
        if f == "paused" and not self.manager.is_paused(d):
            return False
        if f.startswith("group:") and f[6:] not in d.groups:
            return False
        if self.search:
            hay = " ".join([str(d.num), d.label, d.model, d.serial, d.ip, d.id, *d.transports.keys()]).lower()
            if self.search.lower() not in hay:
                return False
        return True

    def sorted_devices(self) -> list[PhoneDevice]:
        def rank(d):
            return 0 if d.status == "online" else (1 if d.status == "connecting" else 2)

        devs = [d for d in self.manager.list() if self.match_filter(d)]
        if self.sort == "name":
            devs.sort(key=lambda d: (d.pending, d.display_name.lower(), d.num, d.id))
        elif self.sort == "status":
            devs.sort(key=lambda d: (d.pending, rank(d), d.num, d.id))
        elif self.sort == "battery":
            devs.sort(key=lambda d: (d.pending, d.battery if d.battery is not None else 999, d.num, d.id))
        else:
            devs.sort(key=lambda d: (d.pending, d.num, d.id))
        return devs

    def visible_devices(self) -> list[PhoneDevice]:
        return [d for d in (self.manager.get(i) for i in self.visible_ids) if d is not None]

    def render_all(self):
        try:
            self._render_all_core()
        except Exception:  # noqa: BLE001
            import traceback

            traceback.print_exc()

    def _render_all_core(self):
        all_devs = self.manager.list()
        for d in all_devs:
            if d.pending:
                d._meta = {}
            else:
                d._meta = self.store.meta(d.id)
        self.selected &= {d.id for d in all_devs if not d.pending and not self.manager.is_solo_hidden(d)}
        devs = self.sorted_devices()
        new_ids = [d.id for d in devs]
        for hw in list(self.tiles.keys()):
            if hw not in new_ids:
                t = self.tiles.pop(hw)
                self.grid_layout.removeWidget(t)
                t.deleteLater()
        for d in devs:
            tile = self.tiles.get(d.id)
            if tile is None:
                tile = PhoneTile(d, self.grid_wrap)
                self._wire_tile(tile)
                self.tiles[d.id] = tile
            tile.set_tile_width(self.tile_width())
            tile.show()
        order = [self.tiles[d.id] for d in devs]
        cur = [self.grid_layout.itemAt(i).widget() for i in range(self.grid_layout.count())]
        if cur != order:
            while self.grid_layout.count():
                self.grid_layout.takeAt(0)
            for t in order:
                t.setParent(self.grid_wrap)
                t.show()
                self.grid_layout.addWidget(t)
        self.visible_ids = new_ids
        for d in all_devs:
            d.selected = d.id in self.selected and not d.pending
            tile = self.tiles.get(d.id)
            if tile:
                tile._update_spin()
                tile.update()
        self._render_sidebar()
        self._render_stats()
        self._update_solo_ui()
        self._update_empty()
        if self.viewer.device_id:
            vd = self.manager.get(self.viewer.device_id)
            if vd is None:
                self.close_viewer()
            else:
                self.viewer.update_head()
        self._update_single_mode()
        self._update_visibility()
        self.toast_host.relayout_toasts()

    def _update_single_mode(self):
        if self.single is None:
            return
        devs = [x for x in self.manager.list() if not x.pending]
        d = devs[0] if devs else None
        if d is not None and self.viewer.device_id is None and d.active_addr is not None:
            self.open_viewer(d.id)
        wait = None
        if d is None:
            pend = next((x for x in self.manager.list() if x.pending), None)
            wait = T(pend.error) if (pend is not None and pend.error) else T("Đang chờ điện thoại… (cắm USB và bật Gỡ lỗi USB)")
        elif d.status == "offline":
            wait = T("Mất kết nối — đang chờ máy kết nối lại…")
        elif (not d.is_online) and d.error:
            wait = T(d.error)
        if wait is not None:
            self.viewer.screen.set_overlay_text(wait)
        elif self.viewer.screen._image is None and not self.viewer.screen.showing_overlay:
            self.viewer.screen.set_overlay_text(T("Đang mở luồng nét…"))

    def _wire_tile(self, tile: PhoneTile):
        tile.on_press = self._tile_press
        tile.on_move = self._tile_move
        tile.on_release = self._tile_release
        tile.on_wheel = self._tile_wheel
        tile.on_double_click_header = lambda t: self.open_viewer(t.device.id)
        tile.on_hover_enter = self._tile_hover_enter
        tile.on_hover_leave = self._tile_hover_leave

    def _update_empty(self):
        shown = len(self.visible_ids)
        self.empty.setGeometry(self.grid_area.rect())
        if not self.manager.list():
            self.empty_icon.setText("📱")
            self.empty_title.setText(T("Chưa có thiết bị"))
            self.empty_text.setText(T("Cắm điện thoại qua USB (bật Gỡ lỗi USB) hoặc kết nối WiFi ở thanh bên."))
        else:
            self.empty_icon.setText("🔍")
            self.empty_title.setText("")
            self.empty_text.setText(T("Không có máy nào khớp bộ lọc."))
        self.empty.setVisible(shown == 0)
        if shown == 0:
            self.empty.raise_()
        self.marquee.raise_()

    def _render_stats(self):
        all_devs = [d for d in self.manager.list() if not d.pending]
        self.stat_online.setText(str(sum(1 for d in all_devs if d.is_online)))
        self.stat_total.setText(f"/{len(all_devs)} online")
        self.stat_sel.setText(T("{0} đã chọn", len(self.selected)))
        self.ab_count.setText(T("Áp dụng cho {0} máy:", len(self.selected)))
        self._update_sync_ui()
        self._update_hide_off_ui()
        if self.store.ui.get("selected") != list(self.selected):
            self.store.ui["selected"] = list(self.selected)
            self.store.save_ui()

    def _update_hide_off_ui(self):
        n = sum(1 for d in self.manager.list() if not self.manager.is_solo_hidden(d) and d.status == "offline")
        self.btn_hide_off.setText(icon("plug") + " " + (T("Ẩn máy mất kết nối ({0})", n) if (self.hide_offline and n > 0) else T("Ẩn máy mất kết nối")))
        self.btn_hide_off.setObjectName("primary" if self.hide_offline else "ghost")
        self.btn_hide_off.style().unpolish(self.btn_hide_off)
        self.btn_hide_off.style().polish(self.btn_hide_off)

    # ================= selection =================
    def refresh_selection(self):
        for d in self.manager.list():
            d.selected = d.id in self.selected and not d.pending
            tile = self.tiles.get(d.id)
            if tile:
                tile.update()
        if self.filter == "sel":
            self.render_all()
        self._render_stats()
        self._render_sidebar()
        self.viewer.update_head()

    def select_only(self, hw_id: str):
        if len(self.selected) != 1 or hw_id not in self.selected:
            self.selected.clear()
            self.selected.add(hw_id)
        self.last_clicked_id = hw_id
        self.refresh_selection()

    def toggle_select(self, hw_id: str, range_mode: bool):
        if range_mode and self.last_clicked_id:
            ids = self.visible_ids
            if self.last_clicked_id in ids and hw_id in ids:
                a, b = ids.index(self.last_clicked_id), ids.index(hw_id)
                for i in range(min(a, b), max(a, b) + 1):
                    d = self.manager.get(ids[i])
                    if d and not d.pending:
                        self.selected.add(ids[i])
        else:
            if hw_id in self.selected:
                self.selected.remove(hw_id)
            else:
                self.selected.add(hw_id)
        self.last_clicked_id = hw_id
        self.refresh_selection()

    def select_where(self, fn: Callable[[PhoneDevice], bool], add: bool = False):
        if not add:
            self.selected.clear()
        for d in self.manager.list():
            if not d.pending and not self.manager.is_solo_hidden(d) and fn(d):
                self.selected.add(d.id)
        self.refresh_selection()

    def invert_selection(self):
        nxt = {d.id for d in self.manager.list() if not d.pending and self.match_filter(d) and d.id not in self.selected}
        self.selected.clear()
        self.selected.update(nxt)
        self.refresh_selection()

    def clear_selection(self):
        self.selected.clear()
        self.refresh_selection()

    def select_all(self):
        self.select_where(self.match_filter)

    @property
    def sync_active(self) -> bool:
        return (not self.sync_off) and len(self.selected) > 1

    def targets_for(self, d: PhoneDevice) -> list[PhoneDevice]:
        out = [d]
        if self.sync_active and d.id in self.selected:
            for hw_id in self.selected:
                x = self.manager.get(hw_id)
                if x and x.is_online and x is not d:
                    out.append(x)
        return out

    def menu_targets(self, d: PhoneDevice) -> list[str]:
        return [x.id for x in self.targets_for(d)]

    def sel_ids(self, quiet: bool = False) -> list[str]:
        ids = []
        for i in self.selected:
            d = self.manager.get(i)
            if d and not d.pending and d.status != "offline":
                ids.append(i)
        if not ids and not quiet:
            self.toast("Hãy chọn ít nhất 1 máy (click vào ô, kéo khung, hoặc Ctrl+A)", "err")
        return ids

    def sel_online(self) -> list[PhoneDevice]:
        out = []
        for i in self.sel_ids(quiet=True):
            d = self.manager.get(i)
            if d and d.is_online:
                out.append(d)
        return out

    # ================= tile mouse =================
    def _tile_hover_enter(self, tile: PhoneTile):
        self.hover_dev = tile.device

    def _tile_hover_leave(self, tile: PhoneTile):
        if self.hover_dev is tile.device and self._touch is None and self._drag is None:
            self.hover_dev = None

    def _tile_press(self, tile: PhoneTile, e, in_screen: bool, norm):
        d = tile.device
        mods = e.modifiers()
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)
        btn_ = e.button()
        if btn_ == Qt.RightButton:
            self._show_tile_menu(d, e.globalPosition().toPoint())
            return
        if in_screen and not ctrl and btn_ in (Qt.LeftButton, Qt.MiddleButton, Qt.BackButton):
            e.accept()
            if d.pending:
                return
            if d.id not in self.selected:
                self.select_only(d.id)
            if not d.is_online:
                return
            targets = self.targets_for(d)
            if btn_ == Qt.MiddleButton:
                self.phone_act(targets, "home")
                return
            if btn_ == Qt.BackButton:
                self.phone_act(targets, "back")
                return
            self.start_touch(targets, tile, tile, norm, viewer=False)
            tile.grabMouse()
            return
        if btn_ != Qt.LeftButton:
            return
        self._drag = {
            "start": e.globalPosition().toPoint(),
            "tile_id": d.id,
            "moved": False,
            "add": ctrl or shift,
            "shift": shift,
            "ctrl": ctrl,
            "base": set(self.selected),
        }
        self.marquee.raise_()
        tile.grabMouse()

    def _tile_move(self, tile: PhoneTile, e, in_screen: bool, norm):
        if self._touch and not self._touch["viewer"]:
            self.drag_touch(norm, viewer=False)
            return
        if self._drag is None:
            return
        g = self.grid_area.mapFromGlobal(e.globalPosition().toPoint())
        start = self.grid_area.mapFromGlobal(self._drag["start"])
        if not self._drag["moved"]:
            if (g - start).manhattanLength() < 6:
                return
            self._drag["moved"] = True
            self.marquee.rect = None
            self.marquee.show()
        x1, y1 = min(start.x(), g.x()), min(start.y(), g.y())
        x2, y2 = max(start.x(), g.x()), max(start.y(), g.y())
        box = QRect(QPoint(x1, y1), QPoint(x2, y2))
        self.marquee.rect = box
        self.marquee.update()
        self.selected.clear()
        if self._drag["add"]:
            self.selected.update(self._drag["base"])
        vp = self.grid_scroll.viewport()
        for hw_id in self.visible_ids:
            t = self.tiles.get(hw_id)
            d = self.manager.get(hw_id)
            if not t or not d or d.pending:
                continue
            tl_global = t.mapTo(vp, QPoint(0, 0))
            tl = self.grid_area.mapFrom(vp, tl_global)
            if QRect(tl, t.size()).intersects(box):
                self.selected.add(hw_id)
        rel_y = vp.mapFromGlobal(e.globalPosition().toPoint()).y()
        sb = self.grid_scroll.verticalScrollBar()
        if rel_y > vp.height() - 30:
            sb.setValue(sb.value() + 20)
        elif rel_y < 30:
            sb.setValue(sb.value() - 20)
        self.refresh_selection()

    def _tile_release(self, tile: PhoneTile, e, in_screen: bool, norm):
        if self._touch and not self._touch["viewer"]:
            self.end_touch(norm, viewer=False)
            tile.releaseMouse()
            return
        if self._drag is None:
            return
        dd = self._drag
        self._drag = None
        tile.releaseMouse()
        self.marquee.hide()
        if dd["moved"]:
            return
        hw_id = dd["tile_id"]
        d = self.manager.get(hw_id)
        if d is None or d.pending:
            return
        if dd["ctrl"] or dd["shift"]:
            self.toggle_select(d.id, dd["shift"])
        else:
            now = time.monotonic()
            lp = self._last_plain_click
            second = bool(lp and lp[0] == d.id and (now - lp[2]) < 0.7 and len(self.selected) == 1 and d.id in self.selected)
            if second:
                self._last_plain_click = None
                self.open_viewer(d.id)
            else:
                self._last_plain_click = (d.id, set(self.selected), now)
            self.select_only(d.id)

    def _tile_wheel(self, tile: PhoneTile, e, in_screen: bool, norm):
        mods = e.modifiers()
        delta = e.angleDelta().y()
        if mods & Qt.ControlModifier:
            step = 1.1 if delta > 0 else 1 / 1.1
            self._apply_tile_width(self.tile_width() * step)
            e.accept()
            return
        if not (mods & Qt.ShiftModifier):
            e.ignore()
            return
        d = tile.device
        if not d.is_online or not in_screen:
            e.ignore()
            return
        v = max(-16.0, min(16.0, delta / 120.0))
        for x in self.targets_for(d):
            s = x.control_session
            if s:
                s.scroll(norm[0], norm[1], 0, v)
        e.accept()

    # ================= touch (mouse as finger) =================
    def _now(self) -> float:
        return time.monotonic() * 1000.0

    def start_touch(self, targets, tile, box, p, viewer: bool):
        pinch = bool(QGuiApplication.keyboardModifiers() & Qt.AltModifier)
        self._touch = {
            "targets": targets, "tile": tile, "box": box, "pinch": pinch, "viewer": viewer,
            "pending": None, "last_move": 0.0, "lifted": False, "track": [(self._now(), p)],
        }
        self._send_touch(self._touch, "down", p)

    def _send_touch(self, t: dict, action: str, p):
        from .. import protocol as P

        act_code = {"down": P.ACTION_DOWN, "up": P.ACTION_UP, "move": P.ACTION_MOVE}[action]
        for d in t["targets"]:
            rec = getattr(d, "recovery", None)
            if rec is not None:
                # recovery helper: 0 down, 1 move, 2 up
                rec.touch({"down": 0, "move": 1, "up": 2}[action], p[0], p[1])
                continue
            s = d.control_session
            if not s:
                continue
            if t["pinch"]:
                s.touch(act_code, p[0], p[1], 1)
                s.touch(act_code, 1 - p[0], 1 - p[1], 2)
            else:
                s.touch(act_code, p[0], p[1])

    def drag_touch(self, raw, viewer: bool):
        t = self._touch
        if not t or t["lifted"] or t["viewer"] != viewer:
            return
        p = (max(0.0, min(1.0, raw[0])), max(0.0, min(1.0, raw[1])))
        m = 0.01
        if raw[0] < -m or raw[0] > 1 + m or raw[1] < -m or raw[1] > 1 + m:
            t["pending"] = None
            self._send_touch(t, "move", p)
            self._send_touch(t, "up", p)
            t["lifted"] = True
            return
        now = self._now()
        t["track"].append((now, p))
        while len(t["track"]) > 2 and now - t["track"][0][0] > 200:
            t["track"].pop(0)
        t["pending"] = p
        if now - t["last_move"] < 8:
            return
        t["last_move"] = now
        t["pending"] = None
        self._send_touch(t, "move", p)

    def end_touch(self, p, viewer: bool):
        t = self._touch
        if not t or t["viewer"] != viewer:
            return
        self._touch = None
        if t["lifted"]:
            return
        if t["pending"] is not None:
            self._send_touch(t, "move", t["pending"])
            p = t["pending"]
        v = self._fling_velocity(t)
        if v is not None:
            self._fling_tail(t, t["track"][-1][1], v)
        else:
            self._send_touch(t, "up", p)

    def _fling_velocity(self, t: dict):
        if len(t["track"]) < 3:
            return None
        now = self._now()
        last = t["track"][-1]
        if now - last[0] > 90:
            return None
        first = t["track"][0]
        for i in range(len(t["track"]) - 2, -1, -1):
            first = t["track"][i]
            if last[0] - first[0] >= 40:
                break
        dt = (last[0] - first[0]) / 1000.0
        if dt < 0.015:
            return None
        vx = (last[1][0] - first[1][0]) / dt
        vy = (last[1][1] - first[1][1]) / dt
        if (vx * vx + vy * vy) ** 0.5 >= 1.2:
            return (vx, vy)
        return None

    def _fling_tail(self, t: dict, start, v):
        p = list(start)
        prev = self._now() - 12
        for i in range(3):
            if i > 0:
                time.sleep(0.012)
            now = self._now()
            scale = min(0.02, (now - prev) / 1000.0)
            p[0] = max(0.0, min(1.0, p[0] + v[0] * scale))
            p[1] = max(0.0, min(1.0, p[1] + v[1] * scale))
            prev = now
            self._send_touch(t, "move", tuple(p))
        self._send_touch(t, "up", tuple(p))

    # ================= keyboard =================
    def _keyboard_target(self) -> PhoneDevice | None:
        if self.viewer.device_id and self.viewer.isVisible():
            fw = QApplication.focusWidget()
            if self.viewer.screen.hasFocus() or self.viewer.screen.underMouse() or (fw is not None and self.viewer.isAncestorOf(fw)):
                return self.manager.get(self.viewer.device_id)
        return self.hover_dev

    SPECIAL_KEYS = {
        Qt.Key_Return: 66, Qt.Key_Enter: 66, Qt.Key_Backspace: 67, Qt.Key_Delete: 112, Qt.Key_Tab: 61,
        Qt.Key_Up: 19, Qt.Key_Down: 20, Qt.Key_Left: 21, Qt.Key_Right: 22,
        Qt.Key_Home: 122, Qt.Key_End: 123, Qt.Key_PageUp: 92, Qt.Key_PageDown: 93, Qt.Key_Insert: 124,
    }

    def _meta(self) -> int:
        m = QGuiApplication.keyboardModifiers()
        meta = 0
        if m & Qt.ShiftModifier:
            meta |= 0x41
        if m & Qt.ControlModifier:
            meta |= 0x3000
        if m & Qt.AltModifier:
            meta |= 0x12
        return meta

    def _android_keycode(self, key: int) -> int:
        if key in self.SPECIAL_KEYS:
            return self.SPECIAL_KEYS[key]
        mods = QGuiApplication.keyboardModifiers()
        if mods & (Qt.ControlModifier | Qt.AltModifier):
            if Qt.Key_A <= key <= Qt.Key_Z:
                return 29 + (key - Qt.Key_A)
            if Qt.Key_0 <= key <= Qt.Key_9:
                return 7 + (key - Qt.Key_0)
        return 0

    def _in_text_field(self) -> bool:
        w = QApplication.focusWidget()
        return isinstance(w, (QLineEdit, QComboBox)) or w is None and False

    def keyPressEvent(self, e):
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit):
            super().keyPressEvent(e)
            return
        key = e.key()
        mods = e.modifiers()
        if mods == Qt.ControlModifier and key == Qt.Key_V and not isinstance(fw, (QLineEdit, QComboBox)):
            targets = self._paste_targets()
            if targets:
                self.paste_to_phones(targets, QGuiApplication.clipboard().text())
                return
        if e.isAutoRepeat():
            return
        if key == Qt.Key_Escape and self.viewer.device_id and self.single is None:
            self.close_viewer()
            return
        kd = self._keyboard_target()
        if kd and kd.is_online:
            if mods == Qt.ControlModifier and key == Qt.Key_C:
                self.phone_act([kd], "copy")
                return
            if key not in (Qt.Key_F3, Qt.Key_F5, Qt.Key_F11, Qt.Key_F12):
                code = self._android_keycode(key)
                if code:
                    self.flush_text()
                    from .. import protocol as P

                    meta = self._meta()
                    for d in self.targets_for(kd):
                        s = d.control_session
                        if s:
                            s.send(P.keycode(0, code, 0, meta))
                    return
        if key == Qt.Key_F3:
            self.set_sync_off(not self.sync_off)
            return
        if mods == Qt.ControlModifier and key == Qt.Key_A:
            self.select_all()
            return
        if key == Qt.Key_Escape:
            self.clear_selection()
            return
        if mods == Qt.ControlModifier and key == Qt.Key_Equal:
            self._apply_tile_width(self.tile_width() * 1.1)
            return
        if mods == Qt.ControlModifier and key == Qt.Key_Minus:
            self._apply_tile_width(self.tile_width() / 1.1)
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QComboBox)):
            super().keyReleaseEvent(e)
            return
        kd = self._keyboard_target()
        if kd and kd.is_online:
            key = e.key()
            if QGuiApplication.keyboardModifiers() == Qt.ControlModifier and key in (Qt.Key_V, Qt.Key_C):
                return
            code = self._android_keycode(key)
            if code:
                from .. import protocol as P

                meta = self._meta()
                for d in self.targets_for(kd):
                    s = d.control_session
                    if s:
                        s.send(P.keycode(1, code, 0, meta))
                return
        super().keyReleaseEvent(e)

    def inputMethodEvent(self, e):
        if isinstance(QApplication.focusWidget(), QLineEdit):
            super().inputMethodEvent(e)
            return
        txt = e.commitString()
        if txt:
            kd = self._keyboard_target()
            if kd and kd.is_online:
                targets = self.targets_for(kd)
                if self._text_targets is not None and [x.id for x in self._text_targets] != [x.id for x in targets]:
                    self.flush_text()
                self._text_targets = targets
                self._text_buf += txt
                self._text_timer.start()
        e.accept()

    def flush_text(self):
        self._text_timer.stop()
        buf, targets = self._text_buf, self._text_targets
        self._text_buf = ""
        self._text_targets = None
        if not buf or not targets:
            return
        for d in targets:
            s = d.control_session
            if s:
                s.type_text(buf)

    # ================= clipboard / paste =================
    def _paste_targets(self) -> list[PhoneDevice]:
        kd = self._keyboard_target()
        if self.sync_off and kd:
            return [kd]
        out = []
        for i in self.selected:
            d = self.manager.get(i)
            if d and d.is_online:
                out.append(d)
        if not out and kd:
            out = [kd]
        return out

    def paste_action(self):
        targets = self.sel_online()
        if targets:
            self.paste_to_phones(targets, QGuiApplication.clipboard().text())

    def paste_to_phones(self, targets: list[PhoneDevice], text: str, enter: bool = False):
        if not text:
            self.toast("Clipboard máy tính đang trống (chỉ dán được văn bản)", "err")
            return
        self.flush_text()
        for d in targets:
            s = d.control_session
            if not s:
                continue
            s.type_text(text, paste=True)
            if enter:
                from .. import protocol as P

                QTimer.singleShot(150, lambda checked=False, s=s: s.key_press(P.KEY_ENTER))
        preview = text if len(text) <= 40 else text[:40] + "…"
        self.toast(T("Đã dán vào {0} máy: \"{1}\"", len(targets), preview), "ok")

    def _on_phone_clipboard(self, hw_id_or_dev, text: str):
        QGuiApplication.clipboard().setText(text)
        self.toast("Đã sao chép clipboard từ điện thoại", "ok")

    def phone_act(self, devices: list[PhoneDevice], name: str):
        from .. import phonecontrol

        phonecontrol.act([d for d in devices if d], name)

    # ================= topbar actions =================
    def toggle_sidebar(self):
        self._sidebar_visible = not self._sidebar_visible
        self.store.ui["sidebar"] = self._sidebar_visible
        self.store.save_ui()
        self.sidebar.setVisible(self._sidebar_visible)
        self._update_visibility()

    def _on_search(self, text: str):
        self.search = text.strip()
        self.render_all()

    def _on_sort_changed(self):
        self.sort = self.sort_sel.currentData() or "num"
        self.store.ui["sort"] = self.sort
        self.store.save_ui()
        self.render_all()

    def set_sync_off(self, off: bool):
        self.sync_off = off
        self.store.ui["syncOff"] = off
        self.store.save_ui()
        if not off and len(self.selected) < 2:
            self.toast("Đồng bộ tự bật khi chọn nhóm từ 2 máy (Ctrl+click)")
        self._render_stats()
        self.viewer.update_head()

    def _update_sync_ui(self):
        on = self.sync_active
        if on:
            col = theme.color("Warn")
        elif self.sync_off:
            col = theme.color("Bad")
        else:
            col = theme.color("Line")
        self.sync_sw.setStyleSheet(f"background: {col}; border-radius: 7px;")
        self.sync_label.setText(T("Đồng bộ") + (f" ({len(self.selected)})" if on else (T(": tắt") if self.sync_off else "")))
        if self.sync_off:
            self.btn_sync.setToolTip(T("Đồng bộ đang TẮT — thao tác chỉ áp dụng cho máy đang chạm. Bấm (F3) để bật lại."))
        else:
            self.btn_sync.setToolTip(T("Tự động đồng bộ khi chọn từ 2 máy trở lên (Ctrl+click để chọn nhóm). Bấm (F3) để tắt tạm."))
        sel_col = theme.color("Warn") if on else theme.color("Accent")
        if self._last_sel_col != sel_col:
            self._last_sel_col = sel_col
            self._apply_theme(sel_col)

    def set_hide_offline(self, on: bool):
        self.hide_offline = on
        self.store.ui["hideOffline"] = on
        self.store.save_ui()
        n = sum(1 for d in self.manager.list() if not self.manager.is_solo_hidden(d) and d.status == "offline")
        self.toast(T("Chỉ hiển thị máy đang kết nối — đang ẩn {0} máy mất kết nối", n) if on else T("Đã hiển thị lại tất cả máy"), "ok")
        self.render_all()

    def set_live(self, on: bool):
        self._live_on = on
        if not self._fake_mode:
            self.manager.set_live(on)
        self.btn_live.setText((icon("eye") if on else icon("pause")) + " " + T("Đang xem" if on else "Đã tạm dừng"))
        self.btn_live.setObjectName("ghost" if on else "primary")
        self.btn_live.style().unpolish(self.btn_live)
        self.btn_live.style().polish(self.btn_live)
        for t in self.tiles.values():
            t.update()

    def tile_width(self) -> float:
        return max(110.0, min(520.0, float(self.store.ui.get("tileW", 180.0))))

    def _apply_tile_width(self, w: float, save: bool = True):
        w = max(110.0, min(520.0, round(float(w))))
        self.store.ui["tileW"] = w
        if save:
            self.store.save_ui()
        if abs(self.size_slider.value() - w) > 0.5:
            self.size_slider.blockSignals(True)
            self.size_slider.setValue(int(w))
            self.size_slider.blockSignals(False)
        for t in self.tiles.values():
            t.set_tile_width(w)
        self._update_visibility()

    def fit_tiles(self):
        n = max(1, len(self.visible_ids))
        W = max(200, self.grid_scroll.viewport().width() - 12 - 12)
        H = max(200, self.grid_scroll.viewport().height() - 12)
        ratio = 2.055
        best = 110.0
        for cols in range(1, n + 1):
            rows = (n + cols - 1) // cols
            by_w = W / cols - 10
            by_h = (H / rows - 36) / ratio + 14
            best = max(best, min(by_w, by_h))
        self._apply_tile_width(max(110.0, int(best) - 1))

    # ================= solo =================
    def set_solo(self, ids: list[str] | None):
        if ids:
            if self.store.state.get("solo") is None:
                self.store.ui["tileWBeforeSolo"] = self.tile_width()
                self.store.save_ui()
            self.manager.set_solo(ids)
            self.toast(T("Chỉ hiển thị {0} máy — các máy khác đã ẩn và tạm dừng xem", len(ids)), "ok")
            self.selected = {i for i in self.selected if self.manager.get(i) and not self.manager.is_solo_hidden(self.manager.get(i))}
            QTimer.singleShot(50, self.fit_tiles)
        else:
            self.manager.set_solo(None)
            self.toast("Đã hiển thị lại tất cả máy", "ok")
            if self.store.ui.get("tileWBeforeSolo"):
                self._apply_tile_width(self.store.ui["tileWBeforeSolo"])
        self.render_all()

    def _update_solo_ui(self):
        solo = self.store.state.get("solo")
        if solo:
            self.btn_solo.setText(icon("eye") + " " + T("Chỉ hiển thị {0} máy", len(solo)) + "  ✕")
            self.btn_solo.show()
        else:
            self.btn_solo.hide()

    # ================= sidebar =================
    def _render_sidebar(self):
        if not self._sidebar_visible:
            return
        server_ok = bool(adb.resolve_scrcpy_server())
        self.side_foot.setText(
            f"ControlPhone v{__version__} (Linux Python)\nADB: {adb.ADB_PATH}\n"
            f"scrcpy-server {'5.0' if server_ok else 'missing'}"
        )
        devs = [d for d in self.manager.list() if not self.manager.is_solo_hidden(d)]

        def clear(lay):
            while lay.count():
                it = lay.takeAt(0)
                w = it.widget()
                if w:
                    w.deleteLater()

        clear(self.filters_lay)
        clear(self.groups_lay)
        filters = [
            ("all", "grid", "Tất cả", len(devs)),
            ("sel", "checksq", "Đang chọn", len(self.selected)),
            ("usb", "usb", "USB", sum(1 for d in devs if d.transport == "usb")),
            ("wifi", "wifi", "WiFi", sum(1 for d in devs if d.transport == "wifi")),
            ("bad", "plug", "Lỗi / mất kết nối", sum(1 for d in devs if not d.is_online)),
            ("paused", "pause", "Đang tạm dừng xem", sum(1 for d in devs if self.manager.is_paused(d))),
        ]
        for key, ic, text, n in filters:
            self.filters_lay.addWidget(self._filter_row(key, ic, T(text), n, key != "sel", None))
        if not self.store.state["groups"]:
            lb = label("Chưa có nhóm. Chọn máy → ⋯ → Thêm vào nhóm.", "muted", wrap=True)
            lb.setStyleSheet("font-size: 11.5px;")
            self.groups_lay.addWidget(lb)
        for g in self.store.state["groups"]:
            cnt = sum(1 for d in devs if g in d.groups)
            self.groups_lay.addWidget(self._filter_row("group:" + g, "tag", g, cnt, True, g))

    def _filter_row(self, key: str, ic: str, text: str, n: int, select_btn: bool, group: str | None) -> QWidget:
        w = QWidget()
        w.setFixedHeight(30)
        w.setStyleSheet(f"background: {theme.color('AccentSoft') if self.filter == key else 'transparent'}; border-radius: 7px;")
        hl = QHBoxLayout(w)
        hl.setContentsMargins(8, 2, 6, 2)
        hl.setSpacing(4)
        b = QPushButton(w)
        b.setObjectName("filterRow")
        b.setText(f"{icon(ic)}  {text}")
        b.clicked.connect(lambda: self.set_filter(key))
        hl.addWidget(b, 1)
        if select_btn:
            sb = QPushButton("✓")
            sb.setToolTip(T("Chọn cả nhóm" if group else "Chọn tất cả máy trong mục này"))
            sb.setFixedSize(24, 20)
            sb.setStyleSheet("padding: 0px; min-height: 18px; max-height: 20px; font-size: 11px;")
            sb.clicked.connect(lambda: (self.select_where(self._filter_fn(key)), self.toast(T("Đã chọn {0} máy", len(self.selected)))))
            hl.addWidget(sb)
        if group:
            db = icon_btn("x", "Xoá nhóm", "iconghost")
            db.setFixedSize(22, 20)
            db.setStyleSheet("padding: 0; min-height: 20px; max-height: 20px; font-size: 9px;")

            def del_group():
                if not confirm(self, "Xoá nhóm", T("Xoá nhóm \"{0}\"? (Không ảnh hưởng tới máy)", group), "Xoá", True):
                    return
                self.store.state["groups"] = [g for g in self.store.state["groups"] if g != group]
                for m in self.store.state["devices"].values():
                    if isinstance(m, dict) and isinstance(m.get("groups"), list):
                        m["groups"] = [x for x in m["groups"] if x != group]
                self.store.save()
                if self.filter == "group:" + group:
                    self.set_filter("all")
                else:
                    self.render_all()

            db.clicked.connect(del_group)
            hl.addWidget(db)
        cnt = label(str(n), "muted")
        cnt.setStyleSheet("font-size: 11.5px;")
        hl.addWidget(cnt)
        return w

    def _filter_fn(self, k: str):
        if k == "all":
            return lambda d: True
        if k == "usb":
            return lambda d: d.transport == "usb"
        if k == "wifi":
            return lambda d: d.transport == "wifi"
        if k == "bad":
            return lambda d: not d.is_online
        if k == "paused":
            return lambda d: self.manager.is_paused(d)
        if k.startswith("group:"):
            return lambda d: k[6:] in d.groups
        return lambda d: False

    def set_filter(self, f: str):
        self.filter = f
        self.store.ui["filter"] = f
        self.store.save_ui()
        self.render_all()

    def new_group(self):
        d = Dlg(self, "Tạo nhóm")
        name = d.add_input("Tên nhóm", "", "vd: Nhóm A")
        d.add_action("Huỷ")

        def create():
            n = name.text().strip()[:30]
            if not n:
                return False
            if n not in self.store.state["groups"]:
                self.store.state["groups"].append(n)
            if self.selected and confirm(self, "Thêm máy", T("Thêm {0} máy đang chọn vào nhóm \"{1}\"?", len(self.selected), n), "Thêm"):
                self.group_add(list(self.selected), n, False)
            self.store.save()
            self.render_all()
            return True

        d.add_action("Lưu", "Primary", create)
        d.show()
        name.setFocus()

    def group_add(self, ids: list[str], name: str, remove: bool):
        if not remove and name not in self.store.state["groups"]:
            self.store.state["groups"].append(name)
        for hw_id in ids:
            m = self.store.meta(hw_id)
            groups = [g for g in (m.get("groups") or []) if g != name]
            if not remove:
                groups.append(name)
            m["groups"] = groups
            d = self.manager.get(hw_id)
            if d:
                d._meta = m
        self.store.save()
        self.render_all()

    def connect_addr(self):
        addr = self.conn_addr.text().strip()
        if not addr:
            self.toast("Nhập địa chỉ IP (vd 192.168.1.10:5555)", "err")
            return

        def work():
            ok, msg = self.actions.connect(addr)
            self.bridge.toast.emit(msg or (T("Đã kết nối") if ok else "Lỗi"), "ok" if ok else "err", 5000)

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _adb_restart(self):
        if not confirm(self, "Khởi động lại ADB", "Tất cả kết nối sẽ bị ngắt và tự kết nối lại sau vài giây.", "Khởi động lại"):
            return

        def work():
            adb.run(["kill-server"], 15)
            adb.start_server()
            self.bridge.toast.emit("ADB đã khởi động lại", "ok", 3200)

        import threading
        threading.Thread(target=work, daemon=True).start()

    # ================= action bar / menus =================
    def action_apps(self):
        ids = self.sel_ids()
        if ids:
            self.dlg_apps(ids, None)

    def batch(self, op: str, ids: list[str], params: dict | None, title: str, open_results: bool = False):
        if not ids:
            return None
        try:
            return self.actions.run_batch(op, ids, params, title, open_results)
        except Exception as e:  # noqa: BLE001
            self.toast(str(e), "err")
            return None

    def _show_more_menu(self):
        items = [
            ("Thêm vào nhóm…", "tag", lambda: self.dlg_group(self.sel_ids(), False)),
            ("Bỏ khỏi nhóm…", "tag", lambda: self.dlg_group(self.sel_ids(), True)),
            ("Đánh số lại theo thứ tự đang hiển thị", "hash", self.renumber_all),
            None,
            ("Gửi clipboard máy tính tới máy chọn", "clipboard", self._send_clipboard),
            ("Kéo thanh thông báo", "bell", lambda: self.phone_act(self.sel_online(), "notif")),
            ("Xoay màn hình", "rotate", lambda: self.phone_act(self.sel_online(), "rotate")),
            ("Luôn sáng khi cắm sạc: BẬT", "sun", lambda: self.batch("stayawake", self.sel_ids(), {"on": True}, "Luôn sáng")),
            ("Luôn sáng khi cắm sạc: TẮT", "moon", lambda: self.batch("stayawake", self.sel_ids(), {"on": False}, "Tắt luôn sáng")),
            ("Độ sáng màn hình…", "sun", self.dlg_brightness),
            None,
            ("USB → WiFi (giữ kết nối không dây)", "wifi", lambda: self.to_wifi(self.sel_ids())),
            ("WiFi → USB (ngắt WiFi ADB)", "usb", lambda: self.to_usb(self.sel_ids())),
            ("ROOT: kiểm tra quyền root", "shield", lambda: self.batch("rootcheck", self.sel_ids(), None, "Kiểm tra root", True)),
            ("ROOT: cấy khoá uỷ quyền (khỏi hỏi \"Cho phép gỡ lỗi USB\")", "key", lambda: self.batch("pushkey", self.sel_ids(), None, "Cấy khoá uỷ quyền", True)),
            ("ROOT: bật ADB WiFi cố định (cổng 5555)", "shield", self.root_adb_wifi),
            ("OTG/LAN: bật ADB qua mạng (trước khi chuyển box sang OTG)", "wifi", self.lan_prep_sel),
            None,
            ("Bàn phím điện thoại: TẮT (chỉ nhập từ PC)", "keyboard",
             lambda: self.batch("pckbd", self.sel_ids(quiet=True), None, "Chỉ nhập từ PC", True)),
            ("Bàn phím điện thoại: BẬT lại", "keyboard",
             lambda: self.batch("phonekbd", self.sel_ids(quiet=True), None, "Bật lại bàn phím điện thoại", True)),
            None,
            ("Chỉ hiển thị các máy đã chọn", "eye", lambda: self.set_solo(self.sel_ids(quiet=True) or None)),
            ("Hiện lại tất cả máy", "grid", lambda: self.set_solo(None)) if self.store.state.get("solo") else None,
            ("Tạm dừng xem các máy đã chọn", "pause", lambda: self.set_paused(self.sel_ids(quiet=True), True)),
            ("Tiếp tục xem các máy đã chọn", "play", lambda: self.set_paused(self.sel_ids(quiet=True), False)),
            ("Kết nối lại luồng hình", "refresh", lambda: (self._restart_streams(self.sel_ids(quiet=True)), self.toast("Đang kết nối lại…"))),
            ("Khởi động lại điện thoại…", "power", self._reboot_selected, True),
        ]
        menu = make_menu(self, items)
        show_menu(menu, self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height())))

    def _show_tile_menu(self, d: PhoneDevice, gpos: QPoint):
        if d.pending:
            show_menu(make_menu(self, [(T(d.error) if d.error else d.status, "info", None)]), gpos)
            return
        one = [d.id]
        if d.in_recovery:
            items = [
                (T("Phóng to #{0}", d.num), "maximize", lambda: self.open_viewer(d.id)),
                ("TWRP: vuốt mở khoá màn hình", "unlock", lambda: self.phone_act([d], "unlock")),
                ("Lệnh tuỳ chỉnh…", "terminal", lambda: self.dlg_shell(one)),
                ("Đổi tên…", "type", lambda: self.rename_device(d)),
                None,
                ("Kết nối lại luồng hình", "refresh", lambda: self.manager.restart_sessions(d)),
                ("Khởi động lại vào Recovery", "refresh", lambda: self.batch("rebootrecovery", one, None, "Khởi động vào Recovery")),
                ("Khởi động lại vào Android", "power", lambda: self._reboot_one(d), True),
            ]
            show_menu(make_menu(self, items), gpos)
            return
        ids = self.menu_targets(d)
        n = T(" ({0} máy)", len(ids)) if len(ids) > 1 else ""

        def shell_on(cmd, title):
            self.batch("shell", ids, {"cmd": cmd}, T(title) + n)

        items = [
            (T("Phóng to #{0}", d.num), "maximize", lambda: self.open_viewer(d.id)),
            (T("Cài APK") + n + "…", "package", lambda: self.pick_apks(ids)),
            (T("Nhập tệp vào máy") + n + "…", "upload", lambda: self.dlg_push(None, ids)),
            ("Xuất tệp ra máy tính…", "download", lambda: self.dlg_files(d)),
            (T("Lệnh ADB") + n + "  ▸", "terminal", lambda: self._show_adb_menu(d)),
            (T("Mở cài đặt mạng") + n, "wifi", lambda: shell_on("am start -a android.settings.WIRELESS_SETTINGS 2>&1 | tail -1", "Cài đặt mạng")),
            (T("Mở Cài đặt") + n, "settings", lambda: shell_on("am start -a android.settings.SETTINGS 2>&1 | tail -1", "Cài đặt")),
            (T("Tiếp tục xem") + n, "play", lambda: self.set_paused(ids, False)) if self.manager.is_paused(d)
            else (T("Tạm dừng xem") + n, "pause", lambda: self.set_paused(ids, True)),
            ("Chỉ nhập từ PC (bàn phím điện thoại đã tắt)" + n, "keyboard",
             lambda: self.batch("phonekbd", ids, None, "Bật lại bàn phím điện thoại", True)) if d.pc_keyboard_on
            else ("Bàn phím điện thoại: TẮT (chỉ nhập từ PC)" + n, "keyboard",
                  lambda: self.batch("pckbd", ids, None, "Chỉ nhập từ PC", True)),
            (T("Chỉ hiển thị nhóm này ({0} máy)", len(ids)) if len(ids) > 1 else T("Chỉ hiển thị máy này"), "eye", lambda: self.set_solo(ids)),
            ("Hiện lại tất cả máy", "grid", lambda: self.set_solo(None)) if self.store.state.get("solo") else None,
            None,
            ("Đổi tên…", "type", lambda: self.rename_device(d)),
            ("Đổi số thứ tự…", "hash", lambda: self.renumber_device(d)),
            ("Thêm vào nhóm…", "tag", lambda: self.dlg_group(one, False)),
            ("Ứng dụng…", "apps", lambda: self.dlg_apps(one, d.id)),
            ("Thông tin", "info", lambda: self.dlg_info(d)),
            ("Xem ảnh chụp màn hình", "camera", lambda: self._save_shot(d)),
            ("Mở bằng scrcpy gốc", "monitor", lambda: self._open_scrcpy(d)),
            None,
            ("WiFi → USB", "usb", lambda: self.to_usb(one)) if d.has_wifi else ("USB → WiFi", "wifi", lambda: self.to_wifi(one)),
            ("Kết nối lại luồng hình", "refresh", lambda: (self._restart_streams(one), self.toast("Đang kết nối lại…"))),
            ("Khởi động lại máy", "power", lambda: self._reboot_one(d), True),
            ("Khởi động vào Recovery (TWRP)", "refresh", lambda: self._reboot_to_recovery(d), True),
        ]
        show_menu(make_menu(self, items), gpos)

    def _reboot_to_recovery(self, d: PhoneDevice):
        if not confirm(
            self, "Khởi động vào Recovery",
            T("Khởi động máy \"{0}\" vào Recovery (TWRP)? ControlPhone sẽ hiện màn hình recovery và điều khiển được; muốn quay lại thì chọn \"Khởi động lại vào Android\".", d.display_name),
            "Vào Recovery", True,
        ):
            return
        self.batch("rebootrecovery", [d.id], None, "Khởi động vào Recovery")

    def _show_adb_menu(self, d: PhoneDevice):
        ids = self.menu_targets(d)
        n = T(" — {0} máy", len(ids)) if len(ids) > 1 else ""
        presets = [
            ("Thông tin máy", "info", 'echo "Model: $(getprop ro.product.model)"; echo "Android: $(getprop ro.build.version.release) (SDK $(getprop ro.build.version.sdk))"; echo "Serial: $(getprop ro.serialno)"; echo "Bản ROM: $(getprop ro.build.display.id)"', True, None),
            ("Pin & nhiệt độ", "zap", "dumpsys battery | grep -E 'level|temperature|status|powered|health'", True, None),
            ("Bộ nhớ trong", "folder", "df -h /data /sdcard 2>/dev/null", True, None),
            ("RAM", "grid", "grep -E 'MemTotal|MemAvailable' /proc/meminfo", True, None),
            ("IP / WiFi đang kết nối", "wifi", "ip -f inet addr show wlan0 | grep inet; dumpsys wifi | grep -m1 'mWifiInfo' | sed 's/, /\\n/g' | grep -E 'SSID|RSSI|Link speed'", True, None),
            ("Ứng dụng đang mở", "apps", "dumpsys activity activities | grep -m1 -E 'mResumedActivity|topResumedActivity'", True, None),
            ("Danh sách ứng dụng đã cài", "package", "pm list packages -3 | sed 's/package://' | sort", True, None),
            ("Độ phân giải màn hình", "phone", "wm size; wm density", True, None),
            ("Thời gian chạy (uptime)", "refresh", "uptime", True, None),
            None,
            ("Bật WiFi", "wifi", 'svc wifi enable && echo "Đã bật WiFi"', False, None),
            ("Tắt WiFi", "wifioff", 'svc wifi disable && echo "Đã tắt WiFi"', False, "Máy đang nối ADB qua WiFi sẽ mất kết nối."),
            ("Bật dữ liệu di động", "zap", 'svc data enable && echo "Đã bật dữ liệu"', False, None),
            ("Tắt dữ liệu di động", "stop", 'svc data disable && echo "Đã tắt dữ liệu"', False, None),
            ("Dọn bộ nhớ đệm (cache) ứng dụng", "eraser", 'pm trim-caches 999G && echo "Đã dọn cache"', False, None),
            ("Đóng ứng dụng chạy nền", "stop", 'am kill-all && echo "Đã đóng ứng dụng nền"', False, None),
            ("Đặt pin 100% (giả lập)", "zap", 'dumpsys battery set level 100 && echo "Đã đặt pin 100%"', False, None),
            ("Khôi phục pin thật", "refresh", 'dumpsys battery reset && echo "Đã khôi phục pin thật"', False, None),
        ]
        items = []
        for p in presets:
            if p is None:
                items.append(None)
                continue
            label_t, ic, cmd, show, conf = p

            def run(cmd=cmd, conf=conf, label_t=label_t, show=show):
                if conf and not confirm(self, label_t, T(conf) + "\n" + T("Thực hiện trên {0} máy?", len(ids)), "Thực hiện", True):
                    return
                self.batch("shell", ids, {"cmd": cmd}, T(label_t) + n, show)

            items.append((label_t, ic, run))
        items.append(None)
        items.append(("Lệnh tuỳ chỉnh…", "terminal", lambda: self.dlg_shell(ids)))
        items.append(("Khởi động lại máy…", "power", lambda: self._reboot_sel_ids(ids), True))
        show_menu(make_menu(self, items), self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height())))

    # ---------- small actions ----------
    def set_paused(self, ids: list[str], paused: bool):
        if not ids:
            return
        n = self.manager.set_paused(ids, paused)
        self.toast(T("Đã tạm dừng xem {0} máy (vẫn điều khiển được)", n) if paused else T("Đã tiếp tục xem {0} máy", n), "ok")
        self.render_all()

    def rename_device(self, d: PhoneDevice):
        val = self._prompt("Đổi tên máy", T("Tên hiển thị cho #{0} ({1})", d.num, d.model), d.label, d.model)
        if val is None:
            return
        meta = self.store.meta(d.id)
        meta["label"] = val.strip()[:40]
        self.store.save()
        d._meta = meta
        self.render_all()

    def renumber_device(self, d: PhoneDevice):
        val = self._prompt("Đổi số thứ tự", "Số thứ tự mới", str(d.num))
        if val is None:
            return
        try:
            n = int(val.strip())
            if n <= 0:
                raise ValueError
        except ValueError:
            self.toast("Số không hợp lệ", "err")
            return
        meta = self.store.meta(d.id)
        for hw_id, m in self.store.state["devices"].items():
            if hw_id != d.id and isinstance(m, dict) and int(m.get("num") or 0) == n:
                m["num"] = meta.get("num", 0)
                other = self.manager.get(hw_id)
                if other:
                    other._meta = m
        meta["num"] = n
        self.store.state["nextNum"] = max(int(self.store.state.get("nextNum") or 1), n + 1)
        self.store.save()
        d._meta = meta
        self.render_all()

    def renumber_all(self):
        ids = [d.id for d in self.visible_devices() if not d.pending]
        if not ids:
            return
        if not confirm(self, "Đánh số lại", T("Đánh số lại {0} máy theo thứ tự đang hiển thị (1 → {1})?", len(ids), len(ids))):
            return
        for i, hw_id in enumerate(ids, 1):
            self.store.meta(hw_id)["num"] = i
        nums = [int(m.get("num") or 0) for m in self.store.state["devices"].values() if isinstance(m, dict)]
        self.store.state["nextNum"] = max(len(ids) + 1, (max(nums) + 1) if nums else 1)
        self.store.save()
        for d in self.manager.list():
            if not d.pending:
                d._meta = self.store.meta(d.id)
        self.render_all()
        self.toast("Đã đánh số lại", "ok")

    def _prompt(self, title: str, label_text: str, value: str = "", placeholder: str = "") -> str | None:
        d = Dlg(self, title)
        tb = d.add_input(label_text, value, placeholder)
        result = {"v": None}
        d.add_action("Huỷ")

        def save():
            result["v"] = tb.text()
            return True

        d.add_action("Lưu", "Primary", save)
        d.setModal(True)
        tb.setFocus()
        tb.selectAll()
        d.exec()
        return result["v"]

    def _send_clipboard(self):
        v = self.sel_online()
        if not v:
            return
        text = QGuiApplication.clipboard().text()
        if not text:
            self.toast("Không đọc được clipboard", "err")
            return
        from .. import protocol as P

        for d in v:
            s = d.control_session
            if s:
                s.send(P.set_clipboard(text, False))
        self.toast(T("Đã gửi clipboard tới {0} máy", len(v)), "ok")

    def _restart_streams(self, ids: list[str]):
        for hw_id in ids:
            d = self.manager.get(hw_id)
            if d and d.active_addr and not d.pending:
                self.manager.restart_sessions(d)

    def _reboot_one(self, d: PhoneDevice):
        if not confirm(self, "Khởi động lại", T("Khởi động lại máy \"{0}\"?", d.display_name), "Khởi động lại", True):
            return
        self.batch("reboot", [d.id], None, "Khởi động lại")

    def _reboot_selected(self):
        ids = self.sel_ids()
        if ids:
            self._reboot_sel_ids(ids)

    def _reboot_sel_ids(self, ids: list[str]):
        if confirm(self, "Khởi động lại", T("Khởi động lại {0} máy?", len(ids)), "Khởi động lại", True):
            self.batch("reboot", ids, None, "Khởi động lại")

    def to_wifi(self, ids: list[str]):
        if not ids:
            return
        no_root = sum(1 for i in ids if not (self.manager.get(i) and self.manager.get(i).root))
        if no_root > 0 and not confirm(
            self, "USB → WiFi",
            T("{0} máy không root: chuyển WiFi sẽ khởi động lại ADB trên máy. Nếu lúc cho phép gỡ lỗi chưa tick \"Luôn cho phép từ máy tính này\", máy sẽ hỏi uỷ quyền lại (máy không màn hình sẽ mất kết nối). Tiếp tục?", no_root),
            "Chuyển WiFi", True,
        ):
            return
        self.batch("tcpip", ids, None, "USB → WiFi", True)

    def to_usb(self, ids: list[str]):
        if not ids:
            return
        wifi_only = sum(1 for i in ids if not (self.manager.get(i) and self.manager.get(i).has_usb))
        if wifi_only > 0 and not confirm(
            self, "WiFi → USB",
            T("{0} máy chưa cắm cáp USB sẽ mất kết nối cho tới khi cắm cáp. Tiếp tục?", wifi_only),
            "Chuyển về USB", True,
        ):
            return
        self.batch("tousb", ids, None, "WiFi → USB", True)

    def root_adb_wifi(self):
        ids = self.sel_ids()
        if not ids:
            return
        if confirm(self, "ADB WiFi cố định (root)", T("Bật ADB qua WiFi cố định (cổng 5555) trên {0} máy có root? ADB sẽ khởi động lại (mất kết nối vài giây), sau đó có thể kết nối WiFi ngay cả sau khi khởi động lại máy.", len(ids))):
            self.batch("rootadbwifi", ids, None, "ADB WiFi cố định", True)

    def lan_prep_sel(self):
        ids = [i for i in self.sel_ids(quiet=True) if (self.manager.get(i) and self.manager.get(i).has_usb)]
        if not ids:
            self.toast("Hãy chọn các máy đang cắm USB trước", "err")
            return
        no_root = sum(1 for i in ids if not (self.manager.get(i) and self.manager.get(i).root))
        msg = T("Bật ADB qua mạng trên {0} máy đang cắm USB? ADB trên máy khởi động lại 1 lần (mất kết nối vài giây). Sau đó chuyển box sang OTG/LAN là ControlPhone tự kết nối lại qua mạng.", len(ids))
        if no_root > 0:
            msg += "\n\n" + T('{0} máy không root: chỉ giữ tới khi máy khởi động lại, và nếu lúc cho phép gỡ lỗi chưa tick "Luôn cho phép từ máy tính này" thì máy sẽ hỏi uỷ quyền lại.', no_root)
        if not confirm(self, "OTG/LAN", msg, "Bật", no_root > 0):
            return
        if not self.store.settings.get("lanAuto"):
            self.store.settings["lanAuto"] = True
            self.store.save()
            self.toast("Đã bật chế độ OTG/LAN: tự tìm máy trong mạng LAN", "ok", 5000)
        self.batch("lanprep", ids, None, "OTG/LAN: bật ADB qua mạng", True)

    # ================= viewer =================
    def open_viewer(self, device_id: str):
        self._touch = None
        self._drag = None
        self.marquee.hide()
        self.viewer.open(device_id)
        self.viewer.show()
        self.viewer.raise_()
        self._update_visibility()

    def close_viewer(self):
        self.viewer.close()
        self.viewer.hide()
        self._focus_mode = False
        self._attach_viewer(False)
        self._update_visibility()

    def notify_viewer_changed(self):
        if not self.viewer.device_id:
            self._update_visibility()

    def _attach_viewer(self, focus: bool):
        if self.viewer.parentWidget() is not self.body:
            self.viewer.setParent(self.body)
        self.main_col.setVisible(not focus)
        self.body_lay.removeWidget(self.main_col)
        self.body_lay.removeWidget(self.viewer)
        if focus:
            self.viewer.setMinimumWidth(0)
            self.viewer.setMaximumWidth(16777215)
            self.body_lay.addWidget(self.viewer, 1)
        else:
            self.body_lay.addWidget(self.main_col, 1)
            self.body_lay.addWidget(self.viewer, 0)
            total = self.body.width() - (self.sidebar.width() if self.sidebar.isVisible() else 0)
            self.viewer.setFixedWidth(max(380, int(total * 0.45)))
            self.main_col.setMinimumWidth(200)
        self.viewer.setVisible(bool(self.viewer.device_id))

    def apply_focus_mode(self, on: bool):
        on = bool(on or self.single is not None)
        self._focus_mode = on
        self._attach_viewer(on)
        self._update_visibility()

    def viewer_tool(self, act_name: str):
        d = self.manager.get(self.viewer.device_id) if self.viewer.device_id else None
        if not d:
            return
        if not act_name.startswith("@"):
            self.phone_act(self.targets_for(d), act_name)
            return
        if act_name == "@paste":
            text = QGuiApplication.clipboard().text()
            if text:
                self.paste_to_phones(self.targets_for(d), text)
            else:
                self.toast("Clipboard máy tính đang trống (chỉ dán được văn bản)", "err")
        elif act_name == "@shotclip":
            self._shot_to_clipboard(d)
        elif act_name == "@shot":
            self._save_shot(d)

    def viewer_apps(self):
        d = self.manager.get(self.viewer.device_id) if self.viewer.device_id else None
        if d:
            self.dlg_apps([d.id], d.id)

    def viewer_files(self):
        d = self.manager.get(self.viewer.device_id) if self.viewer.device_id else None
        if d:
            self.dlg_files(d)

    def viewer_info(self):
        d = self.manager.get(self.viewer.device_id) if self.viewer.device_id else None
        if d:
            self.dlg_info(d)

    def viewer_scrcpy(self):
        d = self.manager.get(self.viewer.device_id) if self.viewer.device_id else None
        if d:
            self._open_scrcpy(d)

    def _open_scrcpy(self, d: PhoneDevice):
        r = self.actions.launch_scrcpy(d.active_addr, ["--max-size", "1280", "--no-audio"], self.manager.label_of(d))
        self.toast(r[1], "ok" if r[0] else "err")

    def _capture_png(self, d: PhoneDevice) -> bytes:
        png = adb.exec_out(d.active_addr, "screencap -p", 30)
        if len(png) < 100 or png[1] != 0x50:
            raise IOError(T("ảnh không hợp lệ"))
        return png

    def _shot_to_clipboard(self, d: PhoneDevice):
        def work():
            try:
                png = self._capture_png(d)
                img = QImage.fromData(png)
                QTimer.singleShot(0, lambda img=img: (
                    QGuiApplication.clipboard().setImage(img),
                    self.toast("Đã chép ảnh màn hình — dán bằng Ctrl+V", "ok"),
                ))
            except Exception as e:  # noqa: BLE001
                QTimer.singleShot(0, lambda e=e: self.toast(T("Không chép được ảnh vào clipboard: ") + str(e), "err"))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _save_shot(self, d: PhoneDevice):
        try:
            png = self._capture_png(d)
            folder = Path(self.store.settings.get("screenshotDir") or (self.store.data_dir.parent / "screenshots"))
            folder.mkdir(parents=True, exist_ok=True)
            from ..actions import safe_name, stamp

            file = folder / f"{d.num:03d}_{safe_name(d.label or d.model)}_{stamp()}.png"
            file.write_bytes(png)
            self.toast(T("Đã lưu ảnh: {0}", str(file)), "ok", 5000)
        except Exception as e:  # noqa: BLE001
            self.toast(str(e), "err")

    # ================= drag & drop =================
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not files or not self.sel_ids(quiet=True):
            return
        apks = [f for f in files if f.lower().endswith(".apk")]
        others = [f for f in files if os.path.isfile(f) and f not in apks]
        if apks:
            self.install_apks(apks, None)
        if others:
            self.dlg_push(others, None)

    def open_url(self, url: str):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        if url.startswith("/"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(url))
        else:
            QDesktopServices.openUrl(QUrl(url))
