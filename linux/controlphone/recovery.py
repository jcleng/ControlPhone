"""Recovery (TWRP...) session: runs the native helper (native/recovery/cprec) on the phone over `adb exec:`
to stream the framebuffer and inject touch/keys when no Android runtime is available.
Ported from native/ControlPhone/Recovery/RecoverySession.cs."""
from __future__ import annotations

import socket
import struct
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from . import adb
from . import protocol as P
from .decoder import FrameBuffer
from .store import REPO_ROOT

KEY_POWER = 116
KEY_VOLUME_UP = 115
KEY_VOLUME_DOWN = 114
KEY_HOME = 102
KEY_BACK = 158


def helper_path(arm64: bool) -> Path:
    name = "cprec-arm64" if arm64 else "cprec-arm"
    candidates = [
        REPO_ROOT / "native" / "recovery" / name,
        Path(__file__).resolve().parent / "recovery" / name,
    ]
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


def decode_rle(rle: bytes, n: int, w: int, h: int) -> np.ndarray | None:
    """RLE (n, b, g, r) -> BGRA HxWx4 array. None if malformed."""
    if n % 4 != 0 or not rle:
        return None
    arr = np.frombuffer(rle[:n], dtype=np.uint8).reshape(-1, 4)
    counts = arr[:, 0].astype(np.int32)
    total = int(counts.sum())
    if total != w * h or (counts == 0).any():
        return None
    pixels = np.repeat(arr[:, 1:4], counts, axis=0)  # B, G, R
    out = np.empty((w * h, 4), dtype=np.uint8)
    out[:, :3] = pixels
    out[:, 3] = 255
    return out.reshape(h, w, 4)


class RecoverySession:
    def __init__(self, addr: str):
        self.addr = addr
        self.output = FrameBuffer()
        self.hq_output = FrameBuffer()
        self.screen_w = 0
        self.screen_h = 0
        self.touch_mode = 0
        self.has_keys = False
        self.name = "Recovery"
        self.device = ""
        self.running = False
        self.closed = False
        self.frames = 0
        self.on_ended: Callable[[str], None] | None = None
        self.on_info_changed: Callable[[], None] | None = None
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._uinput_asked = False
        self._close_lock = threading.Lock()

    def start(self) -> None:
        info = adb.shell(
            self.addr,
            "echo \"ARCH=$(uname -m)\"; echo \"TWRP=$(getprop ro.twrp.version)\"; echo \"DEV=$(getprop ro.product.device)\"",
            10.0,
        )

        def val(k: str) -> str:
            import re

            m = re.search(k + r"=(\S*)", info)
            return m.group(1) if m else ""

        twrp = val("TWRP")
        if twrp:
            self.name = "TWRP " + twrp
        self.device = val("DEV")
        arch = val("ARCH")
        arm64 = "64" in arch
        if arch and not arm64 and not arch.startswith("arm"):
            raise IOError(f"Recovery trên CPU {arch} chưa được hỗ trợ")
        local = helper_path(arm64)
        if not local.is_file():
            raise IOError("Thiếu tệp " + str(local))
        if self.closed:
            raise RuntimeError("session closed")
        remote = "/tmp/cprec"
        code, out = adb.run([*adb.sel(self.addr), "push", str(local), remote], 30)
        if code != 0:
            raise IOError("Không đẩy được helper lên máy: " + out)
        adb.shell(self.addr, "chmod 755 " + remote, 8.0)
        if self.closed:
            raise RuntimeError("session closed")
        sock = adb.open_service(self.addr, f"exec:{remote} stream 1600 120", 15.0)
        self._sock = sock
        self.running = True
        threading.Thread(target=self._read_loop, name="recovery-" + self.addr, daemon=True).start()

    def _read_loop(self) -> None:
        reason = "recovery đóng kết nối"
        sock = self._sock
        try:
            assert sock is not None

            def recv_exact(n: int) -> bytes:
                buf = bytearray()
                while len(buf) < n:
                    d = sock.recv(n - len(buf))
                    if not d:
                        raise ConnectionError("closed")
                    buf.extend(d)
                return bytes(buf)

            while not self.closed:
                head = recv_exact(12)
                tag = head[:4]
                if tag == b"CPI1":
                    self.screen_w, self.screen_h = struct.unpack("<HH", head[4:8])
                    self.touch_mode = head[8]
                    self.has_keys = head[9] != 0
                    if self.touch_mode == 0 and not self._uinput_asked:
                        self._uinput_asked = True
                        self._send_cmd(b"U", 0, 0, 0)
                    if self.on_info_changed:
                        self.on_info_changed()
                    continue
                if tag != b"CPF1":
                    # helper reported an error as text on the shared stream
                    try:
                        sock.settimeout(0.3)
                        rest = sock.recv(400)
                    except OSError:
                        rest = b""
                    reason = (head + rest).decode("utf-8", "replace").replace("CPREC_ERR", "").strip()
                    if "fb:" in reason:
                        reason = "Không đọc được màn hình của recovery này (" + reason + ")"
                    break
                w, h, ln = struct.unpack("<HHI", head[4:12])
                if w <= 0 or h <= 0 or ln <= 0 or ln > w * h * 4 or (ln & 3) != 0:
                    reason = "dữ liệu khung hình không hợp lệ"
                    break
                rle = recv_exact(ln)
                arr = decode_rle(rle, ln, w, h)
                if arr is None:
                    reason = "dữ liệu khung hình không hợp lệ"
                    break
                self.output.publish(arr)
                self.hq_output.publish(arr)
                self.frames += 1
        except Exception:  # noqa: BLE001
            pass
        self.close(reason)

    def _send_cmd(self, cmd: bytes, a: int, x: int, y: int) -> bool:
        sock = self._sock
        if sock is None or self.closed:
            return False
        x = max(0, min(65535, int(x)))
        y = max(0, min(65535, int(y)))
        payload = cmd[:1] + bytes([a & 0xFF]) + struct.pack("<HHH", x, y, 0)
        try:
            with self._send_lock:
                sock.sendall(payload)
            return True
        except OSError:
            return False

    def touch(self, action: int, nx: float, ny: float) -> bool:
        if action == P.ACTION_DOWN:
            a = 0
        elif action == P.ACTION_UP:
            a = 2
        else:
            a = 1
        nx = max(0.0, min(1.0, nx))
        ny = max(0.0, min(1.0, ny))
        return self._send_cmd(b"T", a, round(nx * 65535), round(ny * 65535))

    def key(self, linux_code: int, down: bool) -> bool:
        return self._send_cmd(b"K", 1 if down else 0, linux_code, 0)

    def key_press(self, linux_code: int) -> None:
        self.key(linux_code, True)
        self.key(linux_code, False)

    def swipe(self, x1: float, y1: float, x2: float, y2: float, steps: int = 16, step_ms: int = 20) -> None:
        self.touch(P.ACTION_DOWN, x1, y1)
        for i in range(1, steps + 1):
            time.sleep(step_ms / 1000.0)
            self.touch(P.ACTION_MOVE, x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
        time.sleep(0.04)
        self.touch(P.ACTION_UP, x2, y2)

    def close(self, reason: str = "dừng") -> None:
        with self._close_lock:
            if self.closed:
                return
            self.closed = True
        self.running = False
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self.on_ended:
            try:
                self.on_ended(reason)
            except Exception:  # noqa: BLE001
                pass
