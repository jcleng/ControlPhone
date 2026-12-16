"""Fake device manager used by the offscreen self-test / screenshot mode (CP_SELFTEST)."""
from __future__ import annotations

import time

import numpy as np

from .actions import BatchTask
from .devices import DeviceManager, PhoneDevice


class _FakeActions:
    def __init__(self):
        self.running_tasks = 0
        self.scrcpy_children = set()

    def list_files(self, addr, folder):
        return "/sdcard/", [
            {"name": "Download", "dir": True, "link": False, "size": 4096, "mtime": time.time() * 1000},
            {"name": "Pictures", "dir": True, "link": False, "size": 4096, "mtime": time.time() * 1000},
            {"name": "note.txt", "dir": False, "link": False, "size": 1234, "mtime": time.time() * 1000},
        ]

    def list_apps(self, addr):
        return ["com.android.chrome", "com.tencent.mm", "com.example.game"]

    def delete_path(self, addr, p):
        return ""

    def scan(self, subnet, port):
        return 1, [("192.168.1.20:5555", True, "connected to 192.168.1.20:5555")]

    def pair(self, a, b):
        return True, "Successfully paired to 192.168.1.20:37099"

    def connect(self, a):
        return True, "connected to " + a

    def launch_scrcpy(self, serial, extra=None, title=None):
        return True, "Đã mở scrcpy"

    def run_batch(self, op, ids, params, title, open_results=False):
        return None


def _fake_frame(w=360, h=720, color=(40, 90, 160)):
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[:, :, 0] = color[0]
    arr[:, :, 1] = color[1]
    arr[:, :, 2] = color[2]
    arr[:, :, 3] = 255
    arr[120:240, 60:300, :3] = (235, 235, 235)
    arr[360:480, 60:300, :3] = (90, 200, 120)
    return arr


def make_fake_actions(manager):
    fa = _FakeActions()

    def list_apps(addr):
        return fa.list_apps(addr)

    class _A:
        def __init__(self):
            self.running_tasks = 0
            self.scrcpy_children = set()

        def list_files(self, addr, folder):
            return fa.list_files(addr, folder)

        def list_apps(self, addr):
            return fa.list_apps(addr)

        def delete_path(self, addr, p):
            return fa.delete_path(addr, p)

        def scan(self, subnet, port):
            return fa.scan(subnet, port)

        def pair(self, a, b):
            return fa.pair(a, b)

        def connect(self, a):
            return fa.connect(a)

        def launch_scrcpy(self, serial, extra=None, title=None):
            return fa.launch_scrcpy(serial, extra, title)

        def run_batch(self, op, ids, params, title, open_results=False):
            return None

    return _A()


def create_fake_manager(store) -> DeviceManager:
    """Pre-populates devices + decoders so the whole UI can be rendered without adb."""
    class _FakeBridge:
        def __init__(self):
            self.calls = 0

        def changed(self):
            self.calls += 1

    m = DeviceManager(store, _FakeBridge())
    m.start = lambda: None  # no adb in self-test
    m.stop = lambda: None
    m.restart_sessions = lambda d: None
    m.restart_all = lambda: None
    m.set_live = lambda live: [setattr(d, "live", live) for d in m.list()]

    def _acquire_hq(d):
        d.hq_refs += 1
        m.changed()

    def _release_hq(d):
        d.hq_refs = max(0, d.hq_refs - 1)
        m.changed()

    m.acquire_hq = _acquire_hq
    m.release_hq = _release_hq
    for i in range(1, 7):
        hw = f"FAKE{i:04d}"
        d = PhoneDevice(hw)
        d.model = ["Pixel 7", "SM-G991B", "Note 9", "Redmi Note 8", "Mi 9T", "OnePlus 6"][i - 1]
        d.manufacturer = ["Google", "Samsung", "Xiaomi", "Xiaomi", "Xiaomi", "OnePlus"][i - 1]
        d.android = ["14", "13", "10", "11", "12", "11"][i - 1]
        d.sdk = 30 + (i % 4)
        d.root = i % 2 == 0
        d.status = ["online", "online", "online", "connecting", "offline", "online"][i - 1]
        d.active_addr = hw
        d.transports = {hw: "wifi" if i == 3 else "usb"}
        d.battery = [95, 68, 12, 45, 80, 100][i - 1]
        d.charging = i == 6
        d.ip = f"192.168.1.{100 + i}"
        d.video_w, d.video_h = 720, 1440
        if i in (1, 2, 6):
            from .decoder import H264Decoder

            dec = H264Decoder(threads=1)
            d.thumb_decoder = dec
            dec.output.publish(_fake_frame(color=(40 + i * 20, 90, 160 - i * 10)))
            d.has_frame = True
            hq = H264Decoder(threads=1)
            d.hq_decoder = hq
            hq.output.publish(_fake_frame(w=720, h=1440, color=(40 + i * 20, 90, 160 - i * 10)))
        # force metadata numbers/labels/groups
        meta = store.meta(hw)
        meta["num"] = i
        meta["label"] = ["", "客厅", "", "", "旧手机", ""][i - 1]
        if i <= 2:
            meta["groups"] = ["Nhóm A"]
        m._add(d)
        d._meta = meta
        m.serial_to_id[hw] = hw
        m.serial_states[hw] = "device"
        if i == 5:
            d.error = "Mất kết nối"
        if i == 4:
            d.error = "Đang kết nối lại (video đóng)"
    store.state["groups"] = ["Nhóm A", "Nhóm B"]
    store.state["wifiHistory"] = ["192.168.1.20:5555", "192.168.1.21:5555"]
    return m
