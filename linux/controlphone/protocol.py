"""scrcpy v5.0 control messages (big-endian, matches ControlMessageReader.java)."""
from __future__ import annotations

import struct
import threading

TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TEXT = 1
TYPE_INJECT_TOUCH_EVENT = 2
TYPE_INJECT_SCROLL_EVENT = 3
TYPE_BACK_OR_SCREEN_ON = 4
TYPE_EXPAND_NOTIFICATION_PANEL = 5
TYPE_EXPAND_SETTINGS_PANEL = 6
TYPE_COLLAPSE_PANELS = 7
TYPE_GET_CLIPBOARD = 8
TYPE_SET_CLIPBOARD = 9
TYPE_SET_DISPLAY_POWER = 10
TYPE_ROTATE_DEVICE = 11
TYPE_START_APP = 16
TYPE_RESET_VIDEO = 17
TYPE_SCAN_FILE = 22

POINTER_ID_GENERIC_FINGER = -2
ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

KEY_HOME = 3
KEY_BACK = 4
KEY_DPAD_UP = 19
KEY_DPAD_DOWN = 20
KEY_DPAD_LEFT = 21
KEY_DPAD_RIGHT = 22
KEY_VOLUME_UP = 24
KEY_VOLUME_DOWN = 25
KEY_POWER = 26
KEY_TAB = 61
KEY_SPACE = 62
KEY_ENTER = 66
KEY_DEL = 67
KEY_MENU = 82
KEY_PAGE_UP = 92
KEY_PAGE_DOWN = 93
KEY_ESCAPE = 111
KEY_FORWARD_DEL = 112
KEY_MOVE_HOME = 122
KEY_MOVE_END = 123
KEY_VOLUME_MUTE = 164
KEY_APP_SWITCH = 187
KEY_SLEEP = 223
KEY_WAKEUP = 224

_clip_seq = 1
_clip_lock = threading.Lock()


def keycode(action: int, code: int, repeat: int = 0, meta: int = 0) -> bytes:
    return struct.pack(">BBiii", TYPE_INJECT_KEYCODE, action, code, repeat, meta)


def text(s: str) -> bytes:
    body = s.encode("utf-8")
    return struct.pack(">BI", TYPE_INJECT_TEXT, len(body)) + body


def touch(action: int, pointer_id: int, x: int, y: int, w: int, h: int, pressure: float) -> bytes:
    press = 0xFFFF if pressure >= 1 else int(round(pressure * 0x10000))
    return struct.pack(
        ">BBqiiHHHii",
        TYPE_INJECT_TOUCH_EVENT, action, pointer_id, x, y, w, h, press, 0, 0,
    )


def _to_i16_fixed(v: float) -> int:
    f = max(-1.0, min(1.0, v / 16.0))
    return max(-0x8000, min(0x7FFF, int(round(f * 0x8000))))


def scroll(x: int, y: int, w: int, h: int, h_scroll: float, v_scroll: float) -> bytes:
    return struct.pack(
        ">BiiHHhhI",
        TYPE_INJECT_SCROLL_EVENT, x, y, w, h,
        _to_i16_fixed(h_scroll), _to_i16_fixed(v_scroll), 0,
    )


def empty(msg_type: int) -> bytes:
    return bytes([msg_type])


def get_clipboard(copy_key: int = 0) -> bytes:
    return bytes([TYPE_GET_CLIPBOARD, copy_key])


def set_clipboard(s: str, paste: bool) -> bytes:
    global _clip_seq
    body = s.encode("utf-8")
    with _clip_lock:
        seq = _clip_seq
        _clip_seq += 1
    return struct.pack(">BqBI", TYPE_SET_CLIPBOARD, seq, 1 if paste else 0, len(body)) + body


def set_display_power(on: bool) -> bytes:
    return bytes([TYPE_SET_DISPLAY_POWER, 1 if on else 0])


def start_app(name: str) -> bytes:
    body = name.encode("utf-8")[:255]
    return bytes([TYPE_START_APP, len(body)]) + body


def scan_file(p: str) -> bytes:
    body = p.encode("utf-8")
    return struct.pack(">BI", TYPE_SCAN_FILE, len(body)) + body
