"""One scrcpy-server 5.0 session on a device: video socket (H.264) + control socket.
Ported from native/ControlPhone/Scrcpy/ScrcpySession.cs."""
from __future__ import annotations

import os
import queue
import random
import re
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import adb
from . import protocol as P

SERVER_VERSION = "5.0"
SERVER_REMOTE = "/data/local/tmp/controlphone-server.jar"
CMDLINE_PREFIX = "app_process / com.genymobile.scrcpy.Server "
CMDLINE_BUDGET = 240
SW_ENCODER = "OMX.google.h264.encoder"

_server_path = adb.resolve_scrcpy_server()
SERVER_LOCAL: str = str(_server_path) if _server_path else ""
SERVER_SIZE = os.path.getsize(SERVER_LOCAL) if SERVER_LOCAL else 0

_push_lock = threading.Lock()
_pushes: dict[str, threading.Event] = {}
_hw_enc_lock = threading.Lock()
_hw_encoders: dict[str, str | None] = {}
_default_encoders: dict[str, str] = {}


def resolve_server_path(server_path: str | None = None) -> str | None:
    global SERVER_LOCAL, SERVER_SIZE
    if server_path and os.path.isfile(server_path):
        SERVER_LOCAL = server_path
        SERVER_SIZE = os.path.getsize(server_path)
        return SERVER_LOCAL
    p = adb.resolve_scrcpy_server()
    if p:
        SERVER_LOCAL = str(p)
        SERVER_SIZE = os.path.getsize(p)
        return SERVER_LOCAL
    return SERVER_LOCAL or None


@dataclass
class ScrcpyOptions:
    max_size: int = 480
    bit_rate: int = 600_000
    max_fps: int = 15
    power_on: bool = True
    stay_awake: bool = False
    video: bool = True
    encoder: str | None = None
    prefer_hardware: bool = True
    codec_options: bool = True


def ensure_server_pushed(addr: str) -> None:
    if not SERVER_LOCAL:
        raise FileNotFoundError("Không thấy scrcpy-server (chạy `python3 linux/setup.py` hoặc đặt CP_SCRCPY_SERVER)")
    with _push_lock:
        ev = _pushes.get(addr)
        owner = ev is None
        if owner:
            ev = threading.Event()
            _pushes[addr] = ev
    if not owner:
        ev.wait(130)
        if not ev.is_set():
            raise IOError("Không push được scrcpy-server")
        return
    try:
        size = -1
        try:
            out = adb.shell(
                addr,
                f"rm -f /data/local/tmp/controlphone-????????.jar; stat -c %s {SERVER_REMOTE} 2>/dev/null",
                8,
            )
            try:
                size = int(out.strip().splitlines()[0]) if out.strip() else -1
            except ValueError:
                size = -1
        except Exception:  # noqa: BLE001
            pass
        if size != SERVER_SIZE:
            code, out = adb.run([*adb.sel(addr), "push", SERVER_LOCAL, SERVER_REMOTE], 120)
            if code != 0:
                raise IOError("Không push được scrcpy-server: " + out.strip())
        with _push_lock:
            _pushes.pop(addr, None)
        ev.set()
    except Exception:
        with _push_lock:
            _pushes.pop(addr, None)
        # still release waiters so they retry
        ev.set()
        raise


def forget_pushed(addr: str) -> None:
    with _push_lock:
        _pushes.pop(addr, None)


def is_software_encoder(name: str) -> bool:
    low = name.lower()
    return low.startswith("c2.android.") or low.startswith("omx.google.")


def pick_hardware_encoder(listing: str) -> str | None:
    fallback = None
    for line in listing.splitlines():
        m = re.search(r"--video-codec=h264\s+--video-encoder=(\S+)\s*(?:\((\w+)\))?", line)
        if not m:
            continue
        name = m.group(1)
        if is_software_encoder(name):
            continue
        if m.group(2) == "hw":
            return name
        fallback = fallback or name
    return fallback


def first_h264_encoder(listing: str) -> str | None:
    m = re.search(r"--video-codec=h264\s+--video-encoder=(\S+)", listing)
    return m.group(1) if m else None


def hardware_encoder(addr: str) -> str | None:
    serial = adb.parse_addr(addr)[0]
    with _hw_enc_lock:
        if serial in _hw_encoders:
            return _hw_encoders[serial]
    result = None
    try:
        ensure_server_pushed(addr)
        out = adb.shell(
            addr,
            f"CLASSPATH={SERVER_REMOTE} app_process / com.genymobile.scrcpy.Server "
            f"{SERVER_VERSION} list_encoders=true cleanup=false log_level=info 2>&1",
            15,
        )
        first = first_h264_encoder(out)
        if first:
            _default_encoders[serial] = first
        result = pick_hardware_encoder(out)
    except Exception:  # noqa: BLE001
        result = None
    if result is not None:
        with _hw_enc_lock:
            _hw_encoders[serial] = result
    return result


