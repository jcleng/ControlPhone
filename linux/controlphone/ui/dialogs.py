"""Dialogs: settings, scan, pair, OTG, diagnostics, text, URL, shell, brightness, apps, files, info, groups, donate, task results."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import adb
from ..actions import fmt_size
from ..i18n import T
from .widgets import Dlg, btn, confirm, icon, icon_btn, label, make_menu, result_row, show_menu


class DialogsMixin:
    """Mixin for MainWindow providing all dialog methods."""

    # ---------------- text / URL / shell / brightness ----------------
    def dlg_text(self):
        targets = self.sel_online()
        if not targets:
            return
        d = Dlg(self, T("Gửi văn bản tới {0} máy", len(targets)))
        tb = d.add_input("Nội dung (hỗ trợ tiếng Việt, emoji). Hãy chạm vào ô nhập trên điện thoại trước.", "", "", multiline=True)
        enter = d.add_check("Nhấn Enter sau khi gửi")
        d.add_note("Văn bản được dán qua clipboard nên gõ được mọi ký tự có dấu.")
        d.add_action("Đóng")

        def send():
            if not tb.toPlainText():
                return False
            self.paste_to_phones(self.sel_online(), tb.toPlainText(), enter.isChecked())
            return False

        d.add_action("Gửi", "Primary", send, "type")
        d.show()
        tb.setFocus()

    def dlg_url(self):
        ids = self.sel_ids()
        if not ids:
            return
        d = Dlg(self, T("Mở URL trên {0} máy", len(ids)))
        tb = d.add_input("Đường dẫn", "", "https://...")
        d.add_action("Huỷ")

        def go():
            u = tb.text().strip()
            if not u:
                return False
            if not re.match(r"^[a-z][\w+.-]*:", u, re.I):
                u = "https://" + u
            self.batch("url", self.sel_ids(), {"url": u}, "Mở URL")
            return True

        d.add_action("Mở", "Primary", go)
        d.show()
        tb.setFocus()

    def dlg_shell(self, target_ids: list[str] | None = None):
        ids = target_ids or self.sel_ids()
        if not ids:
            return
        any_root = any((self.manager.get(i) and self.manager.get(i).root) for i in ids)
        hist = self.store.ui.setdefault("shellHist", [])
        d = Dlg(self, T("ADB shell trên {0} máy", len(ids)))
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        cb = QLineEdit()
        cb.setPlaceholderText(T("vd: getprop ro.build.version.release"))
        hist_btn = icon_btn("more", "Lệnh đã dùng", "icon")
        hist_btn.setEnabled(bool(hist))

        def show_hist():
            items = [(h if len(h) <= 90 else h[:90] + "…", "terminal", lambda hh=h: cb.setText(hh)) for h in hist]
            show_menu(make_menu(self, items), hist_btn.mapToGlobal(QPoint(0, hist_btn.height())))

        hist_btn.clicked.connect(show_hist)
        rl.addWidget(cb, 1)
        rl.addWidget(hist_btn)
        d.add_field("Lệnh", row)
        root = d.add_check(
            T("Chạy với quyền root (su -c)") + ("" if any_root else " " + T("— không có máy root")),
            False,
            any_root,
        )
        d.add_note("Kết quả của từng máy sẽ hiện ra khi chạy xong.")
        d.add_action("Huỷ")

        def run():
            cmd = cb.text().strip()
            if not cmd:
                return False
            hist[:] = [cmd] + [x for x in hist if x != cmd]
            del hist[30:]
            self.store.save_ui()
            self.batch(
                "shell", ids, {"cmd": cmd, "root": root.isChecked()},
                "Shell: " + cmd[:40], open_results=True,
            )
            return True

        d.add_action("Chạy", "Primary", run, "terminal")
        d.show()
        cb.setFocus()

    def dlg_brightness(self):
        ids = self.sel_ids()
        if not ids:
            return
        d = Dlg(self, T("Độ sáng ({0} máy)", len(ids)))
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(0, 255)
        sl.setValue(40)
        sl.setFixedWidth(360)
        val = QLabel("40")
        val.setStyleSheet("font-weight: 700;")
        sl.valueChanged.connect(lambda v: val.setText(str(v)))
        rl.addWidget(sl)
        rl.addWidget(val)
        d.add_field("Mức sáng (0–255). Mức thấp giúp tiết kiệm pin khi treo máy.", row)
        d.add_action("Huỷ")
        d.add_action(
            "Áp dụng", "Primary",
            lambda: (self.batch("brightness", self.sel_ids(), {"value": int(sl.value())}, "Độ sáng"), True)[1],
        )
        d.show()

    # ---------------- APK / files ----------------
    def pick_apks(self, ids: list[str] | None):
        files, _ = QFileDialog.getOpenFileNames(self, T("Cài APK"), "", "APK (*.apk *.apks *.xapk);;All (*)")
        if files:
            self.install_apks(files, ids)

    def install_apks(self, files: list[str], target_ids: list[str] | None):
        ids = target_ids if target_ids is not None else self.sel_ids()
        if not ids or not files:
            return
        n = T(" ({0} máy)", len(ids)) if len(ids) > 1 else ""
        for f in files:
            self.batch("install", ids, {"file": f}, T("Cài {0}", os.path.basename(f)) + n)

    def dlg_push(self, pre_files: list[str] | None, target_ids: list[str] | None):
        ids = target_ids if target_ids is not None else self.sel_ids()
        if not ids:
            return
        files = list(pre_files or [])
        d = Dlg(self, T("Gửi tệp tới {0} máy", len(ids)))
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        pick = btn("Chọn tệp…", "file", "", None)
        fl = label("", "muted", wrap=True)

        def show():
            if files:
                fl.setText(", ".join(f"{os.path.basename(f)} ({fmt_size(os.path.getsize(f))})" for f in files if os.path.exists(f)))
            else:
                fl.setText(T("chưa chọn"))

        def choose():
            fs, _ = QFileDialog.getOpenFileNames(self, T("Chọn tệp…"))
            if fs:
                files[:] = fs
                show()

        pick.clicked.connect(choose)
        rl.addWidget(pick)
        rl.addWidget(fl, 1)
        show()
        d.add_field("Tệp", row)
        folder = d.add_input("Thư mục trên điện thoại", self.store.ui.get("pushDir", "/sdcard/Download/"))
        d.add_note("Mẹo: kéo thả tệp bất kỳ vào cửa sổ để gửi nhanh (tệp .apk sẽ được cài đặt).")
        d.add_action("Huỷ")

        def send():
            if not files:
                self.toast("Chưa chọn tệp", "err")
                return False
            dd = folder.text().strip() or "/sdcard/Download/"
            self.store.ui["pushDir"] = dd
            self.store.save_ui()
            for f in files:
                if os.path.exists(f):
                    self.batch("push", ids, {"file": f, "dir": dd, "name": os.path.basename(f)}, T("Gửi {0}", os.path.basename(f)))
            return True

        d.add_action("Gửi", "Primary", send, "upload")
        d.show()

    # ---------------- apps ----------------
    def dlg_apps(self, ids: list[str], source_id: str | None):
        src = self.manager.get(source_id or ids[0])
        if not src or not src.active_addr:
            return

        def target_ids():
            return self.menu_targets(src) if source_id is not None else ids

        d = Dlg(self, "Ứng dụng", 760, 560)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        filter_box = QLineEdit()
        filter_box.setPlaceholderText(T("Lọc hoặc nhập tên gói (vd: com.android.chrome)"))
        open_btn = btn("Mở gói đã nhập", "play", "primary")
        rl.addWidget(filter_box, 1)
        rl.addWidget(open_btn)
        d.add_widget(row)
        d.add_note(
            T("Danh sách lấy từ máy #{0} {1}", src.num, src.display_name)
            + "\n" + T("Áp dụng cho:") + " " + (
                T("{0} máy (đồng bộ)", len(target_ids())) if source_id is not None and len(target_ids()) > 1
                else (T("1 máy") if source_id is not None else T("{0} máy", len(ids)))
            )
        )
        lw = QListWidget()
        lw.setMinimumHeight(360)
        d.add_widget(lw)
        apps: list[str] = []

        def run(op: str, pkg: str):
            tids = target_ids()
            if op == "uninstall" and not confirm(self, "Gỡ cài đặt", T("Gỡ \"{0}\" trên {1} máy?", pkg, len(tids)), "Gỡ", True):
                return
            if op == "clearapp" and not confirm(self, "Xoá dữ liệu", T("Xoá toàn bộ dữ liệu của \"{0}\" trên {1} máy?", pkg, len(tids)), "Xoá", True):
                return
            titles = {"launch": "Mở", "stopapp": "Dừng", "clearapp": "Xoá dữ liệu", "uninstall": "Gỡ"}
            self.batch(op, tids, {"pkg": pkg}, T(titles[op]) + " " + pkg, open_results=op in ("uninstall", "clearapp"))
            if op == "uninstall" and pkg in apps:
                apps.remove(pkg)
                render()

        def render():
            q = filter_box.text().strip().lower()
            lw.clear()
            shown = [a for a in apps if not q or q in a.lower()]
            if not shown:
                lw.addItem(T("Không có ứng dụng (người dùng cài) nào."))
                return
            for a in shown:
                row_w = QWidget()
                hl = QHBoxLayout(row_w)
                hl.setContentsMargins(8, 4, 6, 4)
                hl.addWidget(label(icon("package") + " " + a))
                hl.addStretch(1)
                for text, ic, style, cb in [
                    ("Mở", "play", "", lambda p=a: run("launch", p)),
                    ("Dừng", "stop", "", lambda p=a: run("stopapp", p)),
                    ("Xoá dữ liệu", "eraser", "", lambda p=a: run("clearapp", p)),
                    ("Gỡ", "trash", "danger", lambda p=a: run("uninstall", p)),
                ]:
                    b = btn(text, ic, "", cb)
                    b.setStyleSheet("padding: 1px 7px; min-height: 20px; font-size: 11.5px;")
                    hl.addWidget(b)
                item = QListWidgetItem(lw)
                item.setSizeHint(row_w.sizeHint())
                lw.setItemWidget(item, row_w)

        def open_typed():
            p = filter_box.text().strip()
            if p:
                run("launch", p)

        filter_box.textChanged.connect(render)
        open_btn.clicked.connect(open_typed)
        d.add_action("Đóng", "Primary")
        d.show()

        def load():
            def work():
                try:
                    loaded, err = self.actions.list_apps(src.active_addr), None
                except Exception as e:  # noqa: BLE001
                    loaded, err = [], str(e)

                def done():
                    if err is not None:
                        lw.clear()
                        lw.addItem(err)
                        return
                    apps[:] = loaded
                    render()

                _ui_call(self, done)

            import threading
            threading.Thread(target=work, daemon=True).start()

        load()

    # ---------------- files ----------------
    def dlg_files(self, dev):
        if not dev.active_addr:
            return
        cur = {"path": self.store.ui.get("filesPath", "/sdcard/")}
        d = Dlg(self, T("Tệp — #{0} {1}", dev.num, dev.display_name), 820, 600)
        bar = QWidget()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 8)
        up = icon_btn("up", "Lên thư mục cha", "icon")
        go = icon_btn("refresh", "Làm mới", "icon")
        upl = btn("Tải lên đây", "upload", "primary")
        path = QLineEdit()
        bl.addWidget(up)
        bl.addWidget(path, 1)
        bl.addWidget(go)
        bl.addWidget(upl)
        d.add_widget(bar)
        all_chk = d.add_check(T("Khi tải lên: gửi tới tất cả máy đang chọn ({0}) thay vì chỉ máy này", len(self.selected)))
        lw = QListWidget()
        lw.setMinimumHeight(420)
        d.add_widget(lw)

        def pull(full: str, name: str):
            dest, _ = QFileDialog.getSaveFileName(self, T("Lưu tệp"), name)
            if not dest:
                return

            def work():
                try:
                    data = adb.exec_out(dev.active_addr, "cat " + adb.shell_quote(full), 300)
                    Path(dest).write_bytes(data)
                    _ui_call(self, lambda: self.toast(T("Đã lưu: {0}", dest), "ok"))
                except Exception as e:  # noqa: BLE001
                    _ui_call(self, lambda e=e: self.toast(str(e), "err"))

            import threading
            threading.Thread(target=work, daemon=True).start()

        def delete(full: str):
            if not confirm(self, "Xoá", T("Xoá \"{0}\" trên máy này?", full), "Xoá", True):
                return

            def work():
                try:
                    self.actions.delete_path(dev.active_addr, full)
                    _ui_call(self, lambda: load(cur["path"]))
                except Exception as e:  # noqa: BLE001
                    _ui_call(self, lambda e=e: self.toast(str(e), "err"))

            import threading
            threading.Thread(target=work, daemon=True).start()

        def load(p: str):
            lw.clear()
            lw.addItem(T("Đang tải…"))

            def work():
                try:
                    np, items = self.actions.list_files(dev.active_addr, p)
                except Exception as e:  # noqa: BLE001
                    _ui_call(self, lambda e=e: (lw.clear(), lw.addItem(str(e))))
                    return

                def done():
                    cur["path"] = np
                    self.store.ui["filesPath"] = np
                    self.store.save_ui()
                    path.setText(np)
                    lw.clear()
                    if not items:
                        lw.addItem(T("(Thư mục trống)"))
                        return
                    for it in items:
                        full = np + it["name"]
                        row_w = QWidget()
                        hl = QHBoxLayout(row_w)
                        hl.setContentsMargins(8, 4, 6, 4)
                        if not it["dir"]:
                            b = icon_btn("download", "Tải về", "iconghost",
                                         lambda checked=False, f=full, n=it["name"]: pull(f, n))
                            hl.addWidget(b)
                        b = icon_btn("trash", "Xoá", "iconghost", lambda checked=False, f=full: delete(f))
                        hl.addWidget(b)
                        ic = "folder" if it["dir"] else "file"
                        hl.addWidget(label(icon(ic) + " " + it["name"]))
                        hl.addStretch(1)
                        mt = time.strftime("%Y-%m-%d %H:%M", time.localtime(it["mtime"] / 1000)) if it["mtime"] else ""
                        meta = ("" if it["dir"] else fmt_size(it["size"])) + "   " + mt
                        hl.addWidget(label(meta, "muted"))
                        item = QListWidgetItem(lw)
                        item.setSizeHint(row_w.sizeHint())
                        item.setData(Qt.UserRole, (full + "/") if it["dir"] else "")
                        lw.setItemWidget(item, row_w)

                _ui_call(self, done)

            import threading
            threading.Thread(target=work, daemon=True).start()

        def on_double(item):
            target = item.data(Qt.UserRole)
            if target:
                load(target)

        lw.itemDoubleClicked.connect(on_double)

        def upload_here():
            fs, _ = QFileDialog.getOpenFileNames(d, T("Tải lên đây"))
            if not fs:
                return
            ids = self.sel_ids() if all_chk.isChecked() else [dev.id]
            if not ids:
                return
            for f in fs:
                self.batch("push", ids, {"file": f, "dir": cur["path"], "name": os.path.basename(f)}, T("Gửi {0}", os.path.basename(f)))
            QTimer.singleShot(1500, lambda: load(cur["path"]))

        def go_up():
            p = cur["path"].rstrip("/")
            load(p[: p.rfind("/") + 1] if "/" in p else "/")

        go.clicked.connect(lambda: load(path.text().strip()))
        path.returnPressed.connect(lambda: load(path.text().strip()))
        up.clicked.connect(go_up)
        upl.clicked.connect(upload_here)
        d.add_action("Đóng", "Primary")
        d.show()
        load(cur["path"])

    # ---------------- info ----------------
    def dlg_info(self, dev):
        d = Dlg(self, T("Thông tin #{0}", dev.num), 560, 560)
        grid_w = QWidget()
        grid = QGridLayout(grid_w)
        grid.setContentsMargins(0, 0, 0, 0)
        d.add_widget(grid_w)

        def fill():
            while grid.count():
                it = grid.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            rows = [
                ("Số thứ tự", str(dev.num)),
                ("Tên", dev.label if dev.label else "—"),
                ("Model", f"{dev.manufacturer} {dev.model}"),
                ("Android", f"{dev.android} (SDK {dev.sdk})" if dev.android else ("Recovery" if dev.in_recovery else "—")),
                ("Serial phần cứng", dev.id),
                ("Kết nối", "\n".join(f"{t.upper()}: {a}" for a, t in dev.transports.items())),
                ("Đang dùng", f"{dev.transport.upper()} · {dev.serial}" if dev.transport else "—"),
                ("IP WiFi", dev.ip if dev.ip else "—"),
                ("Pin", f"{dev.battery}%{' ' + T('(đang sạc)') if dev.charging else ''}{f' · {dev.temp}°C' if dev.temp is not None else ''}" if dev.battery is not None else "—"),
                ("Màn hình", "—" if dev.screen_on is None else T("Đang bật" if dev.screen_on else "Đang tắt")),
                ("Root", T("Có" if dev.root else "Không")),
                ("Luồng lưới", f"{dev.video_w}×{dev.video_h}" if dev.video_w > 0 else "—"),
                ("Nhóm", ", ".join(dev.groups) if dev.groups else "—"),
                ("Trạng thái", dev.status + (f" — {T(dev.error)}" if dev.error else "")),
            ]
            for i, (k, v) in enumerate(rows):
                grid.addWidget(label(k, "muted"), i, 0)
                val = QLabel(v)
                val.setWordWrap(True)
                val.setTextInteractionFlags(Qt.TextSelectableByMouse)
                grid.addWidget(val, i, 1)
            grid.setColumnStretch(1, 1)

        fill()
        def refresh():
            self.manager.refresh_info(dev)
            self.toast("Đang cập nhật…")

            def again():
                if d.isVisible():
                    fill()
                    QTimer.singleShot(2500, again)

            QTimer.singleShot(2500, again)

        d.add_action("Cập nhật", "", refresh, "refresh")
        d.add_action("Đóng", "Primary")
        d.show()

    # ---------------- groups ----------------
    def dlg_group(self, ids: list[str], remove: bool):
        if not ids:
            return
        d = Dlg(self, T("Bỏ {0} máy khỏi nhóm", len(ids)) if remove else T("Thêm {0} máy vào nhóm", len(ids)))
        name = d.add_input("Chọn nhóm" if remove else "Chọn nhóm có sẵn hoặc nhập tên nhóm mới", "", "vd: Nhóm A")
        wrap = QWidget()
        wl = QHBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 6)
        for g in self.store.state["groups"]:
            b = btn(g, "tag", "", lambda gg=g: name.setText(gg))
            b.setStyleSheet("padding: 2px 8px; min-height: 22px; font-size: 11.5px;")
            wl.addWidget(b)
        wl.addStretch(1)
        d.add_widget(wrap)
        d.add_action("Huỷ")

        def apply():
            n = name.text().strip()
            if not n:
                return False
            self.group_add(ids, n[:30], remove)
            self.toast(T("Đã bỏ khỏi nhóm") if remove else T("Đã thêm vào nhóm \"{0}\"", n), "ok")
            return True

        d.add_action("Bỏ khỏi nhóm" if remove else "Thêm", "Primary", apply)
        d.show()
        name.setFocus()

    # ---------------- settings ----------------
    def _import_previous(self, owner, from_data_dir):
        from .. import dataimport

        try:
            from_path = Path(from_data_dir).resolve()
            own = Path(self.store.data_dir).resolve()
        except OSError:
            return
        if from_path == own or from_path == own / "data":
            self.toast("Đây chính là thư mục dữ liệu đang dùng", "err")
            return
        if not confirm(
            self, "Nhập dữ liệu từ bản cũ",
            T("Dùng dữ liệu (số thứ tự, tên, nhóm, cài đặt) trong:\n{0}\n\nDữ liệu hiện tại được sao lưu (.before-import-…). ControlPhone sẽ khởi động lại.", str(from_path)),
            "Nhập & khởi động lại",
        ):
            return
        try:
            self.store.suspend_saving()
            # from_data_dir may be the data folder itself or the app folder that contains data/
            src = from_path if (from_path / "config.json").is_file() else from_path / "data"
            dataimport.import_data(src, self.store.data_dir)
        except Exception as e:  # noqa: BLE001
            self.toast(T("Không nhập được dữ liệu: {0}", str(e)), "err", 8000)
            return
        self._restart_in("all")

    def _restart_in(self, mode_args: str):
        import subprocess
        import sys

        cmd = [sys.executable, "-m", "controlphone", "--mode", mode_args, "--data-dir", str(self.store.data_dir)]
        if self.store.ui.get("lang"):
            cmd += ["--lang", str(self.store.ui["lang"])]
        try:
            subprocess.Popen(cmd, env=dict(os.environ), start_new_session=True)
        except OSError as e:
            self.toast(str(e), "err")
            return
        self.close()

    def dlg_settings(self):
        s = self.store.settings
        d = Dlg(self, "Cài đặt", 860, 760)
        pre = QWidget()
        pl = QHBoxLayout(pre)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        d.add_field("Chất lượng lưới (xem nhiều máy) — mức nhẹ giúp chạy được 100 máy", pre)

        def num_field(label_text: str, v: int) -> tuple[QLineEdit, QWidget]:
            tb = QLineEdit(str(v))
            return tb, d.field(label_text, tb)

        t_max, f1 = num_field("Độ phân giải tối đa (px cạnh dài)", int(s["thumbMaxSize"]))
        t_br, f2 = num_field("Bitrate (kbps)", int(s["thumbBitRate"]) // 1000)
        t_fps, f3 = num_field("FPS tối đa", int(s["thumbFps"]))
        row3 = QWidget()
        r3 = QHBoxLayout(row3)
        r3.setContentsMargins(0, 0, 0, 0)
        for f in (f1, f2, f3):
            r3.addWidget(f, 1)
        d.add_widget(row3)
        for text_label, mx, br, fps in [
            ("Như Xiaowei (480p/2fps)", 480, 50, 2),
            ("Nhẹ (480p/10fps)", 480, 300, 10),
            ("Cân bằng (480p/15fps)", 480, 600, 15),
            ("Rõ nét (720p/24fps)", 720, 1500, 24),
        ]:
            b = btn(text_label, None, "", lambda mx=mx, br=br, fps=fps: (t_max.setText(str(mx)), t_br.setText(str(br)), t_fps.setText(str(fps))))
            b.setStyleSheet("padding: 2px 8px; min-height: 22px; font-size: 11.5px;")
            pl.addWidget(b)
        pl.addStretch(1)
        d.add_text("Màn hình lớn (1 máy)", "muted", 12)
        h_max, g1 = num_field("Độ phân giải tối đa", int(s["hqMaxSize"]))
        h_br, g2 = num_field("Bitrate (kbps)", int(s["hqBitRate"]) // 1000)
        h_fps, g3 = num_field("FPS tối đa", int(s["hqFps"]))
        row3b = QWidget()
        r3b = QHBoxLayout(row3b)
        r3b.setContentsMargins(0, 0, 0, 0)
        for f in (g1, g2, g3):
            r3b.addWidget(f, 1)
        d.add_widget(row3b)
        pref = QComboBox()
        pref.addItem(T("USB (ổn định hơn)"), "usb")
        pref.addItem("WiFi", "wifi")
        pref.setCurrentIndex(1 if s["preferTransport"] == "wifi" else 0)
        mps, p1 = num_field("Số máy khởi động luồng cùng lúc", int(s["maxParallelStart"]))
        mpj, p2 = num_field("Số máy chạy thao tác cùng lúc (cài APK…)", int(s["maxParallelJobs"]))
        row3c = QWidget()
        r3c = QHBoxLayout(row3c)
        r3c.setContentsMargins(0, 0, 0, 0)
        r3c.addWidget(d.field("Ưu tiên kết nối khi máy có cả USB và WiFi", pref), 2)
        r3c.addWidget(p1, 1)
        r3c.addWidget(p2, 1)
        d.add_widget(row3c)
        shot_dir = QLineEdit(str(s.get("screenshotDir") or ""))
        browse = icon_btn("folder", "", "icon")

        def pick_dir():
            folder = QFileDialog.getExistingDirectory(d, T("Thư mục lưu ảnh chụp"), shot_dir.text())
            if folder:
                shot_dir.setText(folder)

        browse.clicked.connect(pick_dir)
        sd_row = QWidget()
        sdl = QHBoxLayout(sd_row)
        sdl.setContentsMargins(0, 0, 0, 0)
        sdl.addWidget(shot_dir, 1)
        sdl.addWidget(browse)
        d.add_field("Thư mục lưu ảnh chụp", sd_row)
        data_path = QLineEdit(str(self.store.data_dir))
        data_path.setReadOnly(True)
        from .widgets import icon as _ic, icon_btn as _ib, make_menu as _mm, show_menu as _sm
        from ..dataimport import find_previous

        import_btn = _ib("upload", "Nhập dữ liệu từ bản cũ…", "icon")

        def do_import():
            items = []
            for c in find_previous(own_data_dir=self.store.data_dir)[:8]:
                import time as _t

                label_txt = f"{c.dir}  ·  {T('{0} máy', c.phones)}  ·  {_t.strftime('%d/%m %H:%M', _t.localtime(c.modified))}"
                items.append((label_txt, "folder", lambda cd=c: self._import_previous(d, cd)))
            if items:
                items.append(None)
            items.append((T("Chọn tệp config.json khác…"), "file", lambda: pick_other()))
            _sm(_mm(d, items), import_btn.mapToGlobal(QPoint(0, import_btn.height())))

        def pick_other():
            f, _ = QFileDialog.getOpenFileName(d, T("Chọn tệp config.json khác…"), "", "config.json (config.json);;All (*)")
            if f:
                self._import_previous(d, Path(f).parent.parent)

        import_btn.clicked.connect(do_import)
        data_row = QWidget()
        drl = QHBoxLayout(data_row)
        drl.setContentsMargins(0, 0, 0, 0)
        drl.addWidget(data_path, 1)
        drl.addWidget(import_btn)
        d.add_field("Thư mục dữ liệu (số thứ tự, tên, nhóm máy)", data_row)
        sw_enc = d.add_check("Lưới dùng bộ mã hoá phần mềm trên điện thoại (mặc định: bộ mã hoá phần cứng, tự chọn theo danh sách encoder của máy)", bool(s["softwareEncoder"]))
        screen_off = d.add_check("Tự tắt màn hình điện thoại khi kết nối (vẫn xem & điều khiển được, tiết kiệm pin — thoát app màn hình tự bật lại)", bool(s["screenOffOnConnect"]))
        power_on = d.add_check("Đánh thức điện thoại khi kết nối", bool(s["powerOnConnect"]))
        auto_wifi = d.add_check("Tự kết nối lại các máy WiFi đã từng kết nối", bool(s["autoReconnectWifi"]))
        stop_adb = d.add_check("Tắt ADB khi thoát ControlPhone (mặc định tắt: adb vẫn chạy cho các chương trình khác đang dùng điện thoại)", bool(s["killAdbOnExit"]))
        auto_key = d.add_check("ROOT: tự cấy khoá uỷ quyền khi máy kết nối (khỏi hỏi \"Cho phép gỡ lỗi USB\")", bool(s["autoPersistKey"]))
        focus = d.add_check("Khi phóng to 1 máy: ẩn các máy khác và ngừng giải mã / vẽ hình của chúng (vẫn điều khiển đồng bộ)", bool(s["focusViewer"]))
        lan_auto = d.add_check("Chế độ OTG/LAN: tự tìm và kết nối điện thoại trong mạng LAN (box chuyển máy sang cổng mạng, không còn cáp USB tới máy tính); máy root cắm USB lần đầu được tự bật ADB qua mạng", bool(s.get("lanAuto")))
        lan_ports = d.add_input("OTG/LAN: cổng ADB qua mạng cần tìm (vd. 5555, hoặc 5555,15555)", str(s.get("lanPorts") or "5555"))
        d.add_note("\n".join("• " + T(x) for x in [
            "Thay đổi chất lượng lưới sẽ kết nối lại luồng của tất cả máy.",
            "Chuột trên màn hình nhỏ = ngón tay (chạm, vuốt, nhấn giữ).",
            "Chuột phải: menu (Phóng to, Cài APK, Nhập/Xuất tệp, Lệnh ADB, Cài đặt).",
            "Nút bên chuột: Quay lại · Chuột giữa: Home.",
            "Shift + lăn chuột: cuộn trong điện thoại · Alt + kéo: thu phóng 2 ngón.",
            "Ctrl + lăn chuột: phóng to / thu nhỏ các ô điện thoại.",
            "Gõ phím khi trỏ chuột trên ô: chữ được gửi vào máy đó.",
            "Click: chọn 1 máy · Ctrl + click: thêm/bớt máy vào nhóm · Kéo khung: chọn nhiều máy.",
            "Khi chọn từ 2 máy, thao tác trên một máy trong nhóm sẽ tự đồng bộ cho cả nhóm (F3: tắt/bật tạm).",
            "Ctrl + A: chọn tất cả · Esc: bỏ chọn · Ctrl + V: dán vào các máy đang chọn.",
        ]))
        d.add_action("Huỷ")

        def iv(tb: QLineEdit, default: int, lo: int, hi: int) -> int:
            try:
                return max(lo, min(hi, int(tb.text().strip())))
            except ValueError:
                return default

        def save():
            before = (
                s["thumbMaxSize"], s["thumbBitRate"], s["thumbFps"],
                s["powerOnConnect"], s["screenOffOnConnect"], s["softwareEncoder"],
            )
            before_hq = (s["hqMaxSize"], s["hqBitRate"], s["hqFps"])
            pref_before = s["preferTransport"]
            s["thumbMaxSize"] = iv(t_max, 480, 160, 1920)
            s["thumbBitRate"] = iv(t_br, 600, 30, 20000) * 1000
            s["thumbFps"] = iv(t_fps, 15, 1, 60)
            s["hqMaxSize"] = iv(h_max, 1280, 320, 2560)
            s["hqBitRate"] = iv(h_br, 4000, 500, 40000) * 1000
            s["hqFps"] = iv(h_fps, 30, 5, 60)
            s["preferTransport"] = pref.currentData() or "usb"
            s["maxParallelStart"] = iv(mps, 6, 1, 30)
            s["maxParallelJobs"] = iv(mpj, 10, 1, 50)
            if shot_dir.text().strip():
                s["screenshotDir"] = shot_dir.text().strip()
            s["screenOffOnConnect"] = screen_off.isChecked()
            s["powerOnConnect"] = power_on.isChecked()
            s["autoReconnectWifi"] = auto_wifi.isChecked()
            s["killAdbOnExit"] = stop_adb.isChecked()
            s["autoPersistKey"] = auto_key.isChecked()
            s["softwareEncoder"] = sw_enc.isChecked()
            s["focusViewer"] = focus.isChecked()
            s["lanAuto"] = lan_auto.isChecked()
            from ..devices import parse_ports

            s["lanPorts"] = ",".join(str(x) for x in parse_ports(lan_ports.text()))
            self.store.save()
            self.manager.start_limiter.set_n(s["maxParallelStart"])
            after = (
                s["thumbMaxSize"], s["thumbBitRate"], s["thumbFps"],
                s["powerOnConnect"], s["screenOffOnConnect"], s["softwareEncoder"],
            )
            if before != after:
                self.manager.restart_all()
            elif before_hq != (s["hqMaxSize"], s["hqBitRate"], s["hqFps"]) and self.viewer.device_id:
                vd = self.manager.get(self.viewer.device_id)
                if vd:
                    self.manager.release_hq(vd)
                    self.manager.acquire_hq(vd)
            if pref_before != s["preferTransport"]:
                self.manager.reapply_transport_preference()
            if s["lanAuto"]:
                self.manager._lan_discover_async()
            self.toast("Đã lưu cài đặt", "ok")
            return True

        d.add_action("Lưu", "Primary", save)
        d.show()

    # ---------------- connection dialogs ----------------
    def dlg_scan(self):
        from ..devices import local_subnets

        subs = local_subnets()
        d = Dlg(self, "Quét mạng LAN tìm điện thoại", 620, 520)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        sn = QLineEdit(subs[0][2] if subs else "192.168.1")
        sp = QLineEdit("5555")
        sp.setFixedWidth(130)
        f1 = d.field("Dải mạng (3 số đầu)", sn)
        f2 = d.field("Cổng ADB", sp)
        rl.addWidget(f1, 1)
        rl.addWidget(f2, 0)
        d.add_widget(row)
        d.add_note(
            T("Máy tính:") + " " + (" · ".join(f"{x[0]} {x[1]}" for x in subs) if subs else T("không tìm thấy mạng"))
            + "\n" + T("Điện thoại cần bật ADB qua TCP (đã từng \"USB → WiFi\" hoặc root \"ADB WiFi cố định\").")
        )
        result = QWidget()
        rl2 = QVBoxLayout(result)
        rl2.setContentsMargins(0, 0, 0, 0)
        d.add_widget(result)
        d.add_action("Đóng")

        def work():
            try:
                port = int(sp.text().strip()) if sp.text().strip().isdigit() else 5555
            except ValueError:
                port = 5555
            found, results = self.actions.scan(sn.text().strip(), port)
            _ui_call(self, lambda: show_results(found, results))

        def show_results(found: int, results: list):
            while rl2.count():
                it = rl2.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            rl2.addWidget(label(T("Tìm thấy {0} thiết bị mở cổng ADB.", found)))
            for addr, ok, msg in results:
                rl2.addWidget(result_row(ok, addr, msg))

        def start_scan():
            while rl2.count():
                it = rl2.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            rl2.addWidget(label(T("Đang quét 254 địa chỉ…")))
            import threading
            threading.Thread(target=work, daemon=True).start()

        d.add_action_async("Quét", "Primary", lambda: (start_scan(), False)[1], "scan")
        d.show()

    def dlg_pair(self):
        d = Dlg(self, "Ghép nối gỡ lỗi không dây (Android 11+)", 600)
        d.add_note("Trên điện thoại: Tuỳ chọn nhà phát triển → Gỡ lỗi không dây → Ghép nối thiết bị bằng mã ghép nối. Nhập IP:cổng và mã 6 số hiển thị.")
        pa = d.add_input("IP:cổng ghép nối", "", "192.168.1.20:37099")
        pc = d.add_input("Mã ghép nối", "", "123456")
        pk = d.add_input("Sau khi ghép: IP:cổng kết nối (ở màn hình Gỡ lỗi không dây)", "", "192.168.1.20:41234")
        d.add_action("Đóng")

        def do_pair():
            ok, msg = self.actions.pair(pa.text(), pc.text())
            self.toast(msg, "ok" if ok else "err", 6000)
            if ok and pk.text().strip():
                ok2, msg2 = self.actions.connect(pk.text())
                self.toast(msg2, "ok" if ok2 else "err", 6000)
            return ok

        d.add_action_async("Ghép nối & kết nối", "Primary", do_pair)
        d.show()

    def dlg_otg(self):
        first = None
        for i in self.selected:
            first = self.manager.get(i)
            if first:
                break
        usb = next((a for a, t in first.transports.items() if t == "usb"), "") if first else ""
        d = Dlg(self, "Chế độ OTG (giả lập bàn phím/chuột qua USB)", 600)
        d.add_note(
            T("OTG (scrcpy --otg) điều khiển điện thoại qua USB như bàn phím và chuột vật lý, không cần bật Gỡ lỗi USB.") + "\n"
            + T("Không có hình ảnh: hãy nhìn trực tiếp màn hình điện thoại. Hữu ích cho máy chưa bật ADB hoặc bị khoá ADB.")
        )
        osn = d.add_input("Serial USB (để trống nếu chỉ cắm 1 máy)", usb)
        d.add_action("Đóng")

        def go():
            r = self.actions.launch_scrcpy(osn.text().strip() or None, ["--otg"])
            self.toast(r[1], "ok" if r[0] else "err")
            return False

        d.add_action("Mở OTG", "Primary", go, "usb")
        d.show()

    def dlg_diag(self):
        d = Dlg(self, "Chẩn đoán kết nối", 820, 600)
        d.add_note("Nếu thiếu máy: chụp bảng này hoặc bấm Sao chép báo cáo rồi gửi cho tác giả.")
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        d.add_widget(body)
        state = {"report": ""}

        def load():
            while bl.count():
                it = bl.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            r = self.manager.diagnostics()

            def work():
                code, out = adb.run(["version"], 10)
                ver = " ".join(out.splitlines()[:2]).strip()
                _ui_call(self, lambda: fill(r, ver))

            import threading
            threading.Thread(target=work, daemon=True).start()

        def fill(r: dict, ver: str):
            bl.addWidget(label(f"{T('Kết nối ADB')}: {r['adbConnections']}    {T('Máy sẵn sàng')}: {r['deviceConnections']}    {T('Số ô trên màn hình')}: {r['tiles']}    {T('Serial bị trùng')}: {r['dupSerials']}"))
            bl.addWidget(label(adb.ADB_PATH + "\n" + ver, "muted"))
            lw = QListWidget()
            lw.setMinimumHeight(360)
            bl.addWidget(lw)
            for x in r["rows"]:
                row_w = QWidget()
                hl = QHBoxLayout(row_w)
                hl.setContentsMargins(6, 3, 6, 3)
                hl.addWidget(label(icon("check") if x["ok"] else icon("info"), "ok" if x["ok"] else "warn"))
                a = label(x["addr"])
                a.setFixedWidth(230)
                hl.addWidget(a)
                st = label(x["state"] + (" · t" + x["tid"] if x["tid"] else ""), "muted")
                st.setFixedWidth(120)
                hl.addWidget(st)
                tl = label(x["tile"])
                tl.setFixedWidth(40)
                hl.addWidget(tl)
                hl.addWidget(label(T(x["note"]), wrap=False), 1)
                item = QListWidgetItem(lw)
                item.setSizeHint(row_w.sizeHint())
                lw.setItemWidget(item, row_w)
            state["report"] = "\n".join(
                [f"ControlPhone diag — adb={r['adbConnections']} device={r['deviceConnections']} tiles={r['tiles']} dupSerials={r['dupSerials']}", adb.ADB_PATH, ver]
                + [f"{x['addr']}\t{x['state']}\t{x['tid']}\t{x['tile']}\t{x['note']}" for x in r["rows"]]
            )

        d.add_action("Làm mới", "", lambda: (load(), False)[1], "refresh")

        def copy_report():
            QGuiApplication.clipboard().setText(state["report"])
            self.toast("Đã sao chép báo cáo", "ok")
            return False

        d.add_action("Sao chép báo cáo", "", copy_report, "copy")
        d.add_action("Đóng", "Primary")
        load()
        d.show()

    def dlg_donate(self):
        github = "https://github.com/mahiepit/ControlPhone"
        paypal = "https://paypal.me/thaogia"
        evm = "0xd09c2E60cbC8526976C436e316630FA64296E824"
        d = Dlg(self, "Ủng hộ tác giả", 640, 520)
        d.add_text("ControlPhone miễn phí và mã nguồn mở.")
        d.add_text("Nếu phần mềm giúp ích cho bạn, hãy ủng hộ để tác giả có thêm động lực duy trì và phát triển. Cảm ơn bạn!")

        def card(head: str, value: str, url: str | None, note: str | None):
            from PySide6.QtWidgets import QFrame

            f = QFrame()
            f.setObjectName("card")
            lay = QVBoxLayout(f)
            lay.setContentsMargins(14, 12, 14, 12)
            hl = QLabel(head)
            hl.setStyleSheet("font-size: 14px; font-weight: 700;")
            lay.addWidget(hl)
            le = QLineEdit(value)
            le.setReadOnly(True)
            lay.addWidget(le)
            bl = QHBoxLayout()
            if url:
                b = btn("Mở PayPal", "heart", "primary", lambda u=url: self.open_url(u))
                bl.addWidget(b)
            b2 = btn("Sao chép" if url else "Sao chép địa chỉ", "copy", "" if url else "primary",
                     lambda v=value: (QGuiApplication.clipboard().setText(v), self.toast("Đã sao chép", "ok")))
            bl.addWidget(b2)
            bl.addStretch(1)
            lay.addLayout(bl)
            if note:
                lay.addWidget(label(note, "muted", wrap=True))
            d.add_widget(f)

        card("PayPal", paypal, paypal, None)
        card("BNB / ETH", evm, None, "Mạng: BNB Smart Chain (BEP-20) hoặc Ethereum (ERC-20). Hãy kiểm tra đúng mạng trước khi gửi.")
        gh = btn(github.replace("https://", ""), None, "ghost", lambda: self.open_url(github))
        d.add_widget(gh)
        d.add_action("Đóng", "Primary")
        d.show()

    # ---------------- task results ----------------
    def show_task_results(self, task):
        d = Dlg(self, T("{0} — {1}/{2} thành công", task.title, task.ok_count, task.total), 800, 560)
        res = sorted(task.results, key=lambda r: (r.ok, r.name.lower()))
        if not res:
            d.add_text("Không có máy nào.")
        for r in res:
            msg = T(r.msg) if r.msg else T("OK" if r.ok else "Lỗi")
            d.add_widget(result_row(r.ok, r.name, msg))
        if task.op == "screenshot":
            def open_folder():
                folder = Path(self.store.settings.get("screenshotDir") or "")
                folder.mkdir(parents=True, exist_ok=True)
                self.open_url(str(folder))
                return False

            d.add_action("Mở thư mục ảnh", "", open_folder, "folder")
        if task.fail > 0:
            def select_failed():
                self.selected.clear()
                for r in task.results:
                    if not r.ok:
                        self.selected.add(r.id)
                self.refresh_selection()
                return True

            d.add_action("Chọn các máy lỗi", "", select_failed)
        d.add_action("Đóng", "Primary")
        d.show()


# ---------------- helpers for thread -> UI ----------------
def _ui_call(window, fn):
    post = getattr(window, "_post", None)
    if post:
        post(fn)
    else:
        QTimer.singleShot(0, fn)


def _run_on_ui(window, fn):
    _ui_call(window, fn)
