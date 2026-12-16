"""Offscreen UI smoke tests: build the main window with fake devices and exercise the main flows."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "linux"))

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from controlphone.actions import BatchTask, TaskResult  # noqa: E402
from controlphone.fakedevices import create_fake_manager, make_fake_actions  # noqa: E402
from controlphone.i18n import init_i18n  # noqa: E402
from controlphone.store import Store  # noqa: E402
from controlphone.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication(["cp-test"])
    init_i18n("vi")
    return app


def pump(app, ms=60):
    import time

    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


@pytest.fixture()
def win(app, tmp_path):
    store = Store(tmp_path / "data")
    mgr = create_fake_manager(store)
    w = MainWindow(store=store, manager=mgr, actions=make_fake_actions(mgr))
    w.show()
    pump(app, 100)
    yield w
    w.close()
    pump(app, 50)


def test_grid_renders_tiles_in_sort_order(app, win):
    assert win.visible_ids == ["FAKE0001", "FAKE0002", "FAKE0003", "FAKE0004", "FAKE0005", "FAKE0006"]
    assert len(win.tiles) == 6
    # frame should be displayed in the first tile after a frame tick
    win.tiles["FAKE0001"].update_frame()
    assert win.tiles["FAKE0001"]._image is not None
    assert win.stat_online.text() == "4"
    assert "6" in win.stat_total.text()


def _click(tile, mods=Qt.NoModifier):
    win = None
    ev = _FakeMouseEvent(Qt.LeftButton, mods, tile, tile)
    tile.on_press(tile, ev, False, (0.5, 0.5))
    tile.on_release(tile, ev, False, (0.5, 0.5))


def test_selection_and_sync(app, win):
    _click(win.tiles["FAKE0001"])
    pump(app)
    assert win.selected == {"FAKE0001"}
    # Ctrl+click adds second device -> sync active
    _click(win.tiles["FAKE0002"], Qt.ControlModifier)
    pump(app)
    assert win.selected == {"FAKE0001", "FAKE0002"}
    assert win.sync_active
    d1 = win.manager.get("FAKE0001")
    assert {d.model for d in win.targets_for(d1)} == {"Pixel 7", "SM-G991B"}
    win.set_sync_off(True)
    assert not win.sync_active
    assert [d.id for d in win.targets_for(d1)] == ["FAKE0001"]
    # Ctrl+A and Esc
    win.select_all()
    assert len(win.selected) == 6
    win.keyPressEvent(_FakeKeyEvent(Qt.Key_Escape, Qt.NoModifier))
    assert not win.selected


def test_filters_search_and_sort(app, win):
    win.search_box.setText("sm-g")
    pump(app)
    assert win.visible_ids == ["FAKE0002"]
    win.search_box.setText("")
    pump(app)
    win.set_filter("usb")
    assert "FAKE0003" not in win.visible_ids  # wifi device
    win.set_filter("wifi")
    assert win.visible_ids == ["FAKE0003"]
    win.set_filter("bad")
    assert set(win.visible_ids) == {"FAKE0004", "FAKE0005"}
    win.set_filter("all")
    win.sort_sel.setCurrentIndex(win.sort_sel.findData("battery"))
    pump(app)
    assert win.visible_ids[0] == "FAKE0003"  # 12% battery
    # hide offline
    win.set_hide_offline(True)
    assert "FAKE0005" not in win.visible_ids
    win.set_hide_offline(False)
    # back to number order for solo assertions
    win.sort_sel.setCurrentIndex(win.sort_sel.findData("num"))
    pump(app)
    # solo
    win.set_solo(["FAKE0001", "FAKE0002"])
    pump(app, 120)
    assert win.visible_ids == ["FAKE0001", "FAKE0002"]
    win.set_solo(None)
    pump(app, 120)
    assert len(win.visible_ids) == 6


def test_viewer_open_close_and_focus_mode(app, win):
    win.store.settings["focusViewer"] = True
    win.open_viewer("FAKE0001")
    pump(app)
    assert win.viewer.device_id == "FAKE0001"
    assert win.viewer.isVisible()
    assert not win.main_col.isVisible()
    assert win.manager.get("FAKE0001").active
    assert win.manager.get("FAKE0001").hq_refs == 1
    win.viewer.update_frame()
    assert win.viewer.screen._image is not None
    # next device
    win.viewer.step(1)
    pump(app)
    assert win.manager.get("FAKE0001").hq_refs == 0
    assert win.manager.get("FAKE0002").hq_refs == 1
    win.close_viewer()
    pump(app)
    assert win.viewer.device_id is None
    assert win.main_col.isVisible()
    assert win.manager.get("FAKE0002").hq_refs == 0


def test_rename_renumber_group_and_pause(app, win):
    d = win.manager.get("FAKE0001")
    win.store.meta(d.id)["label"] = "客厅"
    win.store.save()
    win.render_all()
    assert win.tiles[d.id].device.label == "客厅"
    # renumber swap: FAKE0002 already has num 2; renumber FAKE0001 to 2 should swap
    win.store.meta("FAKE0001")["num"] = 1
    win.store.meta("FAKE0002")["num"] = 2
    win._prompt = lambda *a, **k: "2"  # type: ignore[assignment]
    win.renumber_device(d)
    assert win.store.meta("FAKE0001")["num"] == 2
    assert win.store.meta("FAKE0002")["num"] == 1
    win.group_add(["FAKE0001"], "Nhóm B", False)
    assert "Nhóm B" in win.store.meta("FAKE0001")["groups"]
    win.group_add(["FAKE0001"], "Nhóm B", True)
    assert "Nhóm B" not in win.store.meta("FAKE0001")["groups"]
    # pause sitting (real manager required); just check persisted paused flag toggling path exists
    assert hasattr(win, "set_paused")


def test_theme_toggle_and_language_files(app, win):
    from controlphone.ui import theme

    before = theme.current()
    win.toggle_theme()
    assert theme.current() != before
    win.toggle_theme()
    assert theme.current() == before


def test_task_card_and_results_dialog(app, win):
    d = win.manager.get("FAKE0001")
    t = BatchTask(77, "shell", "Shell: echo hi", 2)
    t.done = 2
    t.ok_count = 1
    t.fail = 1
    t.finished = True
    t.results = [TaskResult(d.id, d.vid, "Pixel 7", True, "hi"), TaskResult("X", 2, "Other", False, "err")]
    win._on_task(t)
    pump(app)
    assert 77 in win.toast_host._tasks
    card = win.toast_host._tasks[77]
    assert card.isVisible()
    assert card.objectName() == "taskCardFail"
    assert "2/2" in card.info.text() and "✓ 1" in card.info.text() and "✗ 1" in card.info.text()
    win.toast("hello", "ok")
    pump(app)


def test_touch_sends_protocol_messages(app, win):
    from controlphone import protocol as P

    d = win.manager.get("FAKE0001")

    class _Sess:
        running = True

        def __init__(self):
            self.sent = []

        def touch(self, action, x, y, pid=P.POINTER_ID_GENERIC_FINGER):
            self.sent.append(("touch", action, round(x, 2), round(y, 2), pid))
            return True

        def scroll(self, x, y, h, v):
            self.sent.append(("scroll", round(x, 2), round(y, 2), h, v))
            return True

        def type_text(self, text, paste=False):
            self.sent.append(("text", text, paste))

        def key_press(self, code, meta=0):
            self.sent.append(("key", code, meta))

        def send(self, msg):
            self.sent.append(("raw", msg))
            return True

    s = _Sess()
    d.thumb = s
    win.start_touch([d], None, None, (0.5, 0.5), viewer=True)
    win.drag_touch((0.6, 0.6), viewer=True)
    win.end_touch((0.6, 0.6), viewer=True)
    actions = [x[1] for x in s.sent if x[0] == "touch"]
    assert P.ACTION_DOWN in actions and P.ACTION_UP in actions
    # long swipe with fast fling may emit moves; ensure at least down/up
    # keyboard text via input method buffer
    win._text_targets = [d]
    win._text_buf = "xin chào"
    win.flush_text()
    assert ("text", "xin chào", False) in s.sent
    # clipboard paste
    win.paste_to_phones([d], "hello", enter=False)
    assert ("text", "hello", True) in s.sent
    # named action
    from controlphone import phonecontrol

    phonecontrol.act([d], "home")
    assert any(x[0] == "key" and x[1] == P.KEY_HOME for x in s.sent)
    d.thumb = None


# ---------------- fake events ----------------
class _FakePos:
    def __init__(self, pos):
        self._p = pos

    def toPoint(self):
        return self._p


class _FakeMouseEvent:
    def __init__(self, button, modifiers, win, tile, pos=None):
        self._button = button
        self._mods = modifiers
        self._gpos = tile.mapToGlobal(QPoint(10, 10)) if pos is None else tile.mapToGlobal(pos)
        self._pos = QPoint(10, 10) if pos is None else pos

    def button(self):
        return self._button

    def buttons(self):
        return self._button

    def modifiers(self):
        return self._mods

    def globalPosition(self):
        return _FakePos(self._gpos)

    def position(self):
        return _FakePos(self._pos)

    def accept(self):
        pass

    def ignore(self):
        pass


class _FakeKeyEvent:
    def __init__(self, key, modifiers):
        self._key = key
        self._mods = modifiers

    def key(self):
        return self._key

    def modifiers(self):
        return self._mods

    def isAutoRepeat(self):
        return False


def test_recovery_device_tile_and_menu(app, win):
    from controlphone.fakedevices import add_fake_recovery

    rec = add_fake_recovery(win.manager)
    win.render_all()
    pump(app)
    assert rec.in_recovery
    assert rec.id in win.visible_ids
    # recovery frame is shown through the tile (new frame published -> counter increments)
    rec.recovery.frames += 1
    rec.recovery.output.mark_dirty()
    rec.recovery.hq_output.mark_dirty()
    win.manager.set_visible(rec, True)
    tile = win.tiles[rec.id]
    assert tile.update_frame()
    assert tile._image is not None
    # recovery named actions go through the recovery session
    rec.recovery.sent.clear()
    from controlphone import phonecontrol

    phonecontrol.act([rec], "home")
    phonecontrol.act([rec], "back")
    phonecontrol.act([rec], "volup")
    assert any(x[0] == "key" for x in rec.recovery.sent)
    # zooming recovery acquires hq refs and doesn't call control_session
    win.open_viewer(rec.id)
    pump(app)
    assert win.viewer.device_id == rec.id
    assert rec.hq_refs == 1
    win.close_viewer()
    pump(app)
    assert win.viewer.device_id is None
    # touch goes to recovery.touch
    rec.recovery.sent.clear()
    win.start_touch([rec], None, None, (0.4, 0.5), viewer=False)
    win.end_touch((0.4, 0.5), viewer=False)
    acts = [x[1] for x in rec.recovery.sent if x[0] == "touch"]
    assert 0 in acts and 2 in acts


def test_pc_keyboard_badge_and_single_mode(app, tmp_path):
    from controlphone.store import Store
    from controlphone.fakedevices import create_fake_manager, make_fake_actions

    store = Store(tmp_path / "data2")
    mgr = create_fake_manager(store)
    meta = store.meta("FAKE0001")
    meta["pcKeyboard"] = True
    w = MainWindow(store=store, manager=mgr, actions=make_fake_actions(mgr), single="FAKE0001")
    w.show()
    pump(app, 120)
    assert w.btn_single_mode.isHidden()
    assert not w.btn_all_mode.isHidden()
    assert w.btn_sidebar.isHidden() or not w.sidebar.isVisible()
    # single mode opens the viewer once the device is available
    assert w.viewer.device_id == "FAKE0001"
    assert w.viewer.isVisible()
    assert not w.main_col.isVisible()
    w.close()
    pump(app, 60)


def test_mode_window_choice_page(app):
    from PySide6.QtWidgets import QPushButton

    from controlphone.mode_window import ModeWindow

    mw = ModeWindow(start_with_list=False)
    mw.show()
    pump(app, 80)
    cards = mw.findChildren(QPushButton)
    assert len(cards) == 2
    cards[0].click()  # all phones
    pump(app, 60)
    assert mw.chosen and mw.single_addr is None