def build_args(o: ScrcpyOptions, scid: str, enc: str | None, default_enc: str | None) -> tuple[list[str], str | None]:
    codec_opts = (
        ["i-frame-interval:int=20", "repeat-previous-frame-after:long=1000000"]
        if (o.video and o.codec_options)
        else []
    )
    log_level = True
    enc_arg = o.video and enc is not None

    def build() -> list[str]:
        a = [SERVER_VERSION, f"scid={scid}", "audio=false"]
        if o.video:
            a += [f"max_size={o.max_size}", f"video_bit_rate={o.bit_rate}", f"max_fps={o.max_fps}"]
            if enc_arg:
                a.append(f"video_encoder={enc}")
        else:
            a += ["video=false", "send_device_meta=false"]
        a += ["tunnel_forward=true", "clipboard_autosync=false"]
        if not o.power_on:
            a.append("power_on=false")
        if o.stay_awake:
            a.append("stay_awake=true")
        if log_level:
            a.append("log_level=info")
        if codec_opts:
            a.append("video_codec_options=" + ",".join(codec_opts))
        return a

    def fits() -> bool:
        return len(CMDLINE_PREFIX) + len(" ".join(build())) + 1 <= CMDLINE_BUDGET

    if not fits() and "i-frame-interval:int=20" in codec_opts:
        codec_opts.remove("i-frame-interval:int=20")
    if not fits():
        log_level = False
    if not fits() and enc_arg and enc == default_enc:
        enc_arg = False
    if not fits():
        codec_opts.clear()
    if not fits() and enc_arg:
        enc_arg = False
        enc = None
    return build(), (enc if o.video else None)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        d = sock.recv(n - len(buf))
        if not d:
            raise ConnectionError("socket closed")
        buf.extend(d)
    return bytes(buf)


