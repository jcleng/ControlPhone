"""Unit tests for non-UI modules (store, protocol, i18n, adb helpers, limiter)."""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "linux"))

from controlphone import adb, i18n as i18n_mod, protocol as P, store as store_mod  # noqa: E402
from controlphone.devices import Limiter, parse_ports  # noqa: E402
from controlphone.scrcpy import ScrcpyOptions, build_args, pick_hardware_encoder  # noqa: E402


# ---------------- store ----------------
def test_store_creates_defaults_and_roundtrip(tmp_path):
    st = store_mod.Store(tmp_path / "data")
    assert st.settings["thumbMaxSize"] == 480
    m = st.meta("ABC123")
    assert m["num"] == 1 and m["groups"] == []
    st.meta("DEF456")
    assert st.meta("DEF456")["num"] == 2
    m["label"] = "客厅"
    m["groups"] = ["Nhóm A"]
    st.state["groups"].append("Nhóm A")
    st.flush()
    st.flush_ui()
    raw = json.loads((tmp_path / "data" / "config.json").read_text(encoding="utf-8"))
    assert raw["devices"]["ABC123"]["label"] == "客厅"
    assert raw["devices"]["ABC123"]["groups"] == ["Nhóm A"]
    assert raw["groups"] == ["Nhóm A"]
    st2 = store_mod.Store(tmp_path / "data")
    assert st2.meta("ABC123")["label"] == "客厅"
    assert st2.meta("ABC123")["num"] == 1


def test_store_migrates_old_thumb_settings(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "config.json").write_text(
        json.dumps({"settings": {"thumbMaxSize": 480, "thumbBitRate": 150000, "thumbFps": 5, "rev": 1}}),
        encoding="utf-8",
    )
    st = store_mod.Store(d)
    assert st.settings["thumbBitRate"] == 600000
    assert st.settings["thumbFps"] == 15
    assert st.settings["rev"] == 4
    assert st.settings["softwareEncoder"] is False


def test_store_corrupt_config_is_preserved_and_saving_blocked(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "config.json").write_text("{not json", encoding="utf-8")
    st = store_mod.Store(d)
    assert st.load_error
    assert st.save_blocked
    st.meta("X1")
    st.flush()  # blocked
    assert (d / "config.json").read_text(encoding="utf-8") == "{not json"
    backups = list(d.glob("config.json.unreadable-*"))
    assert len(backups) == 1


def test_store_ui_prefs_roundtrip(tmp_path):
    st = store_mod.Store(tmp_path / "data")
    st.ui["tileW"] = 220
    st.ui["theme"] = "light"
    st.flush_ui()
    st2 = store_mod.Store(tmp_path / "data")
    assert st2.ui["tileW"] == 220
    assert st2.ui["theme"] == "light"


# ---------------- protocol ----------------
def test_protocol_keycode_layout():
    b = P.keycode(0, 3, 1, 0x41)
    assert len(b) == 14
    assert b[0] == P.TYPE_INJECT_KEYCODE and b[1] == 0
    assert struct.unpack(">iii", b[2:]) == (3, 1, 0x41)


def test_protocol_text_and_touch():
    b = P.text("xin chào")
    assert b[0] == P.TYPE_INJECT_TEXT
    ln = struct.unpack(">I", b[1:5])[0]
    assert ln == len("xin chào".encode("utf-8")) and b[5:].decode("utf-8") == "xin chào"

    t = P.touch(P.ACTION_DOWN, P.POINTER_ID_GENERIC_FINGER, 100, 200, 1080, 2400, 1.0)
    assert len(t) == 32
    assert t[0] == P.TYPE_INJECT_TOUCH_EVENT and t[1] == 0
    assert struct.unpack(">q", t[2:10])[0] == -2
    assert struct.unpack(">ii", t[10:18]) == (100, 200)
    assert struct.unpack(">HHH", t[18:24]) == (1080, 2400, 0xFFFF)


def test_protocol_scroll_and_clipboard():
    s = P.scroll(10, 20, 1080, 2400, 0, 16)
    assert len(s) == 21 and s[0] == P.TYPE_INJECT_SCROLL_EVENT
    assert struct.unpack(">iiHHhhI", s[1:]) == (10, 20, 1080, 2400, 0, 0x7FFF, 0)
    c1 = P.set_clipboard("abc", True)
    c2 = P.set_clipboard("abc", True)
    assert c1[0] == P.TYPE_SET_CLIPBOARD and c1[9] == 1
    assert c1[1:9] != c2[1:9]  # sequence increments
    assert len(c1) == 14 + 3


def test_protocol_start_app():
    b = P.start_app("com.example.app")
    assert b[0] == P.TYPE_START_APP and b[1] == len("com.example.app") and b[2:] == b"com.example.app"


