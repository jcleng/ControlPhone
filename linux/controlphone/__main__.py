"""ControlPhone entry point: python3 -m controlphone [--selftest DIR] [--single ADDR]."""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from . import __version__, adb
from .i18n import LANGS, i18n, init_i18n
from .scrcpy import resolve_server_path
from .store import Store
from .ui import theme
from .ui.main_window import MainWindow


def _detect_lang(store: Store) -> str:
    saved = store.ui.get("lang")
    valid = {c for c, _ in LANGS}
    if saved and saved in valid:
        return saved
    locale = QGuiApplication.systemLocale().name() if hasattr(QGuiApplication, "systemLocale") else ""
    if not locale:
        import locale as _l

        try:
            locale = _l.getlocale()[0] or "en"
        except Exception:  # noqa: BLE001
            locale = "en"
    return i18n.detect(locale)


def run_selftest(win: MainWindow, out_dir: str) -> None:
    """Offscreen screenshot harness: grab main window + key dialogs into out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance()
    # never block on modal dialogs during self-test
    from PySide6.QtWidgets import QMessageBox

    orig_exec = QMessageBox.exec
    QMessageBox.exec = lambda self: 0

    def settle(ms=120):
        end = time.monotonic() + ms / 1000.0
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)

    def grab(widget, name: str):
        settle(150)
        pm = widget.grab()
        pm.save(str(out / f"{name}.png"))

    win.show()
    settle(400)
    print("[selftest] visible ids:", win.visible_ids, flush=True)
    win.store.settings["focusViewer"] = False
    win.open_viewer(win.visible_ids[0] if win.visible_ids else "")
    settle(200)
    win.viewer.update_frame()
    settle(100)
    grab(win, "main_viewer_side")
    win.close_viewer()
    win.store.settings["focusViewer"] = True
    win.open_viewer(win.visible_ids[0] if win.visible_ids else "")
    settle(200)
    win.viewer.update_frame()
    settle(100)
    grab(win, "main_viewer")
    win.close_viewer()
    settle(150)
    grab(win, "main_grid")

    shown_windows = []

    def open_dlg(method, name, *args, wait_ms=250):
        before = {w for w in app.topLevelWidgets()}
        method(*args)
        settle(wait_ms)
        new = [w for w in app.topLevelWidgets() if w not in before and w.isVisible()]
        print(f"[selftest] {name}: {len(new)} window(s)", flush=True)
        for w in new:
            grab(w, name)
            w.close()
        settle(80)

    d0 = win.manager.get(win.visible_ids[0]) if win.visible_ids else None
    if d0 is not None:
        open_dlg(win.dlg_settings, "dlg_settings")
        open_dlg(win.dlg_info, "dlg_info", d0)
        open_dlg(win.dlg_donate, "dlg_donate")
        open_dlg(win.dlg_scan, "dlg_scan", wait_ms=500)
        open_dlg(win.dlg_pair, "dlg_pair")
        open_dlg(win.dlg_diag, "dlg_diag")
        open_dlg(win.dlg_group, "dlg_group", [d0.id], False)
        open_dlg(win.dlg_apps, "dlg_apps", [d0.id], d0.id)
        open_dlg(win.dlg_files, "dlg_files", d0)
        win.selected = {d0.id}
        win.refresh_selection()
        open_dlg(lambda: win.dlg_shell([d0.id]), "dlg_shell")
        open_dlg(lambda: win.dlg_push([__file__], [d0.id]), "dlg_push")
        open_dlg(win.dlg_text, "dlg_text")
        open_dlg(win.dlg_url, "dlg_url")
        open_dlg(win.dlg_brightness, "dlg_brightness")

    # light theme variant
    win.toggle_theme()
    settle(200)
    grab(win, "main_light")
    win.toggle_theme()
    settle(100)
    # task card + toast
    from .actions import BatchTask, TaskResult

    t = BatchTask(99, "shell", "Shell: test", 2)
    t.done, t.ok_count, t.fail = 2, 1, 1
    t.finished = True
    t.results = [TaskResult(d0.id, d0.vid, "tile", True, "ok"), TaskResult("x", 2, "other", False, "err")]
    win._on_task(t)
    win.show_task_results(t)
    settle(200)
    for w in app.topLevelWidgets():
        if w is not win and w.isVisible():
            grab(w, "dlg_task_results")
            w.close()
    win.toast("Self-test OK", "ok", 5000)
    grab(win, "main_task")
    QMessageBox.exec = orig_exec
    win.close()
    settle(150)


def _offer_previous_data(store: Store, app) -> None:
    """First run in a fresh folder: offer data from an older ControlPhone folder found nearby."""
    if store.config_path.exists() or os.environ.get("CP_DATA_DIR"):
        return
    try:
        from .dataimport import find_previous, import_data
        from PySide6.QtWidgets import QMessageBox

        for c in find_previous(own_data_dir=store.data_dir)[:3]:
            import time as _t

            when = _t.strftime("%d/%m/%Y %H:%M", _t.localtime(c.modified))
            msg = (
                f"Tìm thấy dữ liệu của ControlPhone bản cũ:\n{c.dir}\n{c.phones} máy · sửa lần cuối {when}\n\n"
                "Dùng dữ liệu này cho bản mới (giữ số thứ tự, tên, nhóm, cài đặt)?\n\n"
                "Found data from an older ControlPhone (above). Use it for this version (keeps phone numbers, names, groups, settings)?"
            )
            box = QMessageBox()
            box.setWindowTitle("ControlPhone")
            box.setIcon(QMessageBox.Question)
            box.setText(msg)
            yes = box.addButton(QMessageBox.Yes)
            box.addButton(QMessageBox.No)
            box.exec()
            if box.clickedButton() is yes:
                import_data(c.dir, store.data_dir)
                store.load()
                return
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="controlphone", description="ControlPhone for Linux")
    parser.add_argument("--single", metavar="ADDR", help="only connect/control one phone")
    parser.add_argument("--mode", help="start-up mode: all phones, pick one, single <addr>, ask")
    parser.add_argument("rest", nargs="*", help=argparse.SUPPRESS)
    parser.add_argument("--lang", help="UI language: vi, en, zh-CN, zh-TW, de, fr")
    parser.add_argument("--data-dir", help="data directory (default: <repo>/data or $CP_DATA_DIR)")
    parser.add_argument("--scrcpy-server", help="path to scrcpy-server jar")
    parser.add_argument("--selftest", metavar="DIR", help="render offscreen screenshots with fake devices and exit")
    parser.add_argument("--restart", action="store_true", help="internal: started again by ControlPhone after a mode/data change")
    parser.add_argument("--version", action="version", version=f"ControlPhone {__version__}")
    args = parser.parse_args(argv)

    if args.scrcpy_server:
        resolve_server_path(args.scrcpy_server)

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("QT_QPA_PLATFORM")):
        print("ControlPhone needs a graphical session (DISPLAY / WAYLAND_DISPLAY).", file=sys.stderr)
        return 2

    store = Store(args.data_dir) if args.data_dir else Store()
    from . import dataimport

    dataimport.set_store_dir(store.data_dir)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("ControlPhone")
    app.setApplicationVersion(__version__)

    def excepthook(exc_type, exc, tb):
        import traceback

        traceback.print_exception(exc_type, exc, tb)
        try:
            print(f"[CP-UI-ERROR] {exc_type.__name__}: {exc}", flush=True)
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = excepthook

    lang = args.lang or _detect_lang(store)
    init_i18n(lang)

    if args.selftest:
        from .fakedevices import add_fake_recovery, create_fake_manager, make_fake_actions

        manager = create_fake_manager(store)
        add_fake_recovery(manager)
        win = MainWindow(store=store, manager=manager, actions=make_fake_actions(manager), single=args.single)
        run_selftest(win, args.selftest)
        return 0

    if not args.restart:
        _offer_previous_data(store, app)

    single_addr = args.single
    mode = args.mode
    if mode not in (None, "all", "pick", "single", "ask"):
        parser.error(f"invalid --mode {mode!r}")
    if mode == "single" and single_addr is None:
        if args.rest:
            single_addr = args.rest[0]
        else:
            mode = "pick"
    if mode is None:
        mode = "ask" if single_addr is None else "all"
    if mode in ("ask", "pick"):
        from .mode_window import ModeWindow

        mw = ModeWindow(store=store, start_with_list=(mode == "pick"))
        mw.setModal(True)
        mw.exec()
        if not mw.chosen:
            return 0
        single_addr = mw.single_addr

    win = MainWindow(store=store, single=single_addr)
    win.showMaximized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
