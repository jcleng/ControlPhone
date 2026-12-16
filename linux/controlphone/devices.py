"""Device model + manager: device merging by hardware serial, transports, scrcpy session lifecycle,
decoders, visibility, info refresh, WiFi auto-reconnect. Ported from native DeviceManager/PhoneDevice."""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import adb
from . import protocol as P
from .decoder import H264Decoder
from .scrcpy import (
    SW_ENCODER,
    ScrcpyOptions,
    ScrcpySession,
    forget_pushed,
)
from .store import Store


class Limiter:
    """Counting semaphore with optional timeout/cancel; simple Python version of the C# SemaphoreSlim."""

    def __init__(self, n: int):
        self.n = max(1, int(n))
        self._cond = threading.Condition()
        self._active = 0

    def set_n(self, n: int) -> None:
        with self._cond:
            self.n = max(1, int(n))
            self._cond.notify_all()

    def acquire(self, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while self._active >= self.n:
                if end is None:
                    self._cond.wait()
                else:
                    left = end - time.monotonic()
                    if left <= 0:
                        return False
                    self._cond.wait(left)
            self._active += 1
            return True

    def release(self) -> None:
        with self._cond:
            self._active = max(0, self._active - 1)
            self._cond.notify()

    def run(self, fn):
        self.acquire()
        try:
            return fn()
        finally:
            self.release()


def parse_ports(s: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"[,\s;]+", (s or "").strip()):
        if part.isdigit():
            p = int(part)
            if 0 < p < 65536 and p not in out:
                out.append(p)
    return out or [5555]


def local_subnets() -> list[tuple[str, str, str]]:
    """[(iface, address, subnet3)] for IPv4 up interfaces, skipping virtual adapters."""
    import socket

    res: list[tuple[str, str, str]] = []
    skip_names = re.compile(r"vEthernet|VirtualBox|VMware|WSL|Hyper-V|Loopback|docker|br-|veth|virbr", re.I)
    try:
        import fcntl
        import struct

        names = os.listdir("/sys/class/net")
    except OSError:
        names = []
    for name in names:
        if skip_names.search(name):
            continue
        try:
            import fcntl
            import struct

            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                ifreq = struct.pack("256s", name.encode()[:15])
                addr = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, ifreq)[20:24])  # SIOCGIFADDR
            finally:
                s.close()
        except Exception:  # noqa: BLE001
            continue
        if addr.startswith("169.254.") or addr == "0.0.0.0":
            continue
        res.append((name, addr, ".".join(addr.split(".")[:3])))
    return res


def local_hosts() -> list[str]:
    """All IPv4 host addresses in the local networks (respecting netmask, up to /22, matching C# LocalHosts)."""
    import socket

    res: set[str] = set()
    try:
        names = os.listdir("/sys/class/net")
    except OSError:
        names = []
    skip_names = re.compile(r"vEthernet|VirtualBox|VMware|WSL|Hyper-V|Loopback|docker|br-|veth|virbr", re.I)
    for name in names:
        if skip_names.search(name):
            continue
        try:
            import fcntl
            import struct

            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                ifreq = struct.pack("256s", name.encode()[:15])
                addr = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, ifreq)[20:24])
                mask = struct.unpack("I", fcntl.ioctl(s.fileno(), 0x891B, ifreq)[20:24])[0]  # SIOCGIFNETMASK
                netmask = socket.inet_ntoa(struct.pack("I", mask))
            finally:
                s.close()
        except Exception:  # noqa: BLE001
            continue
        if addr.startswith("169.254.") or addr == "0.0.0.0":
            continue
        prefix = sum(bin(int(x)).count("1") for x in netmask.split("."))
        prefix = max(22, min(30, prefix))
        ip = struct.unpack(">I", socket.inet_aton(addr))[0]
        m = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF if prefix else 0
        net = ip & m
        bcast = net | (~m & 0xFFFFFFFF)
        for h in range(net + 1, bcast):
            if h != ip:
                res.add(socket.inet_ntoa(struct.pack(">I", h)))
    return sorted(res)


@dataclass
class DeviceMetaView:
    label: str = ""
    num: int = 0
    groups: list[str] = field(default_factory=list)


