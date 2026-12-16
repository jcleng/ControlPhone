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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="controlphone", description="ControlPhone for Linux")
    parser.add_argument("--single", metavar="ADDR", help="only connect/control one phone")
    parser.add_argument("--lang", help="UI language: vi, en, zh-CN, zh-TW, de, fr")
    parser.add_argument("--data-dir", help="data directory (default: <repo>/data or $CP_DATA_DIR)")
    parser.add_argument("--scrcpy-server", help="path to scrcpy-server jar")
    parser.add_argument("--selftest", metavar="DIR", help="render offscreen screenshots with fake devices and exit")
    parser.add_argument("--version", action="version", version=f"ControlPhone {__version__}")
    args = parser.parse_args(argv)

    if args.scrcpy_server:
        resolve_server_path(args.scrcpy_server)

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or os.environ.get("QT_QPA_PLATFORM")):
        print("ControlPhone needs a graphical session (DISPLAY / WAYLAND_DISPLAY).", file=sys.stderr)
        return 2

    store = Store(args.data_dir) if args.data_dir else Store()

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
        from .fakedevices import create_fake_manager, make_fake_actions

        manager = create_fake_manager(store)
        win = MainWindow(store=store, manager=manager, actions=make_fake_actions(manager), single=args.single)
        run_selftest(win, args.selftest)
        return 0

    win = MainWindow(store=store, single=args.single)
    win.showMaximized()
    if args.single:
        # open the viewer for the chosen single device once it comes online
        def try_open_single():
            for d in win.manager.list():
                if d.active_addr == args.single or d.id == args.single or d.serial == args.single:
                    win.open_viewer(d.id)
                    return
            QTimer.singleShot(500, try_open_single)

        QTimer.singleShot(500, try_open_single)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
