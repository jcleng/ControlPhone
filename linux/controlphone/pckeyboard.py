"""PC input only mode: installs/selects the ControlPhone Keyboard (an invisible IME) so the phone's on-screen
keyboard never appears; keys/text/pastes from the PC go straight into the focused field.
Ported from native/ControlPhone/Core/PcKeyboard.cs."""
from __future__ import annotations

import time
from pathlib import Path

from . import adb
from .store import REPO_ROOT

PACKAGE = "com.controlphone.keyboard"
IME = PACKAGE + "/.PcKeyboard"


def apk_path() -> Path | None:
    import os

    env = os.environ.get("CP_KEYBOARD_APK")
    candidates = []
    if env:
        candidates.append(Path(env))
    candidates.append(REPO_ROOT / "native" / "keyboard" / "ControlPhoneKeyboard.apk")
    candidates.append(Path(__file__).resolve().parent / "ControlPhoneKeyboard.apk")
    for c in candidates:
        if c.is_file():
            return c
    return None


def _sh(addr: str, cmd: str, ms: float = 15.0) -> str:
    try:
        return adb.shell(addr, cmd, ms).strip()
    except Exception:  # noqa: BLE001
        return ""


def current_ime(addr: str) -> str:
    return _sh(addr, "settings get secure default_input_method")


def enable(addr: str) -> tuple[bool, str, str | None]:
    """Turn PC-input mode on. Returns (ok, message, previous keyboard or None)."""
    prev = current_ime(addr)
    if _sh(addr, f"pm path {PACKAGE}") == "":
        apk = apk_path()
        if apk is None:
            return False, "Không thấy ControlPhoneKeyboard.apk", None
        code, out = adb.run([*adb.sel(addr), "install", "-r", str(apk)], 120)
        if "Success" not in out:
            return False, "Không cài được bàn phím: " + out, None
    out = ""
    for _ in range(15):
        out = _sh(addr, f"ime enable {IME} 2>&1")
        if "Unknown input method" not in out:
            break
        time.sleep(1.0)
    if "Unknown input method" in out:
        return False, out, None
    _sh(addr, f"ime set {IME} 2>&1")
    now = current_ime(addr)
    if now != IME:
        return False, "Không chọn được bàn phím: " + now, None
    return True, "Đã tắt bàn phím điện thoại — chỉ nhập từ PC", (None if prev == IME else prev)


def disable(addr: str, prev: str | None) -> tuple[bool, str]:
    enabled = [x.strip() for x in _sh(addr, "ime list -s").splitlines() if x.strip() and x.strip() != IME]
    target = None
    if prev and prev != "null":
        target = prev if prev in enabled else None
    if target is None:
        target = next((x for x in enabled if "voice" not in x.lower()), enabled[0] if enabled else None)
    if target is None:
        return False, "Không có bàn phím nào khác đang bật"
    if target not in enabled:
        _sh(addr, f"ime enable {target} 2>&1")
    _sh(addr, f"ime set {target} 2>&1")
    _sh(addr, f"ime disable {IME} 2>&1")
    now = current_ime(addr)
    if now == target:
        return True, "Đã bật lại bàn phím điện thoại: " + target
    return False, "Không chọn lại được bàn phím: " + now


def ensure(addr: str) -> None:
    if current_ime(addr) != IME:
        enable(addr)
