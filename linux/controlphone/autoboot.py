"""autoboot: install /system/etc/init/n9autoboot.rc on rooted box phones (no power button) so a phone
that lands in charger mode boots straight into Android. Ported from native/ControlPhone/Core/AutoBoot.cs."""
from __future__ import annotations

import base64
import threading
import time
from pathlib import Path

from . import adb
from .store import Store

RC = (
    "# Boxphone: no power button. If the phone ever lands in charger mode (LPM)\n"
    "# because the cable is plugged in, reboot straight into Android.\n"
    "# Plain \"reboot\" (no reason): the Samsung bootloader treats it as a normal boot.\n"
    "on charger\n"
    "    setprop sys.powerctl reboot\n"
)

SCRIPT = (
    "SRC=${1:-/data/local/tmp/n9autoboot.rc}\n"
    "DST=/system/etc/init/n9autoboot.rc\n"
    "[ -s \"$SRC\" ] || { echo \"FAIL: missing $SRC\"; exit 1; }\n"
    "[ -d /system/etc/init ] || { echo \"FAIL: no /system/etc/init\"; exit 1; }\n"
    "if cmp -s \"$SRC\" \"$DST\" 2>/dev/null; then echo \"OK: da co san\"; exit 0; fi\n"
    "MP=/; grep -q ' /system ' /proc/mounts && MP=/system\n"
    "RW=0; grep \" $MP \" /proc/mounts | grep -qE '[ ,]rw[ ,]' && RW=1\n"
    "[ $RW = 1 ] || mount -o rw,remount $MP || { echo \"FAIL: remount $MP\"; exit 1; }\n"
    "cat \"$SRC\" > \"$DST\" && chmod 644 \"$DST\" && chown 0:0 \"$DST\" && chcon u:object_r:system_file:s0 \"$DST\"\n"
    "sync\n"
    "[ $RW = 1 ] || mount -o ro,remount $MP 2>/dev/null\n"
    "cmp -s \"$SRC\" \"$DST\" && echo \"OK: da cai $(ls -lZ $DST)\" || echo \"FAIL: verify\"\n"
)

_done: set[str] = set()
_running: set[str] = set()
_lock = threading.Lock()


def applies(root: bool, sdk: int) -> bool:
    return bool(root and sdk >= 24)


def done(hw_id: str) -> bool:
    with _lock:
        return hw_id in _done


def _log(text: str, store: Store) -> None:
    try:
        logdir = store.data_dir / "logs"
        logdir.mkdir(parents=True, exist_ok=True)
        with (logdir / "autoboot.log").open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} · {text}\n")
    except OSError:
        pass


def ensure(hw_id: str, addr: str, store: Store) -> tuple[bool, str]:
    with _lock:
        if hw_id in _done:
            return True, "OK: da co san"
        if hw_id in _running:
            return False, "đang cài"
        _running.add(hw_id)
    try:
        b64 = lambda s: base64.b64encode(s.encode("ascii")).decode("ascii")  # noqa: E731
        cmd = (
            f"echo {b64(RC)} | base64 -d > /data/local/tmp/n9autoboot.rc && "
            f"echo {b64(SCRIPT)} | base64 -d > /data/local/tmp/install-autoboot.sh && "
            "su -c 'sh /data/local/tmp/install-autoboot.sh /data/local/tmp/n9autoboot.rc' 2>&1"
        )
        try:
            out = adb.shell(addr, cmd, 30.0)
        except Exception as e:  # noqa: BLE001
            out = "FAIL: " + str(e)
        lines = [x.strip() for x in out.splitlines() if x.strip().startswith(("OK:", "FAIL:"))]
        line = lines[-1] if lines else "FAIL: " + out.strip()
        ok = line.startswith("OK:")
        if ok:
            with _lock:
                _done.add(hw_id)
        if not ok or not line.startswith("OK: da co san"):
            _log(f"{hw_id} ({addr}): {line}", store)
        return ok, line
    finally:
        with _lock:
            _running.discard(hw_id)