class PhoneDevice:
    _vid_lock = threading.Lock()
    _vid = 0

    @classmethod
    def next_vid(cls) -> int:
        with cls._vid_lock:
            cls._vid += 1
            return cls._vid

    @classmethod
    def reset_vid(cls) -> None:
        with cls._vid_lock:
            cls._vid = 0

    def __init__(self, hw_id: str):
        self.id = hw_id
        self.vid = self.next_vid()
        self.pending = False
        self.transports: dict[str, str] = {}
        self.active_addr: str | None = None
        # info
        self.model = ""
        self.manufacturer = ""
        self.android = ""
        self.sdk = 0
        self.root = False
        self.android_id = ""
        self.battery: int | None = None
        self.charging = False
        self.temp: float | None = None
        self.ip = ""
        self.screen_on: bool | None = None
        # status
        self.status = "offline"
        self.error = ""
        self.video_w = 0
        self.video_h = 0
        self.has_frame = False
        # session internals (managed from DeviceManager only)
        self.thumb: ScrcpySession | None = None
        self.prev_thumb: ScrcpySession | None = None
        self.hq: ScrcpySession | None = None
        self.thumb_decoder: H264Decoder | None = None
        self.hq_decoder: H264Decoder | None = None
        self.hq_refs = 0
        self.hq_fails = 0
        self.restart_delay_ms = 1000
        self.start_fails = 0
        self.last_start_error = ""
        self.info_busy = False
        self.probe_fails = 0
        self.visible = True
        self.no_sw_encoder = False
        self.no_codec_options = False
        self.restart_generation = 0
        self.restart_timer: threading.Timer | None = None
        self.watching = False
        self.watch_since = 0.0
        self.watch_frames = 0
        self.watch_kf = False
        self.watch_resets = 0
        # ui state
        self.selected = False
        self.active = False
        self._live = True
        self._meta: dict = {}

    # ---------- derived properties ----------
    @property
    def live(self) -> bool:
        return self._live

    @live.setter
    def live(self, v: bool) -> None:
        self._live = v

    @property
    def transport(self) -> str | None:
        if self.active_addr and self.active_addr in self.transports:
            return self.transports[self.active_addr]
        return None

    @property
    def has_usb(self) -> bool:
        return "usb" in self.transports.values()

    @property
    def has_wifi(self) -> bool:
        return "wifi" in self.transports.values()

    @property
    def zoomed(self) -> bool:
        return self.hq_refs > 0

    @property
    def paused(self) -> bool:
        return (not self.pending) and bool(self._meta_cache().get("paused"))

    @property
    def is_online(self) -> bool:
        return self.status == "online"

    def _meta_cache(self) -> dict:
        return getattr(self, "_meta", {})

    @property
    def num(self) -> int:
        if self.pending:
            return 0
        return int(self._meta_cache().get("num") or 0)

    @property
    def label(self) -> str:
        if self.pending:
            return ""
        return str(self._meta_cache().get("label") or "")

    @property
    def groups(self) -> list[str]:
        if self.pending:
            return []
        return list(self._meta_cache().get("groups") or [])

    @property
    def serial(self) -> str:
        if self.active_addr:
            return self.active_addr
        if self.transports:
            return next(iter(self.transports))
        return self.id

    @property
    def display_name(self) -> str:
        if self.label:
            return self.label
        if self.model:
            return self.model
        return self.serial

    @property
    def num_text(self) -> str:
        return "?" if self.pending else f"{self.num:02d}"

    @property
    def battery_text(self) -> str:
        return f"{self.battery}%" if self.battery is not None else ""

    @property
    def battery_kind(self) -> str:
        if self.battery is None:
            return ""
        if self.charging:
            return "chg"
        if self.battery <= 20:
            return "low"
        return ""

    @property
    def overlay_kind(self) -> str:
        if self.pending or self.status == "offline":
            return "err"
        if self.status == "connecting" and self.start_fails >= 3:
            return "err"
        if (self.zoomed or self.paused) and self.is_online:
            return "soft"
        if self.status == "connecting" or not self.has_frame:
            return "spin"
        return "" if self.live else "pause"

    @property
    def control_session(self) -> ScrcpySession | None:
        if self.thumb and self.thumb.running:
            return self.thumb
        if self.prev_thumb and self.prev_thumb.running:
            return self.prev_thumb
        if self.hq and self.hq.running:
            return self.hq
        return None

    @property
    def frames(self):
        if self.thumb_decoder:
            return self.thumb_decoder.output
        return None

    @property
    def hq_frames(self):
        if self.hq_decoder:
            return self.hq_decoder.output
        return None


