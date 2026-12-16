"""ADB client: talks directly to the adb server socket (127.0.0.1:5037) for shell/exec/transport,
spawning the adb executable only for push/install/connect/pair/tcpip/kill-server (same approach as native C#)."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from .store import REPO_ROOT

ADB_HOST = "127.0.0.1"
try:
    ADB_PORT = int(os.environ.get("ANDROID_ADB_SERVER_PORT", "5037"))
except ValueError:
    ADB_PORT = 5037
VENDOR_DIR = REPO_ROOT / "vendor"


def resolve_adb_path() -> str:
    env = os.environ.get("ADB")
    if env and os.path.exists(env):
        return env
    found = shutil.which("adb")
    if found:
        return found
    for cand in VENDOR_DIR.glob("platform-tools*/adb"):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    for cand in VENDOR_DIR.glob("scrcpy-*/adb"):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return "adb"


ADB_PATH = resolve_adb_path()


def resolve_scrcpy_server() -> Path | None:
    env = os.environ.get("CP_SCRCPY_SERVER")
    if env and Path(env).is_file():
        return Path(env)
    candidates: list[Path] = []
    candidates.extend(sorted(VENDOR_DIR.glob("scrcpy-*/scrcpy-server")))
    candidates.extend(sorted(VENDOR_DIR.glob("scrcpy-server")))
    local = Path(__file__).resolve().parent / "scrcpy-server"
    if local.is_file():
        candidates.append(local)
    for c in candidates:
        if c.is_file():
            return c
    return None


def parse_addr(addr: str) -> tuple[str, str | None]:
    """'serial@t<id>' -> (serial, tid); plain -> (serial, None)."""
    addr = addr or ""
    i = addr.rfind("@t")
    if i > 0:
        tid = addr[i + 2 :]
        if tid.isdigit():
            return addr[:i], tid
    return addr, None


def sel(addr: str) -> list[str]:
    serial, tid = parse_addr(addr)
    return ["-t", tid] if tid else ["-s", serial]


def is_wifi_serial(addr: str) -> bool:
    serial, _ = parse_addr(addr)
    return bool(
        (len(serial) >= 2 and serial[-1].isdigit() and ":" in serial and serial.rsplit(":", 1)[-1].isdigit())
        or "._adb-tls-connect._tcp" in serial
        or serial.startswith("adb-")
    )


def shell_quote(s: str) -> str:
    return "'" + str(s).replace("'", "'\\''") + "'"


def _encode(cmd: str) -> bytes:
    body = cmd.encode("utf-8")
    return f"{len(body):04x}".encode("ascii") + body


def _read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("adb closed connection")
        buf.extend(chunk)
    return bytes(buf)


def _expect_okay(sock: socket.socket) -> None:
    head = _read_exact(sock, 4)
    if head == b"OKAY":
        return
    if head == b"FAIL":
        ln = int(_read_exact(sock, 4).decode("ascii"), 16)
        msg = _read_exact(sock, ln).decode("utf-8", "replace") if ln else ""
        raise ConnectionError(msg or "adb FAIL")
    raise ConnectionError("invalid adb response: " + head.decode("ascii", "replace"))


def open_service(addr: str | None, service: str, timeout: float = 10.0) -> socket.socket:
    """Open an adb service. addr=None for host:* services. Returns a connected socket (timeout cleared)."""
    deadline = time.monotonic() + timeout
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((ADB_HOST, ADB_PORT), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if addr is not None:
            serial, tid = parse_addr(addr)
            sock.settimeout(max(0.1, deadline - time.monotonic()))
            sock.sendall(_encode(f"host:transport-id:{tid}" if tid else f"host:transport:{serial}"))
            _expect_okay(sock)
        sock.settimeout(max(0.1, deadline - time.monotonic()))
        sock.sendall(_encode(service))
        _expect_okay(sock)
        sock.settimeout(None)
        return sock
    except socket.timeout as e:
        if sock:
            sock.close()
        raise TimeoutError(f"adb timeout: {service}") from e
    except Exception:
        if sock:
            sock.close()
        raise


def _read_all(sock: socket.socket, timeout: float | None = None) -> bytes:
    chunks: list[bytes] = []
    if timeout:
        sock.settimeout(timeout)
    try:
        while True:
            try:
                d = sock.recv(65536)
            except socket.timeout as e:
                raise TimeoutError("adb command timed out") from e
            if not d:
                break
            chunks.append(d)
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return b"".join(chunks)


def shell(addr: str, cmd: str, timeout: float = 15.0) -> str:
    sock = open_service(addr, "shell:" + cmd, timeout)
    data = _read_all(sock, timeout)
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def exec_out(addr: str, cmd: str, timeout: float = 30.0) -> bytes:
    sock = open_service(addr, "exec:" + cmd, timeout)
    return _read_all(sock, timeout)


def exec_stream(addr: str, cmd: str) -> socket.socket:
    return open_service(addr, "exec:" + cmd)


_exiting = False


def set_exiting(v: bool = True) -> None:
    global _exiting
    _exiting = v


def run(args: list[str], timeout: float = 60.0) -> tuple[int, str]:
    """Run the adb executable (push / install / connect / pair / tcpip). Returns (code, combined output)."""
    if _exiting and (not args or args[0] != "kill-server"):
        return 1, "ControlPhone is exiting"
    try:
        p = subprocess.run(
            [ADB_PATH, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=max(0.1, timeout),
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return 1, f"adb not found: {ADB_PATH}"
    except subprocess.TimeoutExpired:
        return 1, "adb command timed out"
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    text = out + (("\n" + err) if err and out else err)
    return p.returncode, text


def start_server() -> tuple[int, str]:
    return run(["start-server"], 20)


def pub_key_path() -> str:
    home = os.path.expanduser("~")
    candidates = []
    env_keys = os.environ.get("ANDROID_VENDOR_KEYS")
    if env_keys:
        candidates.extend(env_keys.split(os.pathsep))
    candidates.append(str(Path(home) / ".android" / "adbkey.pub"))
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return ""


def persist_adb_key(addr: str) -> tuple[bool, str]:
    """Copy the PC public key into /data/misc/adb/adb_keys on the phone (needs root)."""
    pub = pub_key_path()
    if not pub:
        return False, "Không thấy khoá adbkey.pub của máy tính"
    try:
        raw = Path(pub).read_text(encoding="utf-8").strip()
    except OSError as e:
        return False, str(e)
    frag = " ".join(raw.split())[0][40:80] if raw else ""
    if not frag:
        return False, "Khoá adbkey.pub không hợp lệ"
    tmp = "/data/local/tmp/.cp_adbkey.pub"
    code, out = run([*sel(addr), "push", pub, tmp], 15)
    if code != 0:
        return False, (out or "push failed").strip()
    sh = (
        "su -c 'mkdir -p /data/misc/adb; touch /data/misc/adb/adb_keys; "
        f"grep -qF {shell_quote(frag)} /data/misc/adb/adb_keys || cat {tmp} >> /data/misc/adb/adb_keys; "
        "chmod 640 /data/misc/adb/adb_keys; chown system:shell /data/misc/adb/adb_keys; "
        "restorecon /data/misc/adb/adb_keys 2>/dev/null; echo CP_OK'"
    )
    try:
        out2 = shell(addr, sh, 15)
    except Exception as e:
        out2 = str(e)
    if "CP_OK" not in out2:
        return False, "Cần root để ghi khoá: " + out2.strip()[:200]
    try:
        chk = shell(addr, "su -c 'cat /data/misc/adb/adb_keys'", 10)
    except Exception:
        chk = ""
    if frag in chk:
        return True, "Đã cấy khoá — máy này sẽ luôn tin máy tính, không hỏi uỷ quyền lại"
    return False, "Ghi khoá không thành công"


def parse_device_list(payload: str) -> list[dict]:
    raw = []
    for line in payload.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        serial = parts[0]
        state = parts[1] if len(parts) > 1 else ""
        tid = ""
        for p in parts:
            if p.startswith("transport_id:"):
                tid = p.split(":", 1)[1]
                break
        raw.append({"serial": serial, "state": state, "tid": tid})
    counts: dict[str, int] = {}
    for x in raw:
        counts[x["serial"]] = counts.get(x["serial"], 0) + 1
    for x in raw:
        x["addr"] = f"{x['serial']}@t{x['tid']}" if counts[x["serial"]] > 1 and x["tid"] else x["serial"]
    return raw


class TrackDevices:
    """host:track-devices-l long-lived connection with auto reconnect."""

    def __init__(self, on_change, on_error=None):
        self.on_change = on_change
        self.on_error = on_error
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="adb-track", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        s = self._sock
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def _loop(self) -> None:
        while not self._stop.is_set():
            sock = None
            try:
                sock = open_service(None, "host:track-devices-l", 8)
                self._sock = sock
                if self._stop.is_set():
                    sock.close()
                    break
                buf = b""
                while not self._stop.is_set():
                    try:
                        d = sock.recv(65536)
                    except OSError:
                        break
                    if not d:
                        break
                    buf += d
                    while len(buf) >= 4:
                        try:
                            ln = int(buf[:4].decode("ascii"), 16)
                        except ValueError:
                            buf = b""
                            break
                        if len(buf) < 4 + ln:
                            break
                        payload = buf[4 : 4 + ln].decode("utf-8", "replace")
                        buf = buf[4 + ln :]
                        try:
                            self.on_change(parse_device_list(payload))
                        except Exception as e:  # noqa: BLE001
                            if self.on_error:
                                self.on_error(e)
            except Exception as e:  # noqa: BLE001
                if not self._stop.is_set() and self.on_error:
                    try:
                        self.on_error(e)
                    except Exception:
                        pass
                if not self._stop.is_set():
                    start_server()
            finally:
                self._sock = None
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
            if not self._stop.is_set():
                self._stop.wait(1.0)


def stop_server_if_unused() -> str:
    """Kill adb server unless another process is connected to it (Linux: inspect /proc/net/tcp)."""
    set_exiting(True)
    if os.environ.get("CP_KEEP_ADB"):
        return "CP_KEEP_ADB set - keeping adb running"
    if os.name != "posix":
        return "keeping adb running"
    port_hex = f"{ADB_PORT:04X}"
    for _ in range(3):
        adb_pid, others = _adb_connections(port_hex)
        if adb_pid is None:
            return "adb already stopped"
        if others:
            names = ", ".join(_proc_name(pid) for pid in others)
            return f"adb is in use by {names} - keeping it running"
        run(["kill-server"], 8)
        time.sleep(1.2)
    return "adb keeps restarting - left running"


def _adb_connections(port_hex: str) -> tuple[int | None, list[int]]:
    """Parse /proc/net/tcp{,6} for listeners on ADB_PORT and established clients. Returns (adb_pid, other_client_pids)."""
    inodes: list[str] = []
    client_inodes: list[str] = []
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(path).read_text(encoding="ascii", errors="ignore").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            f = line.split()
            if len(f) < 10:
                continue
            local, remote, state, inode = f[1], f[2], f[3], f[9]
            laddr, lport = local.split(":")
            raddr, rport = remote.split(":")
            if lport == port_hex and state == "0A":
                inodes.append(inode)
            if rport == port_hex and state == "01":
                client_inodes.append(inode)
    if not inodes:
        return None, []
    # map socket inode -> pid
    inode_pid: dict[str, int] = {}
    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit():
            continue
        fd_dir = pid_dir / "fd"
        try:
            for fd in fd_dir.iterdir():
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                if target.startswith("socket:["):
                    ino = target[8:-1]
                    if ino in inodes or ino in client_inodes:
                        inode_pid[ino] = int(pid_dir.name)
        except OSError:
            continue
    adb_pid = next((inode_pid[i] for i in inodes if i in inode_pid), None)
    mine = os.getpid()
    others = {inode_pid[i] for i in client_inodes if i in inode_pid and inode_pid[i] not in (mine, adb_pid)}
    return adb_pid, sorted(others)


# ---------- other adb servers (ports other than our own) ----------
def host_query(port: int, cmd: str, timeout: float = 3.0) -> str:
    """Send a host:* command to an adb server listening on any port. Empty string for host:kill."""
    sock = socket.create_connection((ADB_HOST, port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        sock.sendall(_encode(cmd))
        _expect_okay(sock)
        if cmd == "host:kill":
            return ""
        head = _read_exact(sock, 4)
        ln = int(head.decode("ascii"), 16)
        return _read_exact(sock, ln).decode("utf-8", "replace") if ln else ""
    finally:
        try:
            sock.close()
        except OSError:
            pass


def find_other_servers() -> list[dict]:
    """Other adb servers (different port) started by other programs and holding phones."""
    res: list[dict] = []
    # list listening TCP sockets on 127.0.0.1:<port>
    listen: dict[int, int] = {}
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(path).read_text(encoding="ascii", errors="ignore").splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            f = line.split()
            if len(f) < 10:
                continue
            laddr, lport_hex = f[1].split(":")
            state = f[3]
            inode = f[9]
            port = int(lport_hex, 16)
            if state != "0A" or port == ADB_PORT:
                continue
            if not (laddr.endswith("0100007F") or laddr.endswith("0000000000000000FFFF00000100007F") or laddr == "00000000"):
                continue
            listen[port] = inode
    if not listen:
        return []
    # map inode -> pid
    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit():
            continue
        try:
            pname = (pid_dir / "comm").read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if pname.lower() != "adb":
            continue
        try:
            fds = list((pid_dir / "fd").iterdir())
        except OSError:
            continue
        hit = None
        for fd in fds:
            try:
                t = os.readlink(fd)
            except OSError:
                continue
            if t.startswith("socket:["):
                ino = t[8:-1]
                for port, linode in listen.items():
                    if ino == linode:
                        hit = port
                        break
            if hit:
                break
        if hit is None:
            continue
        try:
            out = host_query(hit, "host:devices", 3.0)
            serials = [line.split("\t")[0].strip() for line in out.splitlines() if line.strip()]
            if serials:
                try:
                    started = (pid_dir / "stat").stat().st_mtime
                except OSError:
                    started = 0.0
                res.append({"port": hit, "pid": int(pid_dir.name), "started": started, "serials": serials})
        except Exception:  # noqa: BLE001
            continue
    return res


def kill_server_on_port(port: int) -> bool:
    if port == ADB_PORT:
        return False
    try:
        host_query(port, "host:kill", 3.0)
    except Exception:  # noqa: BLE001
        pass
    for _ in range(10):
        time.sleep(0.3)
        try:
            host_query(port, "host:version", 1.0)
        except Exception:  # noqa: BLE001
            return True
    return False


def _proc_name(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip() or f"PID {pid}"
    except OSError:
        return f"PID {pid}"