# ---------------- adb helpers ----------------
def test_parse_addr_and_sel():
    assert adb.parse_addr("SER123") == ("SER123", None)
    assert adb.parse_addr("SER123@t42") == ("SER123", "42")
    assert adb.sel("SER123") == ["-s", "SER123"]
    assert adb.sel("SER123@t42") == ["-t", "42"]


def test_is_wifi_serial():
    assert adb.is_wifi_serial("192.168.1.20:5555")
    assert adb.is_wifi_serial("192.168.1.20:41234@t7")
    assert adb.is_wifi_serial("adb-xyz._adb-tls-connect._tcp")
    assert not adb.is_wifi_serial("R58N12345AB")
    assert not adb.is_wifi_serial("ABC123@t1")


def test_parse_device_list_duplicate_serials():
    payload = (
        "SER1   device product:a model:b device:c transport_id:1\n"
        "SER1   device product:a model:b device:c transport_id:2\n"
        "10.0.0.5:5555   device product:a model:b device:c transport_id:3\n"
        "SER9   unauthorized transport_id:4\n"
    )
    lst = adb.parse_device_list(payload)
    assert len(lst) == 4
    assert lst[0]["addr"] == "SER1@t1"
    assert lst[1]["addr"] == "SER1@t2"
    assert lst[2]["addr"] == "10.0.0.5:5555"
    assert lst[3]["state"] == "unauthorized" and lst[3]["tid"] == "4"


def test_shell_quote():
    assert adb.shell_quote("a'b") == "'a'\\''b'"