class ScrcpySession:
    """One scrcpy-server session; callbacks are invoked from background threads."""

    # keep-alive across sessions
    _live: set["ScrcpySession"] = set()
    _live_lock = threading.Lock()
    _ka_thread: threading.Thread | None = None

    @classmethod
    def _ensure_keepalive(cls) -> None:
        with cls._live_lock:
            if cls._ka_thread is not None:
                return
            t = threading.Thread(target=cls._keepalive_loop, name="scrcpy-keepalive", daemon=True)
            cls._ka_thread = t
            t.start()

    @classmethod
    def _keepalive_loop(cls) -> None:
        msg = P.text("")
        while True:
            time.sleep(1.0)
            now = time.monotonic()
            with cls._live_lock:
                sessions = list(cls._live)
            for s in sessions:
                with s._io_lock:
                    idle = now - s._last_io
                if s.running and idle >= 0.9 and s.send(msg):
                    s.keep_alives += 1

    def __init__(self, addr: str, opts: ScrcpyOptions,
                 on_packet: Callable[[bool, bool, bytes], None] | None = None,
                 on_size: Callable[[int, int], None] | None = None,
                 on_clipboard: Callable[[str], None] | None = None,
                 on_ended: Callable[[str], None] | None = None,
                 on_cmdline: Callable[[str], None] | None = None):
        self.addr = addr
        self.options = opts
        self.width = 0
        self.height = 0
        self.device_name = ""
        self.running = False
        self.closed = False
        self.bytes_received = 0
        self.packets_received = 0
        self.keep_alives = 0
        self.used_encoder: str | None = None
        self.log_tail: list[str] = []
        self.on_packet = on_packet
        self.on_size = on_size
        self.on_clipboard = on_clipboard
        self.on_ended = on_ended
        self.on_cmdline = on_cmdline

        self._shell_sock: socket.socket | None = None
        self._video_sock: socket.socket | None = None
        self._control_sock: socket.socket | None = None
        self._sendQ: queue.Queue[bytes | None] = queue.Queue()
        self._closed_flag = threading.Event()
        self._last_io = 0.0
        self._io_lock = threading.Lock()
        self._last_reset_at = 0.0
        self._server_exited = False
        self.command_line = ""
        self._writer_thread: threading.Thread | None = None
        self._threads: list[threading.Thread] = []

    # ---------- lifecycle ----------
    def start(self, on_launched: Callable[[], None] | None = None) -> None:
        ensure_server_pushed(self.addr)
        if self.closed:
            raise RuntimeError("session closed")
        scid = f"{random.randint(0, 0x7FFFFFFF):08x}"
        o = self.options
        enc = o.encoder
        if enc is None and o.video and o.prefer_hardware:
            enc = hardware_encoder(self.addr)
        if self.closed:
            raise RuntimeError("session closed")
        serial = adb.parse_addr(self.addr)[0]
        with _hw_enc_lock:
            default_enc = _default_encoders.get(serial)
        args, used_enc = build_args(o, scid, enc, default_enc)
        self.used_encoder = used_enc
        jar = f"/data/local/tmp/controlphone-{scid}.jar"
        cmd = f"cp {SERVER_REMOTE} {jar} && CLASSPATH={jar} {CMDLINE_PREFIX}{' '.join(args)}"
        self.command_line = cmd
        if self.on_cmdline:
            self.on_cmdline(cmd)
        self._shell_sock = adb.open_service(self.addr, "shell:" + cmd, 30.0)
        if on_launched:
            on_launched()
        self._threads.append(threading.Thread(target=self._read_shell_log, name="scrcpy-log", daemon=True))
        self._threads[-1].start()

        socket_name = "localabstract:scrcpy_" + scid
        first: socket.socket | None = None
        for i in range(100):
            if self.closed:
                break
            try:
                s = adb.open_service(self.addr, socket_name, 4.0)
                s.settimeout(3.0)
                try:
                    one = s.recv(1)
                except socket.timeout:
                    one = b""
                if one:
                    s.settimeout(None)
                    first = s
                    break
                s.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.1 if i < 20 else 0.25)
        if first is None:
            tail = " | ".join(self.log_tail[-3:])
            exited = self._server_exited
            self._close("không kết nối được video")
            reason = (
                "scrcpy-server đã thoát trước khi mở kết nối"
                if exited
                else "scrcpy-server không mở kết nối (vẫn chạy nhưng không phản hồi)"
            )
            raise IOError(reason + (f": {tail}" if tail else ""))
        self._ensure_keepalive()
        if not o.video:
            self._control_sock = first
            self._control_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._refresh_screen_size()
            self.running = True
            with self._live_lock:
                self._live.add(self)
            self._last_io = time.monotonic()
            self._start_threads(video=False)
            return
        self._video_sock = first
        self._control_sock = adb.open_service(self.addr, socket_name, 8.0)
        self._control_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.running = True
        with self._live_lock:
            self._live.add(self)
        self._last_io = time.monotonic()
        self._start_threads(video=True)

    def _start_threads(self, video: bool) -> None:
        self._writer_thread = threading.Thread(target=self._writer_loop, name="scrcpy-writer", daemon=True)
        self._writer_thread.start()
        t = threading.Thread(target=self._control_loop, name="scrcpy-control", daemon=True)
        t.start()
        self._threads.append(t)
        if video:
            t = threading.Thread(target=self._video_loop, name="scrcpy-video", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._close("dừng")

    def _close(self, reason: str) -> None:
        if self._closed_flag.is_set():
            return
        self._closed_flag.set()
        self.closed = True
        self.running = False
        with self._live_lock:
            self._live.discard(self)
        try:
            self._sendQ.put_nowait(None)
        except Exception:  # noqa: BLE001
            pass
        for s in (self._video_sock, self._control_sock, self._shell_sock):
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass
        if self.on_ended:
            try:
                self.on_ended(reason)
            except Exception:  # noqa: BLE001
                pass

    # ---------- io loops ----------
    def _refresh_screen_size(self) -> None:
        try:
            out = adb.shell(
                self.addr,
                "dumpsys window displays | grep -m1 -oE 'cur=[0-9]+x[0-9]+'; wm size",
                8,
            )
            m = re.search(r"cur=(\d+)x(\d+)", out) or re.search(r"Override size:\s*(\d+)x(\d+)", out) or re.search(
                r"Physical size:\s*(\d+)x(\d+)", out
            )
            if m:
                self.width, self.height = int(m.group(1)), int(m.group(2))
        except Exception:  # noqa: BLE001
            pass
        if not self.width:
            self.width, self.height = 1080, 2220

    def _read_shell_log(self) -> None:
        try:
            s = self._shell_sock
            assert s is not None
            buf = b""
            while True:
                d = s.recv(4096)
                if not d:
                    break
                buf += d
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    text = line.decode("utf-8", "replace").rstrip("\r")
                    if text:
                        self.log_tail.append(text)
                        if len(self.log_tail) > 30:
                            self.log_tail.pop(0)
        except Exception:  # noqa: BLE001
            pass
        self._server_exited = True
        self._close("server đã thoát")

    def _video_loop(self) -> None:
        try:
            s = self._video_sock
            assert s is not None
            head = _recv_exact(s, 64)
            self.device_name = head.decode("utf-8", "replace").split("\0")[0]
            codec = struct.unpack(">I", _recv_exact(s, 4))[0]
            if codec in (0, 1):
                self._close("thiết bị từ chối luồng video")
                return
            while not self.closed:
                h12 = _recv_exact(s, 12)
                hi = struct.unpack(">I", h12[:4])[0]
                if hi & 0x80000000:
                    self.width, self.height = struct.unpack(">II", h12[4:12])
                    if self.on_size:
                        self.on_size(self.width, self.height)
                    continue
                size = struct.unpack(">I", h12[8:12])[0]
                data = _recv_exact(s, size) if size else b""
                self.bytes_received += size + 12
                self.packets_received += 1
                with self._io_lock:
                    self._last_io = time.monotonic()
                is_config = bool(hi & 0x40000000)
                is_key = bool(hi & 0x20000000)
                if self.on_packet:
                    try:
                        self.on_packet(is_config, is_key, data)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        self._close("video đóng")

    def _control_loop(self) -> None:
        try:
            s = self._control_sock
            assert s is not None
            while not self.closed:
                t = _recv_exact(s, 1)[0]
                if t == 0:  # clipboard
                    ln = struct.unpack(">I", _recv_exact(s, 4))[0]
                    data = _recv_exact(s, ln) if ln else b""
                    if self.on_clipboard:
                        self.on_clipboard(data.decode("utf-8", "replace"))
                elif t == 1:  # ack clipboard (8 bytes)
                    _recv_exact(s, 8)
                elif t == 2:  # uhid output
                    h = _recv_exact(s, 4)
                    ln = struct.unpack(">H", h[2:4])[0]
                    if ln:
                        _recv_exact(s, ln)
                else:
                    break
        except Exception:  # noqa: BLE001
            pass

    def _writer_loop(self) -> None:
        try:
            ctrl = self._control_sock
            assert ctrl is not None
            while True:
                try:
                    m = self._sendQ.get(timeout=1.0)
                except queue.Empty:
                    if self.closed:
                        break
                    continue
                if m is None:
                    break
                batch = [m]
                try:
                    while len(batch) < 1024:
                        batch.append(self._sendQ.get_nowait())
                except queue.Empty:
                    pass
                out = bytearray()
                for i, msg in enumerate(batch):
                    if msg is None:
                        continue
                    if not self._is_stale_move(batch, i):
                        out += msg
                if out:
                    ctrl.sendall(bytes(out))
        except Exception:  # noqa: BLE001
            self._close("control đóng")

    @staticmethod
    def _is_stale_move(batch: list[bytes | None], i: int) -> bool:
        m = batch[i]
        if not m or len(m) != 32 or m[0] != P.TYPE_INJECT_TOUCH_EVENT or m[1] != P.ACTION_MOVE:
            return False
        pid = m[2:10]
        for j in range(i + 1, len(batch)):
            nxt = batch[j]
            if not nxt:
                continue
            if len(nxt) == 32 and nxt[0] == P.TYPE_INJECT_TOUCH_EVENT and nxt[2:10] == pid:
                return nxt[1] == P.ACTION_MOVE
        return False

    # ---------- api ----------
    def send(self, msg: bytes) -> bool:
        if not self.running:
            return False
        with self._io_lock:
            self._last_io = time.monotonic()
        try:
            self._sendQ.put_nowait(msg)
            return True
        except Exception:  # noqa: BLE001
            return False

    def request_key_frame(self) -> None:
        if not self.options.video:
            return
        now = time.monotonic()
        if now - self._last_reset_at < 0.8:
            return
        if self.send(P.empty(P.TYPE_RESET_VIDEO)):
            self._last_reset_at = now

    def touch(self, action: int, nx: float, ny: float, pointer_id: int = P.POINTER_ID_GENERIC_FINGER) -> bool:
        if not self.width or not self.height:
            return False
        x = int(round(max(0.0, min(1.0, nx)) * (self.width - 1)))
        y = int(round(max(0.0, min(1.0, ny)) * (self.height - 1)))
        return self.send(P.touch(action, pointer_id, x, y, self.width, self.height, 0 if action == P.ACTION_UP else 1))

    def scroll(self, nx: float, ny: float, h: float, v: float) -> bool:
        if not self.width or not self.height:
            return False
        x = int(nx * (self.width - 1))
        y = int(ny * (self.height - 1))
        return self.send(P.scroll(x, y, self.width, self.height, h, v))

    def key_press(self, code: int, meta: int = 0) -> None:
        self.send(P.keycode(0, code, 0, meta))
        self.send(P.keycode(1, code, 0, meta))

    def type_text(self, s: str, paste: bool = False) -> None:
        if not s:
            return
        ascii_ok = all(0x20 <= ord(c) <= 0x7E for c in s)
        if ascii_ok and not paste and len(s) <= 300:
            self.send(P.text(s))
        else:
            self.send(P.set_clipboard(s, paste=True))

    @property
    def log_text(self) -> str:
        return f"$ {self.command_line}\n" + "\n".join(self.log_tail[-30:])