class DeviceManager:
    def __init__(self, store: Store, bridge, log: Callable[[str, str], None] | None = None,
                 clipboard: Callable[[PhoneDevice, str], None] | None = None):
        self.store = store
        self.bridge = bridge
        self._log = log
        self._clipboard = clipboard
        self.devices: dict[str, PhoneDevice] = {}
        self.by_vid: dict[int, PhoneDevice] = {}
        self.serial_to_id: dict[str, str] = {}
        self.serial_states: dict[str, str] = {}
        self.probing: set[str] = set()
        self.probe_errors: dict[str, str] = {}
        self.last_track: list[dict] = []
        self.dup_count = 0
        self.probe_fails: dict[str, int] = {}
        self.probe_timers: dict[str, threading.Timer] = {}
        self.lock = threading.RLock()
        self.stopping = False
        self.start_limiter = Limiter(int(store.settings.get("maxParallelStart") or 6))
        self.info_limiter = Limiter(8)
        self.probe_limiter = Limiter(8)
        self._tracker: adb.TrackDevices | None = None
        self._info_stop = threading.Event()
        self._key_checked: set[str] = set()
        self._single_addr: str | None = None

    # ---------- logging / change ----------
    def emit_log(self, level: str, msg: str) -> None:
        if self._log:
            self._log(level, msg)

    def changed(self) -> None:
        self.bridge.changed()

    # ---------- start / stop ----------
    def start(self) -> None:
        def boot():
            adb.start_server()
            if self.stopping:
                return
            self._tracker = adb.TrackDevices(
                self._on_track,
                lambda e: self.emit_log("warn", "adb: " + str(e)),
            )
            self._tracker.start()

        threading.Thread(target=boot, name="adb-boot", daemon=True).start()
        threading.Thread(target=self._info_loop, name="cp-info", daemon=True).start()

    def stop(self) -> None:
        self.stopping = True
        self._info_stop.set()
        if self._tracker:
            self._tracker.stop()
        for t in list(self.probe_timers.values()):
            t.cancel()
        with self.lock:
            for d in list(self.devices.values()):
                self._stop_sessions(d)

    def _info_loop(self) -> None:
        while not self._info_stop.wait(20):
            if self.stopping:
                return
            try:
                for d in self._list():
                    if d.active_addr and not d.pending:
                        self.refresh_info(d)
                self._auto_reconnect_wifi()
            except Exception as e:  # noqa: BLE001
                self.emit_log("warn", str(e))

    # ---------- helpers ----------
    def _list(self) -> list[PhoneDevice]:
        with self.lock:
            return list(self.devices.values())

    def list(self) -> list[PhoneDevice]:
        return self._list()

    def get(self, hw_id: str) -> PhoneDevice | None:
        with self.lock:
            return self.devices.get(hw_id)

    def by_vid_get(self, vid: int) -> PhoneDevice | None:
        with self.lock:
            return self.by_vid.get(vid)

    def _add(self, d: PhoneDevice) -> None:
        with self.lock:
            self.devices[d.id] = d
            self.by_vid[d.vid] = d

    def _remove(self, d: PhoneDevice) -> None:
        with self.lock:
            if self.devices.get(d.id) is d:
                del self.devices[d.id]
            self.by_vid.pop(d.vid, None)

    def _meta_refresh(self, d: PhoneDevice) -> None:
        if not d.pending and d.id:
            d._meta = self.store.meta(d.id)

    def is_paused(self, d: PhoneDevice) -> bool:
        if d.pending:
            return False
        meta = self.store.meta(d.id)
        return bool(meta.get("paused")) or self.is_solo_hidden(d)

    def is_solo_hidden(self, d: PhoneDevice) -> bool:
        solo = self.store.state.get("solo")
        return bool(solo and len(solo) and not d.pending and d.id not in solo)

    def label_of(self, d: PhoneDevice) -> str:
        meta = self.store.meta(d.id)
        return f"#{meta.get('num')} {meta.get('label') or d.model or d.id}"

    # ---------- track devices ----------
    def _on_track(self, lst: list[dict]) -> None:
        self.last_track = lst
        serials = [x["serial"] for x in lst]
        self.dup_count = len(lst) - len(set(serials))
        seen = {x.get("addr") or x["serial"]: x["state"] for x in lst}
        removed: list[tuple[str, PhoneDevice]] = []
        with self.lock:
            for serial, hw_id in list(self.serial_to_id.items()):
                if seen.get(serial) != "device":
                    del self.serial_to_id[serial]
                    forget_pushed(serial)
                    d = self.devices.get(hw_id)
                    if d:
                        removed.append((serial, d))
            # pending placeholders no longer present
            for hw_id, d in list(self.devices.items()):
                st = seen.get(d.active_addr) if d.active_addr else None
                keep_error = d.status == "error" and st == "device"
                if d.pending and not keep_error and st != d.status:
                    self.devices.pop(hw_id, None)
                    self.by_vid.pop(d.vid, None)
        for serial, d in removed:
            self._detach(d, serial)
        for x in lst:
            serial = x.get("addr") or x["serial"]
            state = x["state"]
            if state == "device":
                if serial not in self.serial_to_id and serial not in self.probing:
                    threading.Thread(target=self._probe, args=(serial,), daemon=True).start()
            else:
                pid = "pending:" + serial
                with self.lock:
                    d = self.devices.get(pid)
                    if d is None:
                        d = PhoneDevice(pid)
                        d.pending = True
                        d.active_addr = serial
                        d.transports[serial] = "wifi" if adb.is_wifi_serial(serial) else "usb"
                        d.model = serial
                        self._add(d)
                        self._meta_refresh(d)
                    d.status = state
                    if state == "unauthorized":
                        d.error = "Hãy bấm \"Cho phép gỡ lỗi USB\" trên điện thoại"
                    else:
                        d.error = "Thiết bị đang " + state
                self.changed()
        self.serial_states = seen
        self.changed()

    def _probe(self, addr: str) -> None:
        with self.lock:
            if addr in self.probing:
                return
            self.probing.add(addr)
        try:
            text = ""
            last_err: Exception | None = None
            self.probe_limiter.acquire()
            try:
                for _ in range(3):
                    if text:
                        break
                    try:
                        text = adb.shell(
                            addr,
                            "getprop ro.serialno; getprop ro.product.model; getprop ro.product.manufacturer; "
                            "getprop ro.build.version.release; getprop ro.build.version.sdk; "
                            "echo \"SU=$(which su 2>/dev/null)\"; echo \"UID=$(id -u)\"; "
                            "echo \"BOOT=$(getprop sys.boot_completed)\"",
                            20.0,
                        )
                    except Exception as e:  # noqa: BLE001
                        last_err = e
                        time.sleep(1.0)
                if not text:
                    raise last_err or IOError("không đọc được thông tin")
                booting = ("BOOT=" in text) and ("BOOT=1" not in text)
                if not booting:
                    try:
                        text += adb.shell(addr, "echo \"AID=$(settings get secure android_id 2>/dev/null)\"", 15.0)
                    except Exception:  # noqa: BLE001
                        pass
                    if adb.is_wifi_serial(addr):
                        try:
                            text += adb.shell(
                                addr,
                                "echo \"USBSN=$(su -c 'cat /config/usb_gadget/*/strings/0x409/serialnumber "
                                "/sys/class/android_usb/android0/iSerial' 2>/dev/null | head -n1)\"",
                                10.0,
                            )
                        except Exception:  # noqa: BLE001
                            pass
            finally:
                self.probe_limiter.release()
            if self.serial_states.get(addr) != "device":
                return
            if booting:
                self._show_booting(addr)
                return
            self._clear_probe_error(addr)
            lines = [s.strip() for s in text.splitlines()]
            m = re.search(r"AID=([0-9a-f]{6,})", text, re.I)
            android_id = m.group(1).lower() if m else ""
            m = re.search(r"USBSN=([0-9A-Za-z]{6,})", text)
            usb_sn = m.group(1) if m else ""
            typ = "wifi" if adb.is_wifi_serial(addr) else "usb"
            hw_id = self._resolve_id(
                lines[0] if len(lines) > 0 else "", android_id, typ, addr, usb_sn
            )
            with self.lock:
                pend = self.devices.get("pending:" + addr)
                if pend:
                    self._remove(pend)
                d = self.devices.get(hw_id)
                if d is None:
                    d = PhoneDevice(hw_id)
                    self._add(d)
            d.model = lines[1] if len(lines) > 1 else ""
            d.manufacturer = lines[2] if len(lines) > 2 else ""
            d.android = lines[3] if len(lines) > 3 else ""
            try:
                d.sdk = int(lines[4]) if len(lines) > 4 and lines[4] else 0
            except ValueError:
                d.sdk = 0
            d.root = bool(re.search(r"SU=\S+", text) or "UID=0" in text)
            d.android_id = android_id
            d.transports[addr] = typ
            with self.lock:
                self.serial_to_id[addr] = hw_id
            meta = self.store.meta(hw_id)
            d._meta = meta
            if android_id and meta.get("androidId") != android_id:
                meta["androidId"] = android_id
                self.store.save()
            if typ == "wifi":
                self._remember_wifi(hw_id, addr)
            d._meta = self.store.meta(hw_id)
            # root: persist adb key once (and disable 7-day revocation on Android 11+)
            if hw_id not in self._key_checked:
                self._key_checked.add(hw_id)
                threading.Thread(target=self._root_key_guard, args=(addr, d), daemon=True).start()
            if self.store.settings.get("screenOffOnConnect"):
                threading.Thread(target=self._ensure_stay_on, args=(addr,), daemon=True).start()
            self._choose_transport(d)
            self.refresh_info(d)
            self.changed()
        except Exception as e:  # noqa: BLE001
            self._set_probe_error(addr, str(e))
        finally:
            with self.lock:
                self.probing.discard(addr)

    def _root_key_guard(self, addr: str, d: PhoneDevice) -> None:
        try:
            if d.sdk >= 30:
                try:
                    adb.shell(
                        addr,
                        "[ \"$(settings get global adb_allowed_connection_time)\" = 0 ] || "
                        "settings put global adb_allowed_connection_time 0",
                        10.0,
                    )
                except Exception:  # noqa: BLE001
                    pass
            if not d.root or not self.store.settings.get("autoPersistKey", True):
                return
            meta = self.store.meta(d.id)
            if meta.get("keyPushed"):
                return
            ok, _ = adb.persist_adb_key(addr)
            if ok:
                meta["keyPushed"] = True
                self.store.save()
        except Exception:  # noqa: BLE001
            pass

    def _ensure_stay_on(self, addr: str) -> None:
        try:
            adb.shell(
                addr,
                "[ \"$(settings get global stay_on_while_plugged_in)\" = 0 ] && "
                "settings put global stay_on_while_plugged_in 7; true",
                10.0,
            )
        except Exception:  # noqa: BLE001
            pass

    def _show_booting(self, addr: str) -> None:
        pid = "pending:" + addr
        with self.lock:
            d = self.devices.get(pid)
            if d is None:
                d = PhoneDevice(pid)
                d.pending = True
                d.active_addr = addr
                d.transports[addr] = "wifi" if adb.is_wifi_serial(addr) else "usb"
                d.model = addr
                self._add(d)
                self._meta_refresh(d)
            d.status = "error"
            d.error = "Máy đang khởi động… (chờ Android chạy xong rồi tự kết nối)"
            self._schedule_probe(addr, 3.0)
        self.changed()

    def _set_probe_error(self, addr: str, msg: str) -> None:
        pid = "pending:" + addr
        with self.lock:
            d = self.devices.get(pid)
            if d is None:
                d = PhoneDevice(pid)
                d.pending = True
                d.active_addr = addr
                d.transports[addr] = "wifi" if adb.is_wifi_serial(addr) else "usb"
                d.model = addr
                self._add(d)
                self._meta_refresh(d)
            d.status = "error"
            d.probe_fails += 1
            d.error = f"Không đọc được thông tin máy ({msg}) — đang thử lại…"
            self.probe_errors[addr] = msg
            delay = min(5.0 * d.probe_fails, 30.0)
            self._schedule_probe(addr, delay)
        self.changed()

    def _schedule_probe(self, addr: str, delay: float) -> None:
        t = self.probe_timers.get(addr)
        if t:
            t.cancel()
        def fire():
            if self.stopping:
                return
            if self.serial_states.get(addr) == "device" and addr not in self.serial_to_id and addr not in self.probing:
                threading.Thread(target=self._probe, args=(addr,), daemon=True).start()
        t = threading.Timer(delay, fire)
        t.daemon = True
        self.probe_timers[addr] = t
        t.start()

    def _clear_probe_error(self, addr: str) -> None:
        self.probe_errors.pop(addr, None)
        with self.lock:
            d = self.devices.get("pending:" + addr)
            if d:
                self._remove(d)

    # ---------- device identity ----------
    def _resolve_id(self, serialno: str, aid: str, typ: str, addr: str, usb_sn: str = "") -> str:
        serialno = (serialno or "").strip()
        if serialno == "unknown":
            serialno = ""
        aid12 = aid[:12]
        with self.lock:
            all_meta = self.store.state["devices"]
        if typ == "usb":
            usb, tid = adb.parse_addr(addr)
            hw = usb if tid is None else f"{usb}#{aid12 or ('t' + str(tid))}"
            self._migrate_old_entries(hw, usb, serialno, aid, aid12)
            m = self.store.meta(hw)
            if serialno and m.get("serialNo") != serialno:
                m["serialNo"] = serialno
                self.store.save()
            return hw
        if usb_sn:
            for k in list(all_meta):
                if k.startswith(usb_sn + "#"):
                    return k
            return usb_sn
        for k, m in list(all_meta.items()):
            if m.get("wifi") == addr and (not aid or not m.get("androidId") or m.get("androidId") == aid):
                return k
        if serialno and aid:
            for k, m in list(all_meta.items()):
                if m.get("serialNo") == serialno and m.get("androidId") == aid:
                    return k
        return f"wifi:{serialno}#{aid12}" if serialno else "wifi:" + addr

    def _migrate_old_entries(self, hw: str, usb: str, serialno: str, aid: str, aid12: str) -> None:
        all_meta = self.store.state["devices"]
        def mine(k: str, m: dict) -> bool:
            if k == hw or k in self.devices:
                return False
            return (
                k.startswith(usb + "#")
                or k.startswith(usb + "~")
                or (serialno and aid12 and k == f"{serialno}#{aid12}")
                or (serialno and k == serialno and serialno != usb and (not m.get("androidId") or m.get("androidId") == aid))
                or (aid and k == "aid:" + aid)
            )
        old = [(k, v) for k, v in list(all_meta.items()) if mine(k, v)]
        if not old:
            return
        if hw not in all_meta:
            keep = sorted(old, key=lambda kv: kv[1].get("num") if kv[1].get("num", 0) > 0 else 10**9)[0][1]
            if not keep.get("label"):
                for _, v in old:
                    if v.get("label"):
                        keep["label"] = v["label"]
                        break
            keep["keyPushed"] = bool(keep.get("keyPushed") or any(v.get("keyPushed") for _, v in old))
            all_meta[hw] = keep
        for k, _ in old:
            all_meta.pop(k, None)
            solo = self.store.state.get("solo")
            if solo:
                self.store.state["solo"] = list(dict.fromkeys(hw if x == k else x for x in solo))
        self.store.save()

    def _remember_wifi(self, hw_id: str, addr: str) -> None:
        meta = self.store.meta(hw_id)
        meta["wifi"] = addr
        hist = self.store.state["wifiHistory"]
        if addr not in hist:
            hist.append(addr)
        self.store.save()

    # ---------- transport ----------
    def _detach(self, d: PhoneDevice, addr: str) -> None:
        with self.lock:
            d.transports.pop(addr, None)
            if d.active_addr == addr:
                d.active_addr = None
                self._stop_sessions(d)
        self._choose_transport(d)
        self.changed()

    def _choose_transport(self, d: PhoneDevice) -> None:
        prefer = "wifi" if self.store.settings.get("preferTransport") == "wifi" else "usb"
        best = None
        for addr, typ in d.transports.items():
            if best is None or (typ == prefer and d.transports.get(best) != prefer):
                best = addr
        if best == d.active_addr:
            if best is None:
                d.status = "offline"
                d.error = "Mất kết nối"
            return
        if d.active_addr:
            self._stop_sessions(d)
        d.active_addr = best
        if best is None:
            d.status = "offline"
            d.error = "Mất kết nối"
            return
        d.restart_delay_ms = 1000
        d.start_fails = 0
        self._ensure_thumb(d)
        if d.hq_refs > 0:
            self._ensure_hq(d)

    def reapply_transport_preference(self) -> None:
        for d in self._list():
            if not d.pending:
                self._choose_transport(d)
                self.changed()

    # ---------- sessions ----------
    def _thumb_wants_video(self, d: PhoneDevice) -> bool:
        return self._single_addr is None and not self.is_paused(d) and not self.is_solo_hidden(d) and d.hq_refs == 0

    def _grid_encoder(self, d: PhoneDevice) -> str | None:
        return SW_ENCODER if (self.store.settings.get("softwareEncoder") and not d.no_sw_encoder) else None

    def _prefer_hw(self, d: PhoneDevice) -> bool:
        return not self.store.settings.get("softwareEncoder") and not d.no_sw_encoder

    def _thumb_options(self, d: PhoneDevice) -> ScrcpyOptions:
        s = self.store.settings
        return ScrcpyOptions(
            max_size=int(s["thumbMaxSize"]),
            bit_rate=int(s["thumbBitRate"]),
            max_fps=int(s["thumbFps"]),
            power_on=bool(s["powerOnConnect"]),
            stay_awake=False,
            video=self._thumb_wants_video(d),
            encoder=self._grid_encoder(d),
            prefer_hardware=self._prefer_hw(d),
            codec_options=not d.no_codec_options,
        )

    def _hq_options(self, d: PhoneDevice) -> ScrcpyOptions:
        s = self.store.settings
        return ScrcpyOptions(
            max_size=int(s["hqMaxSize"]),
            bit_rate=int(s["hqBitRate"]),
            max_fps=int(s["hqFps"]),
            power_on=bool(s["powerOnConnect"]),
            prefer_hardware=not d.no_sw_encoder,
            codec_options=not d.no_codec_options,
        )

    def _ensure_thumb(self, d: PhoneDevice) -> None:
        if self.stopping or d.thumb is not None or not d.active_addr or d.pending:
            return
        sess = ScrcpySession(
            d.active_addr,
            self._thumb_options(d),
            on_packet=None,
            on_size=None,
            on_clipboard=None,
            on_ended=None,
        )
        d.thumb = sess
        d.status = "connecting"
        d.error = ""
        d.has_frame = False
        if d.thumb_decoder is None:
            d.thumb_decoder = H264Decoder(threads=1, on_need_key=lambda: sess.request_key_frame())
        dec = d.thumb_decoder
        dec.resume()

        def on_packet(is_config: bool, is_key: bool, data: bytes) -> None:
            if is_config or (d.visible and d.live):
                dec.feed(is_config, is_key, data)
                if not is_config and d.visible and d.live:
                    d.has_frame = True
            else:
                dec.resume()

        def on_size(w: int, h: int) -> None:
            d.video_w, d.video_h = w, h
            self.changed()

        def on_clipboard(t: str) -> None:
            try:
                self.bridge.clipboard.emit(d.id, t)
            except Exception:  # noqa: BLE001
                pass

        def on_ended(reason: str) -> None:
            self._on_thumb_ended(d, sess, reason)

        sess.on_packet = on_packet
        sess.on_size = on_size
        sess.on_clipboard = on_clipboard
        sess.on_ended = on_ended
        self.changed()

        def run():
            try:
                released = [False]

                def release():
                    if not released[0]:
                        released[0] = True
                        self.start_limiter.release()

                self.start_limiter.acquire()
                try:
                    if not sess.closed:
                        sess.start(on_launched=release)
                finally:
                    release()
                if d.thumb is not sess:
                    return
                d.status = "online"
                d.error = ""
                d.restart_delay_ms = 1000
                d.start_fails = 0
                d.last_start_error = ""
                self._retire_prev_thumb(d)
                if not sess.options.video and not d.video_w:
                    d.video_w, d.video_h = sess.width, sess.height
                self._start_watch(d)
                self.changed()
                if self.store.settings.get("screenOffOnConnect"):
                    time.sleep(0.6)
                    sess.send(P.set_display_power(False))
            except RuntimeError as e:
                if "closed" in str(e).lower():
                    sess.stop()
                    return
                self._thumb_start_failed(d, sess, e)
            except Exception as e:  # noqa: BLE001
                self._thumb_start_failed(d, sess, e)

        threading.Thread(target=run, name="scrcpy-start", daemon=True).start()

    def _thumb_start_failed(self, d: PhoneDevice, sess: ScrcpySession, e: Exception) -> None:
        forget_pushed(sess.addr)
        if d.thumb is not sess:
            sess.stop()
            return
        error = str(e)
        if self._learn_from_failure(d, sess, error):
            d.restart_delay_ms = 300
            sess.stop()
            self._ensure_thumb_retry(d, 0.3)
            return
        d.error = error
        d.start_fails += 1
        d.last_start_error = error
        if d.start_fails >= 3:
            d.restart_delay_ms = min(5000 * (d.start_fails - 2), 30000)
        self._write_start_log(d, sess, error)
        sess.stop()
        self.changed()

    def _write_start_log(self, d: PhoneDevice, sess: ScrcpySession, error: str) -> None:
        try:
            from . import __version__

            logdir = self.store.data_dir / "logs"
            logdir.mkdir(parents=True, exist_ok=True)
            name = "".join(c if (c.isalnum() or c in ".-") else "_" for c in sess.addr)
            file = logdir / f"scrcpy-{name}.log"
            if file.exists() and file.stat().st_size > 256 * 1024:
                file.unlink()
            with file.open("a", encoding="utf-8") as f:
                f.write(
                    f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} · ControlPhone {__version__} · "
                    f"{d.manufacturer} {d.model} · Android {d.android} (SDK {d.sdk}) · fails: {d.start_fails}\n"
                    f"Error: {error}\n{sess.log_text}\n\n"
                )
        except Exception:  # noqa: BLE001
            pass

    def _learn_from_failure(self, d: PhoneDevice, s: ScrcpySession, error: str) -> bool:
        combined = (error + "\n" + s.log_text).lower()
        if s.used_encoder and "encoder" in combined and "not found" in combined:
            d.no_sw_encoder = True
            return True
        if s.options.video and s.options.codec_options and re.search(
            r"stack corruption|fatal signal|\baborted\b|sigsegv|sigabrt", combined
        ):
            d.no_codec_options = True
            return True
        return False

    def _retire_prev_thumb(self, d: PhoneDevice) -> None:
        prev = d.prev_thumb
        if prev is not None:
            d.prev_thumb = None
            prev.stop()

    def _on_thumb_ended(self, d: PhoneDevice, sess: ScrcpySession, reason: str) -> None:
        if d.thumb is not sess:
            return
        d.thumb = None
        if d.active_addr and d.active_addr in self.serial_to_id:
            d.status = "connecting"
            if not d.error:
                d.error = f"Đang kết nối lại ({reason})"
            delay = d.restart_delay_ms
            d.restart_delay_ms = min(d.restart_delay_ms * 2, 15000)
            self._ensure_thumb_retry(d, delay / 1000.0)
        self.changed()

    def _ensure_thumb_retry(self, d: PhoneDevice, delay: float) -> None:
        if d.restart_timer:
            d.restart_timer.cancel()
        d.restart_generation += 1
        gen = d.restart_generation

        def fire():
            if self.stopping or d.restart_generation != gen:
                return
            self._ensure_thumb(d)

        t = threading.Timer(delay, fire)
        t.daemon = True
        d.restart_timer = t
        t.start()

    def _ensure_hq(self, d: PhoneDevice) -> None:
        if self.stopping or d.hq is not None or not d.active_addr or d.pending:
            return
        sess = ScrcpySession(d.active_addr, self._hq_options(d))
        d.hq = sess
        if d.hq_decoder is None:
            d.hq_decoder = H264Decoder(threads=1, on_need_key=lambda: sess.request_key_frame())
        dec = d.hq_decoder
        dec.resume()

        def on_packet(is_config: bool, is_key: bool, data: bytes) -> None:
            dec.feed(is_config, is_key, data)

        def on_size(w: int, h: int) -> None:
            d.video_w, d.video_h = w, h
            self.changed()

        def on_ended(reason: str) -> None:
            self._on_hq_ended(d, sess, reason)

        sess.on_packet = on_packet
        sess.on_size = on_size
        sess.on_ended = on_ended

        def run():
            try:
                sess.start()
                d.hq_fails = 0
            except Exception as e:  # noqa: BLE001
                d.hq_fails = (d.hq_fails or 0) + 1
                self.emit_log("warn", f"Không mở được luồng nét ({self.label_of(d)}): {e}")
                forget_pushed(sess.addr)
                sess.stop()

        threading.Thread(target=run, name="scrcpy-hq", daemon=True).start()

    def _on_hq_ended(self, d: PhoneDevice, sess: ScrcpySession, reason: str) -> None:
        if d.hq is not sess:
            return
        d.hq = None
        if d.hq_refs > 0 and (d.hq_fails or 0) < 3 and d.active_addr and d.active_addr in self.serial_to_id:
            def retry():
                if d.hq_refs > 0 and not self.stopping:
                    self._ensure_hq(d)
            t = threading.Timer(1.5, retry)
            t.daemon = True
            t.start()

    def _stop_sessions(self, d: PhoneDevice) -> None:
        if d.restart_timer:
            d.restart_timer.cancel()
            d.restart_timer = None
        d.restart_generation += 1
        t, h = d.thumb, d.hq
        d.thumb = None
        d.hq = None
        if t:
            t.stop()
        if h:
            h.stop()

    def restart_sessions(self, d: PhoneDevice) -> None:
        self._stop_sessions(d)
        d.restart_delay_ms = 1000
        d.start_fails = 0
        self._ensure_thumb(d)
        if d.hq_refs > 0:
            self._ensure_hq(d)

    def restart_all(self) -> None:
        for d in self._list():
            if not d.pending and d.active_addr:
                self.restart_sessions(d)

    def acquire_hq(self, d: PhoneDevice) -> None:
        d.hq_refs += 1
        d.hq_fails = 0
        self._ensure_hq(d)
        if d.hq_refs == 1:
            self._sync_thumb_mode(d)

    def release_hq(self, d: PhoneDevice) -> None:
        d.hq_refs = max(0, d.hq_refs - 1)
        if d.hq_refs == 0 and d.hq:
            h = d.hq
            d.hq = None
            h.stop()
        if d.hq_refs == 0:
            self._sync_thumb_mode(d)

    def _sync_thumb_mode(self, d: PhoneDevice) -> None:
        if d.pending or not d.active_addr:
            return
        t = d.thumb
        if t and ((t.options.video is not False) == self._thumb_wants_video(d)):
            return
        if d.restart_timer:
            d.restart_timer.cancel()
            d.restart_timer = None
        d.thumb = None
        if t:
            t.stop()
        self._ensure_thumb(d)
        self.changed()

    def set_paused(self, ids: list[str], paused: bool) -> int:
        n = 0
        for hw_id in ids:
            d = self.get(hw_id)
            if not d or d.pending:
                continue
            meta = self.store.meta(hw_id)
            if bool(meta.get("paused")) == bool(paused):
                continue
            meta["paused"] = bool(paused)
            n += 1
            if d.active_addr:
                self.restart_sessions(d)
        self.store.save()
        self.changed()
        return n

    def set_solo(self, ids: list[str] | None) -> list[str] | None:
        before = {d.id: self.is_paused(d) for d in self._list()}
        self.store.state["solo"] = list(dict.fromkeys(ids)) if ids and len(ids) else None
        self.store.save()
        for d in self._list():
            if not d.pending and d.active_addr and before.get(d.id) != self.is_paused(d):
                self.restart_sessions(d)
        self.changed()
        return self.store.state["solo"]

    def set_live(self, live: bool) -> None:
        for d in self._list():
            d.live = live
            if live and d.visible:
                if d.thumb_decoder:
                    d.thumb_decoder.resume()
                if d.thumb:
                    d.thumb.request_key_frame()
                self._start_watch(d)
        self.changed()

    def set_visible(self, d: PhoneDevice, visible: bool) -> None:
        if d.visible == visible:
            return
        d.visible = visible
        if visible:
            if d.thumb_decoder:
                d.thumb_decoder.resume()
            if d.thumb:
                d.thumb.request_key_frame()
            self._start_watch(d)

    def remove_offline(self) -> None:
        for d in self._list():
            if not d.active_addr and not d.pending:
                self._remove(d)
        self.changed()

    # ---------- frame watch ----------
    def _start_watch(self, d: PhoneDevice) -> None:
        d.watching = True
        d.watch_since = time.monotonic()
        fb = d.frames
        d.watch_frames = fb.frames if fb else 0
        d.watch_kf = False
        d.watch_resets = 0

    def watch_tick(self) -> None:
        now = time.monotonic()
        for d in self._list():
            if not d.watching:
                continue
            if (not d.visible or not d.live or d.zoomed or self.is_paused(d) or d.pending
                    or d.thumb is None or not d.thumb.options.video):
                d.watching = False
                continue
            if not d.is_online:
                d.watch_since = now
                d.watch_kf = False
                continue
            fb = d.frames
            if fb and fb.frames > d.watch_frames:
                d.watching = False
                continue
            age = now - d.watch_since
            if age > 6.0:
                if d.watch_resets >= 3:
                    d.watching = False
                    continue
                if d.thumb_decoder:
                    d.thumb_decoder.resume()
                if d.thumb:
                    d.thumb.request_key_frame()
                d.watch_since = now
                d.watch_kf = True
                d.watch_resets += 1
            elif age > 2.5 and not d.watch_kf:
                if d.thumb:
                    d.thumb.request_key_frame()
                d.watch_kf = True

    # ---------- info ----------
    def refresh_info(self, d: PhoneDevice) -> None:
        if d.info_busy:
            return
        d.info_busy = True

        def run():
            try:
                serial = d.active_addr
                if not serial:
                    return
                out = adb.shell(
                    serial,
                    "dumpsys battery | grep -E '^  (level|AC powered|USB powered|Wireless powered|temperature):'; "
                    "ip -f inet addr show wlan0 2>/dev/null | grep -m1 inet; "
                    "dumpsys power | grep -m1 -E 'mWakefulness='",
                    10.0,
                )
                def m(rx):
                    mm = re.search(rx, out)
                    return mm.group(1) if mm else None
                level = m(r"level:\s*(\d+)")
                temp = m(r"temperature:\s*(-?\d+)")
                d.battery = int(level) if level is not None else None
                d.temp = int(temp) / 10.0 if (temp is not None and int(temp) > 0) else None
                d.charging = bool(re.search(r"(AC|USB|Wireless) powered:\s*true", out))
                d.ip = m(r"inet\s+(\d+\.\d+\.\d+\.\d+)") or ""
                wake = m(r"mWakefulness=(\w+)")
                d.screen_on = (wake == "Awake") if wake else None
                self.changed()
            except Exception:  # noqa: BLE001
                pass
            finally:
                d.info_busy = False

        threading.Thread(target=run, daemon=True).start()

    # ---------- WiFi auto reconnect ----------
    def _auto_reconnect_wifi(self) -> None:
        if not self.store.settings.get("autoReconnectWifi"):
            return
        connected = set(self.serial_states.keys())
        targets = []
        for hw_id, meta in list(self.store.state["devices"].items()):
            wifi = meta.get("wifi")
            if not wifi or wifi in connected:
                continue
            d = self.get(hw_id)
            if d and d.active_addr:
                continue
            targets.append(wifi)
        for t in targets[:8]:
            threading.Thread(target=adb.run, args=(["connect", t], 6.0), daemon=True).start()

    # ---------- diagnostics ----------
    def diagnostics(self) -> dict:
        rows = []
        for x in self.last_track:
            addr = x.get("addr") or x["serial"]
            hw = self.serial_to_id.get(addr)
            d = self.get(hw) if hw else self.get("pending:" + addr)
            note = self.probe_errors.get(addr) or (d.error if (d and d.status != "online") else "")
            rows.append({
                "addr": addr,
                "serial": x["serial"],
                "state": x["state"],
                "tid": x.get("tid", ""),
                "ok": x["state"] == "device",
                "tile": (d.num_text if d and not d.pending else ("?" if d else "-")),
                "note": note,
            })
        return {
            "adbConnections": len(rows),
            "deviceConnections": sum(1 for r in rows if r["state"] == "device"),
            "tiles": len(self._list()),
            "dupSerials": self.dup_count,
            "rows": rows,
        }