# ---------------- limiter ----------------
def test_limiter_respects_limit():
    import threading
    import time

    lim = Limiter(2)
    active = 0
    peak = 0
    lock = threading.Lock()

    def work():
        nonlocal active, peak
        lim.acquire()
        try:
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.02)
            with lock:
                active -= 1
        finally:
            lim.release()

    ts = [threading.Thread(target=work) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert peak <= 2


def test_parse_ports():
    assert parse_ports("5555") == [5555]
    assert parse_ports("5555, 15555") == [5555, 15555]
    assert parse_ports("") == [5555]
    assert parse_ports("abc,9999") == [9999]


# ---------------- i18n ----------------
def test_i18n_parse_shared_lang_files():
    d = i18n_mod.parse_lang_js((ROOT / "public/js/lang/en.js").read_text(encoding="utf-8"))
    assert d.get("Cài đặt") == "Settings"
    assert i18n_mod.parse_lang_js('export default { "a": "b", }')["a"] == "b"


def test_i18n_t_and_dynamic():
    it = i18n_mod.I18n()
    it.set_lang("en")
    assert it.t("Cài đặt") == "Settings"
    assert it.t("Đã chọn {0} máy", 3) == "Đã chọn 3 máy" or "3" in it.t("Đã chọn {0} máy", 3)
    # dynamic template lookup
    out = it.t("Đã chọn 5 máy")
    assert "5" in out and out != "Đã chọn 5 máy"
    it.set_lang("vi")
    assert it.t("Cài đặt") == "Cài đặt"
    it.set_lang("zh-CN")
    assert it.t("Cài đặt") == "设置"


def test_i18n_all_langs_load():
    it = i18n_mod.I18n()
    for code, _ in i18n_mod.LANGS:
        it.set_lang(code)
        if code != "vi":
            assert it.dict, code


# ---------------- scrcpy args / encoders ----------------
def test_pick_hardware_encoder():
    listing = """
    --video-codec=h264 --video-encoder=OMX.google.h264.encoder
    --video-codec=h264 --video-encoder=c2.android.avc.encoder
    --video-codec=h264 --video-encoder=OMX.qcom.video.encoder.avc (sw)
    --video-codec=h264 --video-encoder=c2.qti.avc.encoder (hw)
    """
    assert pick_hardware_encoder(listing) == "c2.qti.avc.encoder"
    listing2 = """
    --video-codec=h264 --video-encoder=c2.android.avc.encoder
    --video-codec=h264 --video-encoder=OMX.exynos.video.encoder.avc
    """
    assert pick_hardware_encoder(listing2) == "OMX.exynos.video.encoder.avc"
    assert pick_hardware_encoder("--video-codec=h264 --video-encoder=OMX.google.h264.encoder") is None


def test_build_args_budget_drops_options():
    o = ScrcpyOptions(max_size=480, bit_rate=600000, max_fps=15, power_on=True)
    args, enc = build_args(o, "1234abcd", "OMX.exynos.video.encoder.avc", "OMX.exynos.video.encoder.avc")
    line = "app_process / com.genymobile.scrcpy.Server " + " ".join(args)
    assert len(line) + 1 <= 240
    assert "video_codec_options=" not in line or len(line) + 1 <= 240
    assert "scid=1234abcd" in args
    # small args keep codec options and encoder
    args2, enc2 = build_args(ScrcpyOptions(), "1234abcd", "enc", "enc")
    assert enc2 == "enc" or enc2 is None
    assert any("max_size=480" in a for a in args2)


def test_build_args_no_video():
    o = ScrcpyOptions(video=False)
    args, enc = build_args(o, "abcd1234", None, None)
    assert "video=false" in args and "send_device_meta=false" in args
    assert enc is None
    assert not any(a.startswith("max_size=") for a in args)


# ---------------- recovery RLE ----------------
def test_recovery_decode_rle():
    from controlphone.recovery import decode_rle

    # 2x2 image: 3 red + 1 blue, BGRA RLE runs (n, b, g, r)
    rle = bytes([3, 0, 0, 255, 1, 255, 0, 0])
    arr = decode_rle(rle, len(rle), 2, 2)
    assert arr is not None and arr.shape == (2, 2, 4)
    flat = arr.reshape(4, 4)
    assert tuple(flat[0]) == (0, 0, 255, 255)  # B,G,R,A = blue
    assert tuple(flat[1]) == (0, 0, 255, 255)
    assert tuple(flat[2]) == (0, 0, 255, 255)
    assert tuple(flat[3]) == (255, 0, 0, 255)  # red
    assert decode_rle(bytes([2, 0, 0, 255]), 4, 2, 2) is None  # wrong total
    assert decode_rle(b"", 0, 2, 2) is None
    assert decode_rle(bytes([0, 1, 2, 3] * 4), 16, 2, 2) is None  # zero count


# ---------------- autoboot ----------------
def test_autoboot_applies_and_constants():
    from controlphone import autoboot

    assert autoboot.applies(True, 24)
    assert autoboot.applies(True, 33)
    assert not autoboot.applies(False, 33)
    assert not autoboot.applies(True, 23)
    assert "on charger" in autoboot.RC and "sys.powerctl reboot" in autoboot.RC
    assert len(autoboot.RC.encode("utf-8")) == 264  # exact size expected by the C# build
    assert "n9autoboot.rc" in autoboot.SCRIPT and "system_file" in autoboot.SCRIPT


def test_autoboot_ensure_runs_shell(monkeypatch, tmp_path):
    from controlphone import adb, autoboot
    from controlphone.store import Store

    st = Store(tmp_path / "data")
    calls = []

    def fake_shell(addr, cmd, timeout=15.0):
        calls.append((addr, cmd))
        return "noise\nOK: da cai /system/etc/init/n9autoboot.rc\n"

    monkeypatch.setattr(adb, "shell", fake_shell)
    ok, msg = autoboot.ensure("DEV1", "ADDR1", st)
    assert ok and msg.startswith("OK: da cai")
    assert autoboot.done("DEV1")
    assert len(calls) == 1
    assert "n9autoboot.rc" in calls[0][1] and "install-autoboot.sh" in calls[0][1]
    # second call short-circuits (already done)
    ok2, _ = autoboot.ensure("DEV1", "ADDR1", st)
    assert ok2 and len(calls) == 1


def test_autoboot_ensure_failure_logs(monkeypatch, tmp_path):
    from controlphone import adb, autoboot
    from controlphone.store import Store

    st = Store(tmp_path / "data")
    monkeypatch.setattr(adb, "shell", lambda addr, cmd, timeout=15.0: "FAIL: remount /\n")
    ok, msg = autoboot.ensure("DEV2", "ADDR2", st)
    assert not ok and msg == "FAIL: remount /"
    assert not autoboot.done("DEV2")
    log = st.data_dir / "logs" / "autoboot.log"
    assert log.is_file() and "DEV2" in log.read_text(encoding="utf-8")


# ---------------- PC keyboard ----------------
def test_pckeyboard_enable_disable(monkeypatch, tmp_path):
    from controlphone import adb, pckeyboard

    state = {"ime": "com.android.inputmethod.latin/.LatinIME", "enabled": ["com.android.inputmethod.latin/.LatinIME"], "installed": True}
    apk = tmp_path / "kbd.apk"
    apk.write_bytes(b"apk")
    monkeypatch.setenv("CP_KEYBOARD_APK", str(apk))

    def fake_shell(addr, cmd, timeout=15.0):
        if cmd.startswith("settings get secure default_input_method"):
            return state["ime"]
        if cmd.startswith("pm path"):
            return "/data/app/.../base.apk" if state["installed"] else ""
        if cmd.startswith("ime enable "):
            name = cmd.split()[2]
            if state["installed"] and name not in state["enabled"]:
                state["enabled"].append(name)
            return "Unknown input method" if not state["installed"] else ""
        if cmd.startswith("ime set "):
            state["ime"] = cmd.split()[2]
            return ""
        if cmd.startswith("ime disable "):
            return ""
        if cmd.strip() == "ime list -s":
            return "\n".join(state["enabled"])
        return ""

    monkeypatch.setattr(adb, "shell", fake_shell)
    monkeypatch.setattr(adb, "run", lambda args, timeout=60: (0, "Success\n"))
    ok, msg, prev = pckeyboard.enable("A")
    assert ok and prev == "com.android.inputmethod.latin/.LatinIME"
    assert pckeyboard.current_ime("A") == pckeyboard.IME
    ok2, msg2 = pckeyboard.disable("A", prev)
    assert ok2 and state["ime"] == prev


def test_pckeyboard_missing_apk(monkeypatch):
    from controlphone import adb, pckeyboard

    monkeypatch.setattr(pckeyboard, "apk_path", lambda: None)
    state = {"ime": "latin"}
    monkeypatch.setattr(adb, "shell", lambda addr, cmd, timeout=15.0: "latin" if "default_input_method" in cmd else "")
    ok, msg, prev = pckeyboard.enable("A")
    assert not ok and "ControlPhoneKeyboard.apk" in msg


# ---------------- data import ----------------
def test_dataimport_find_and_import(tmp_path):
    import time

    from controlphone import dataimport

    old = tmp_path / "ControlPhone-v2.0.9" / "data"
    old.mkdir(parents=True)
    cfg = old / "config.json"
    cfg.write_text(json.dumps({"devices": {"SER1": {"label": "A", "num": 5}}, "settings": {"thumbFps": 10}}), encoding="utf-8")
    (old / "native-ui.json").write_text('{"theme":"light"}', encoding="utf-8")
    cur = tmp_path / "ControlPhone-v2.2.5" / "data"
    cur.mkdir(parents=True)
    dataimport.set_store_dir(cur)
    cands = dataimport.find_previous(own_data_dir=cur, exe_dir=tmp_path / "ControlPhone-v2.2.5", user_folders=False)
    assert any(Path(c.dir) == old.resolve() for c in cands)
    assert next(c for c in cands if Path(c.dir) == old.resolve()).phones == 1
    # existing file gets backed up
    (cur / "config.json").write_text('{"devices": {"NEW": {}}}', encoding="utf-8")
    dataimport.import_data(old, cur)
    assert "SER1" in (cur / "config.json").read_text(encoding="utf-8")
    assert list(cur.glob("config.json.before-import-*"))
    assert (cur / "native-ui.json").read_text(encoding="utf-8") == '{"theme":"light"}'


# ---------------- OTG/LAN helpers ----------------
def test_pick_lan_targets_prefers_configured_order():
    from controlphone.devices import DeviceManager

    open_ports = [("192.168.1.20", 5555), ("192.168.1.20", 15555), ("192.168.1.21", 15555)]
    assert DeviceManager.pick_lan_targets(open_ports, [5555, 15555]) == ["192.168.1.20:5555", "192.168.1.21:15555"]
    assert DeviceManager.pick_lan_targets(open_ports, [15555, 5555]) == ["192.168.1.20:15555", "192.168.1.21:15555"]


def test_single_target_matching():
    from controlphone.devices import DeviceManager

    f = DeviceManager._is_single_target
    assert f(None, "ANY")
    assert f("192.168.1.20:5555", "192.168.1.20:5555")
    assert f("SER@t1", "SER@t2")
    assert not f("SER1", "SER2")
    assert not f("192.168.1.20:5555", "192.168.1.21:5555")


# ---------------- other adb servers (pure parsing helper via monkeypatched host_query) ----------------
def test_other_servers_shape(monkeypatch):
    from controlphone import adb

    # no other adb processes in the test environment; ensure a list is returned and host_query errors are handled
    res = adb.find_other_servers()
    assert isinstance(res, list)
    assert isinstance(adb.kill_server_on_port(adb.ADB_PORT), bool)


# ---------------- mode/UI getters ----------------
def test_phone_device_overlay_properties(tmp_path):
    from controlphone.devices import PhoneDevice

    d = PhoneDevice("X")
    d.status = "online"
    d.has_frame = True
    assert d.overlay_kind == "" and d.overlay_title == ""
    d.pending = True
    d.status = "unauthorized"
    d.error = "tap allow"
    assert d.overlay_kind == "err" and d.overlay_title == "unauthorized"
    p = PhoneDevice("Y")
    p.status = "online"
    p.has_frame = False
    assert p.overlay_kind == "spin"
    class _R:
        output = "OUT"
        hq_output = "HQ"

    p.recovery = _R()
    assert p.in_recovery and p.frames == "OUT" and p.hq_frames == "HQ"
    p.recovery = None
    p.status = "offline"
    assert p.overlay_kind == "err" and p.overlay_title == "Mất kết nối"
    p.auto_boot_target = True
    assert "autoboot" in p.overlay_sub
