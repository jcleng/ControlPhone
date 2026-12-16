"""Batch actions + connection helpers (ported from native/Core/Actions.cs + server/actions.js)."""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import adb, pckeyboard
from . import protocol as P
from .devices import PhoneDevice, local_hosts, local_subnets
from .store import Store


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def safe_name(s: str) -> str:
    out = re.sub(r'[\\/:*?"<>|\s]+', "_", str(s))
    return out[:80] if out else "_"


def fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{n / 1024 / 1024 / 1024:.2f} GB"


@dataclass
class TaskResult:
    id: str
    vid: int
    name: str
    ok: bool
    msg: str


@dataclass
class BatchTask:
    id: int
    op: str
    title: str
    total: int
    open_results: bool = False
    done: int = 0
    ok_count: int = 0
    fail: int = 0
    finished: bool = False
    results: list[TaskResult] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)

    @property
    def progress(self) -> float:
        return 100.0 if self.total == 0 else self.done * 100.0 / self.total


class Actions:
    def __init__(self, manager, bridge, store: Store):
        self.manager = manager
        self.bridge = bridge
        self.store = store
        self.task_seq = 0
        self.running_tasks = 0
        self.scrcpy_children: set[subprocess.Popen] = set()
        self._lock = threading.Lock()
        self.upload_dir = store.data_dir / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    # ---------- batch ----------
    def run_batch(self, op: str, ids: list[str], params: dict | None, title: str, open_results: bool = False) -> BatchTask | None:
        fn = self._ops().get(op)
        if not fn:
            raise ValueError("Thao tác không hỗ trợ: " + op)
        devices = [d for d in (self.manager.get(i) for i in ids) if d and d.active_addr and not d.pending]
        if not devices:
            return None
        params = params or {}
        with self._lock:
            self.task_seq += 1
            task = BatchTask(self.task_seq, op, title, len(devices), open_results)
        self.running_tasks += 1
        self.bridge.taskUpdated.emit(task)
        sem = threading.Semaphore(max(1, int(self.store.settings.get("maxParallelJobs") or 10)))
        result_lock = threading.Lock()

        def worker(d: PhoneDevice):
            addr = d.active_addr
            try:
                r = fn(d, addr, params)
                ok, msg = (r[0], str(r[1])) if isinstance(r, tuple) else (True, str(r))
            except Exception as e:  # noqa: BLE001
                ok, msg = False, str(e)
            finally:
                sem.release()
            with result_lock:
                task.done += 1
                if ok:
                    task.ok_count += 1
                else:
                    task.fail += 1
                task.results.append(TaskResult(d.id, d.vid, self.manager.label_of(d), ok, msg[:4000]))
                self.bridge.taskUpdated.emit(task)

        def run():
            threads = []
            for d in devices:
                sem.acquire()
                t = threading.Thread(target=worker, args=(d,), daemon=True)
                t.start()
                threads.append(t)
            for t in threads:
                t.join()
            task.finished = True
            self.running_tasks -= 1
            self.bridge.taskUpdated.emit(task)
            self.manager.changed()

        threading.Thread(target=run, daemon=True).start()
        return task

    # ---------- operations ----------
    def _ops(self) -> dict:
        return {
            "shell": self._op_shell,
            "install": self._op_install,
            "uninstall": self._op_uninstall,
            "push": self._op_push,
            "url": self._op_url,
            "launch": self._op_launch,
            "stopapp": self._op_stopapp,
            "clearapp": self._op_clearapp,
            "reboot": self._op_reboot,
            "rebootrecovery": self._op_reboot_recovery,
            "screenshot": self._op_screenshot,
            "tcpip": self._op_tcpip,
            "tousb": self._op_tousb,
            "rootadbwifi": self._op_rootadbwifi,
            "rootcheck": self._op_rootcheck,
            "pushkey": self._op_pushkey,
            "stayawake": self._op_stayawake,
            "brightness": self._op_brightness,
            "lanprep": self._op_lanprep,
            "pckbd": self._op_pckbd,
            "phonekbd": self._op_phonekbd,
        }

    def _op_shell(self, d, addr, p):
        cmd = adb.shell_quote(p.get("cmd", "")) if p.get("root") else str(p.get("cmd", ""))
        if p.get("root"):
            cmd = "su -c " + cmd
        out = adb.shell(addr, cmd + " 2>&1", float(p.get("timeout", 60)))
        return True, out.strip()

    def _op_install(self, d, addr, p):
        file = self._file_param(p)
        code, out = adb.run([*adb.sel(addr), "install", "-r", "-d", file], 600)
        lines = out.strip().splitlines()
        return ("Success" in out), " ".join(lines[-2:]).strip()

    def _op_uninstall(self, d, addr, p):
        out = adb.shell(addr, f"pm uninstall {adb.shell_quote(p.get('pkg', ''))} 2>&1", 60)
        return ("Success" in out), out.strip()

    def _op_push(self, d, addr, p):
        file = self._file_param(p)
        remote_dir = str(p.get("dir") or "/sdcard/Download/").rstrip("/") + "/"
        name = p.get("name") or os.path.basename(file)
        remote = remote_dir + name
        code, out = adb.run([*adb.sel(addr), "push", file, remote], 600)
        if code == 0:
            try:
                adb.shell(
                    addr,
                    f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "
                    f"{adb.shell_quote('file://' + remote)} >/dev/null 2>&1",
                    10,
                )
            except Exception:  # noqa: BLE001
                pass
        return (code == 0), (remote if code == 0 else out)

    def _op_url(self, d, addr, p):
        url = str(p.get("url", ""))
        out = adb.shell(addr, f"am start -a android.intent.action.VIEW -d {adb.shell_quote(url)} 2>&1", 15)
        ok = "Error" not in out
        return ok, (out.strip().splitlines()[-1] if out.strip() else "")

    def _op_launch(self, d, addr, p):
        pkg = str(p.get("pkg", ""))
        s = d.control_session
        if s:
            s.send(P.start_app(pkg))
            return True, "đã gửi lệnh mở"
        out = adb.shell(addr, f"monkey -p {adb.shell_quote(pkg)} -c android.intent.category.LAUNCHER 1 2>&1", 15)
        ok = not re.search(r"No activities|Error", out)
        return ok, (out.strip().splitlines()[-1] if out.strip() else "")

    def _op_stopapp(self, d, addr, p):
        adb.shell(addr, f"am force-stop {adb.shell_quote(p.get('pkg', ''))}", 15)
        return True, "đã dừng"

    def _op_clearapp(self, d, addr, p):
        out = adb.shell(addr, f"pm clear {adb.shell_quote(p.get('pkg', ''))} 2>&1", 30)
        return ("Success" in out), out.strip()

    def _op_reboot(self, d, addr, p):
        adb.run([*adb.sel(addr), "reboot"], 20)
        return True, "đang khởi động lại"

    def _op_reboot_recovery(self, d, addr, p):
        adb.run([*adb.sel(addr), "reboot", "recovery"], 20)
        return True, "đang khởi động vào recovery"

    def _op_screenshot(self, d, addr, p):
        png = adb.exec_out(addr, "screencap -p", 30)
        if len(png) < 100 or png[1] != 0x50:
            raise IOError("ảnh không hợp lệ")
        folder = Path(self.store.settings.get("screenshotDir") or (self.store.data_dir.parent / "screenshots"))
        folder.mkdir(parents=True, exist_ok=True)
        name = safe_name(d.label or d.model or d.id)
        file = folder / f"{max(1, d.num):03d}_{name}_{stamp()}.png"
        file.write_bytes(png)
        return True, str(file)

    def _op_tcpip(self, d, addr, p):
        ip = d.ip
        if not ip:
            out = adb.shell(addr, "ip -f inet addr show wlan0 | grep -m1 inet", 8)
            m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)
            ip = m.group(1) if m else ""
        if not ip:
            return False, "Máy chưa kết nối WiFi"
        target = f"{ip}:5555"
        if target in d.transports:
            return True, "đã có kết nối WiFi " + target
        if d.transport == "usb":
            if d.root:
                ok, msg = adb.persist_adb_key(addr)
                if not ok:
                    return False, "Chưa chuyển WiFi (tránh mất uỷ quyền): " + msg
            adb.run([*adb.sel(addr), "tcpip", "5555"], 15)
            time.sleep(2.5)
        code, out = 1, ""
        for _ in range(4):
            code, out = adb.run(["connect", target], 10)
            if "connected to" in out:
                break
            time.sleep(1.5)
        ok = "connected to" in out
        if ok:
            meta = self.store.meta(d.id)
            meta["wifi"] = target
            hist = self.store.state["wifiHistory"]
            if target not in hist:
                hist.append(target)
            self.store.save()
        if not ok and re.search(r"refused|10061", out):
            out += (
                '\n→ ROM của máy này chặn ADB qua TCP (hay gặp ở Samsung Android 11+). '
                'Hãy bật "Gỡ lỗi không dây" trong Tuỳ chọn nhà phát triển rồi dùng "Ghép nối mã".'
            )
        return ok, out.strip()

    def _op_tousb(self, d, addr, p):
        wifi = [s for s, t in d.transports.items() if t == "wifi"]
        usb = next((s for s, t in d.transports.items() if t == "usb"), None)
        meta = self.store.meta(d.id)
        if not wifi and not meta.get("wifi"):
            return True, "Đang dùng USB"
        meta.pop("wifi", None)
        self.store.save()
        serial = usb or addr
        try:
            wl = adb.shell(serial, "settings get global adb_wifi_enabled 2>/dev/null", 8)
            if wl.strip() == "1":
                adb.shell(serial, "settings put global adb_wifi_enabled 0", 8)
        except Exception:  # noqa: BLE001
            pass
        for s in wifi:
            adb.run(["disconnect", adb.parse_addr(s)[0]], 8)
        return True, ("Đã chuyển về USB" if usb else "Đã ngắt WiFi ADB — cắm cáp USB để dùng tiếp")

    def _op_rootadbwifi(self, d, addr, p):
        if not d.root:
            return False, "Máy không có root"
        try:
            out = adb.shell(
                addr,
                "su -c 'setprop persist.adb.tcp.port 5555; setprop service.adb.tcp.port 5555; echo SET; setprop ctl.restart adbd' 2>&1",
                20,
            )
        except Exception as e:  # noqa: BLE001
            out = "SET " + str(e)
        if "SET" not in out:
            return False, out.strip()
        time.sleep(5)
        if not d.ip:
            return True, "Đã đặt cổng 5555 (máy chưa có IP WiFi)"
        code, r = adb.run(["connect", d.ip + ":5555"], 10)
        ok = "connected to" in r
        if ok:
            meta = self.store.meta(d.id)
            meta["wifi"] = d.ip + ":5555"
            self.store.save()
        return ok, (
            f"Đã bật ADB WiFi cố định: {d.ip}:5555"
            if ok
            else f"Đã đặt cổng 5555 nhưng không kết nối được ({r.strip()}). ROM có thể chặn ADB TCP."
        )

    def _op_rootcheck(self, d, addr, p):
        try:
            out = adb.shell(addr, "su -c 'id' 2>&1", 15)
        except Exception as e:  # noqa: BLE001
            out = str(e)
        ok = "uid=0" in out
        d.root = ok
        self.manager.changed()
        return ok, ("Có quyền root" if ok else "Không có root: " + out.strip())

    def _op_pushkey(self, d, addr, p):
        if not d.root:
            return False, 'Máy không có root — hãy tick "Luôn cho phép từ máy tính này" một lần trên máy'
        return adb.persist_adb_key(addr)

    def _op_stayawake(self, d, addr, p):
        v = 7 if p.get("on") else 0
        adb.shell(addr, f"settings put global stay_on_while_plugged_in {v}", 10)
        return True, ("Luôn sáng khi cắm sạc" if p.get("on") else "Tắt luôn sáng")

    def _op_lanprep(self, d, addr, p):
        return self.manager.prepare_lan(d, addr)

    def _op_pckbd(self, d, addr, p):
        ok, msg, prev = pckeyboard.enable(addr)
        if ok:
            meta = self.store.meta(d.id)
            meta["pcKeyboard"] = True
            if prev is not None:
                meta["prevIme"] = prev
            self.store.save()
            self.manager.changed()
        return ok, msg

    def _op_phonekbd(self, d, addr, p):
        prev = self.store.meta(d.id).get("prevIme")
        ok, msg = pckeyboard.disable(addr, prev)
        if ok:
            self.store.meta(d.id)["pcKeyboard"] = False
            self.store.save()
            self.manager.changed()
        return ok, msg

    def _op_brightness(self, d, addr, p):
        try:
            v = max(0, min(255, int(p.get("value", 40))))
        except (TypeError, ValueError):
            v = 40
        adb.shell(
            addr,
            f"settings put system screen_brightness_mode 0; settings put system screen_brightness {v}",
            10,
        )
        return True, f"Độ sáng {v}"

    def _file_param(self, p: dict) -> str:
        if p.get("file") and os.path.exists(str(p["file"])):
            return str(p["file"])
        raise FileNotFoundError("Chưa chọn tệp")

    # ---------- connections ----------
    def connect(self, addr: str) -> tuple[bool, str]:
        addr = (addr or "").strip()
        if not addr:
            return False, "Thiếu địa chỉ"
        if not re.search(r":\d+$", addr):
            addr += ":5555"
        code, out = adb.run(["connect", addr], 12)
        ok = "connected to" in out
        if ok and addr not in self.store.state["wifiHistory"]:
            self.store.state["wifiHistory"].append(addr)
            self.store.save()
        return ok, out.strip()

    def pair(self, addr: str, code: str) -> tuple[bool, str]:
        c, out = adb.run(["pair", (addr or "").strip(), (code or "").strip()], 20)
        return bool(re.search(r"Successfully paired", out, re.I)), out.strip()

    def scan(self, subnet: str, port: int = 5555) -> tuple[int, list[tuple[str, bool, str]]]:
        if subnet:
            hosts = [f"{subnet}.{i}" for i in range(1, 255)]
        else:
            hosts = local_hosts() or [f"192.168.1.{i}" for i in range(1, 255)]
        open_addrs: list[str] = []
        sem = threading.Semaphore(128)
        lock = threading.Lock()

        def check(h: str):
            with sem:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.5)
                try:
                    if s.connect_ex((h, port)) == 0:
                        with lock:
                            open_addrs.append(f"{h}:{port}")
                finally:
                    s.close()

        threads = [threading.Thread(target=check, args=(h,), daemon=True) for h in hosts]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        connected = set(self.manager.serial_states.keys()) | set(self.manager.serial_to_id.keys())
        results = []
        for addr in sorted(open_addrs):
            if addr in connected:
                results.append((addr, True, "đã kết nối sẵn"))
            else:
                ok, msg = self.connect(addr)
                results.append((addr, ok, msg))
        return len(open_addrs), results

    def list_files(self, addr: str, folder: str | None) -> tuple[str, list[dict]]:
        folder = (folder or "").strip() or "/sdcard/"
        out = adb.shell(
            addr,
            f"cd {adb.shell_quote(folder)} 2>&1 && stat -c '%F|%s|%Y|%n' * .[!.]* 2>/dev/null",
            15,
        )
        first = (out.splitlines() or [""])[0]
        if re.search(r"No such file|Permission denied|Not a directory", first):
            raise IOError(out.strip())
        items = []
        for line in out.splitlines():
            parts = line.split("|")
            if len(parts) < 4:
                continue
            name = "|".join(parts[3:])
            if not name or name in ("*", ".[!.]*"):
                continue
            is_dir = ("directory" in parts[0]) or ("symbolic link" in parts[0])
            try:
                size = int(parts[1])
            except ValueError:
                size = 0
            try:
                mtime = int(parts[2]) * 1000 if int(parts[2]) > 0 else None
            except ValueError:
                mtime = None
            items.append({
                "name": name,
                "dir": is_dir,
                "link": "symbolic link" in parts[0],
                "size": size,
                "mtime": mtime,
            })
        items.sort(key=lambda x: (not x["dir"], x["name"].lower()))
        return folder.rstrip("/") + "/", items

    def delete_path(self, addr: str, p: str) -> str:
        if not p or p == "/" or not (
            p.startswith("/sdcard/") or p.startswith("/storage/") or p.startswith("/data/local/tmp/")
        ):
            raise ValueError("Chỉ cho phép xoá trong /sdcard, /storage hoặc /data/local/tmp")
        return adb.shell(addr, f"rm -rf {adb.shell_quote(p)} 2>&1", 30).strip()

    def list_apps(self, addr: str) -> list[str]:
        out = adb.shell(addr, "pm list packages -3 2>/dev/null", 20)
        pkgs = [line.replace("package:", "").strip() for line in out.splitlines()]
        return sorted({p for p in pkgs if p})

    def launch_scrcpy(self, serial: str | None, extra: list[str] | None = None, title: str | None = None) -> tuple[bool, str]:
        exe = shutil.which("scrcpy")
        if not exe:
            for cand in sorted(adb.VENDOR_DIR.glob("scrcpy-*/scrcpy")):
                if cand.is_file():
                    exe = str(cand)
                    break
        if not exe:
            return False, "Không thấy scrcpy (hãy cài scrcpy hoặc chạy linux/setup.py)"
        args = [exe]
        if serial:
            args += ["-s", adb.parse_addr(serial)[0]]
        args += list(extra or [])
        if title:
            args += ["--window-title", title]
        env = dict(os.environ)
        env["ADB"] = adb.ADB_PATH
        try:
            p = subprocess.Popen(
                args,
                cwd=os.path.dirname(exe) or None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
            )
            with self._lock:
                self.scrcpy_children.add(p)

            def cleanup():
                p.wait()
                with self._lock:
                    self.scrcpy_children.discard(p)

            threading.Thread(target=cleanup, daemon=True).start()
            return True, "Đã mở scrcpy " + " ".join(args[1:])
        except Exception as e:  # noqa: BLE001
            return False, str(e)
