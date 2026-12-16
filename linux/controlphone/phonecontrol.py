"""Named control actions sent to devices (Home/Back/Power/Unlock/…). Ported from PhoneControl.cs."""
from __future__ import annotations

import threading
import time
from typing import Iterable

from . import protocol as P
from .devices import PhoneDevice
from .recovery import KEY_BACK, KEY_HOME, KEY_POWER, KEY_VOLUME_DOWN, KEY_VOLUME_UP


def act(devices: Iterable[PhoneDevice], name: str) -> None:
    for d in devices:
        rec = getattr(d, "recovery", None)
        if rec is not None:
            act_recovery(rec, name)
            continue
        s = d.control_session
        if not s:
            continue
        if name == "home":
            s.key_press(P.KEY_HOME)
        elif name == "back":
            s.key_press(P.KEY_BACK)
        elif name == "recents":
            s.key_press(P.KEY_APP_SWITCH)
        elif name == "menu":
            s.key_press(P.KEY_MENU)
        elif name == "power":
            s.key_press(P.KEY_POWER)
        elif name == "volup":
            s.key_press(P.KEY_VOLUME_UP)
        elif name == "voldown":
            s.key_press(P.KEY_VOLUME_DOWN)
        elif name == "mute":
            s.key_press(P.KEY_VOLUME_MUTE)
        elif name == "wake":
            s.key_press(P.KEY_WAKEUP)
        elif name == "sleep":
            s.key_press(P.KEY_SLEEP)
        elif name == "enter":
            s.key_press(P.KEY_ENTER)
        elif name == "notif":
            s.send(P.empty(P.TYPE_EXPAND_NOTIFICATION_PANEL))
        elif name == "quick":
            s.send(P.empty(P.TYPE_EXPAND_SETTINGS_PANEL))
        elif name == "collapse":
            s.send(P.empty(P.TYPE_COLLAPSE_PANELS))
        elif name == "rotate":
            s.send(P.empty(P.TYPE_ROTATE_DEVICE))
        elif name == "screenoff":
            s.send(P.set_display_power(False))
        elif name == "screenon":
            s.send(P.set_display_power(True))
        elif name == "copy":
            s.send(P.get_clipboard(1))
        elif name == "getclip":
            s.send(P.get_clipboard(0))
        elif name == "unlock":
            threading.Thread(target=_unlock, args=(s,), daemon=True).start()


def _unlock(s) -> None:
    s.key_press(P.KEY_WAKEUP)
    time.sleep(0.35)
    s.touch(P.ACTION_DOWN, 0.5, 0.85)
    for i in range(1, 9):
        time.sleep(0.016)
        y = 0.85 - 0.55 * i / 8
        s.touch(P.ACTION_UP if i == 8 else P.ACTION_MOVE, 0.5, y)


def act_recovery(r, name: str) -> None:
    """Recovery (TWRP...) only has navigation keys, power/volume and the unlock swipe."""
    if name == "home":
        r.key_press(KEY_HOME)
    elif name == "back":
        r.key_press(KEY_BACK)
    elif name in ("power", "wake", "sleep"):
        r.key_press(KEY_POWER)
    elif name == "volup":
        r.key_press(KEY_VOLUME_UP)
    elif name == "voldown":
        r.key_press(KEY_VOLUME_DOWN)
    elif name == "unlock":
        threading.Thread(target=lambda: r.swipe(0.10, 0.865, 0.93, 0.865), daemon=True).start()
