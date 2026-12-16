"""Persistence: shared data/config.json (compatible with the web / C# versions) + data/linux-ui.json."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _find_data_dir() -> Path:
    env = os.environ.get("CP_DATA_DIR")
    if env:
        return Path(env)
    p = REPO_ROOT / "data"
    return p


DEFAULT_SETTINGS = {
    "thumbMaxSize": 480,
    "thumbBitRate": 600_000,
    "thumbFps": 15,
    "softwareEncoder": False,
    "rev": 4,
    "lanAuto": False,
    "lanPorts": "5555",
    "focusViewer": True,
    "hqMaxSize": 1280,
    "hqBitRate": 4_000_000,
    "hqFps": 30,
    "powerOnConnect": True,
    "screenOffOnConnect": True,
    "preferTransport": "usb",
    "autoReconnectWifi": True,
    "killAdbOnExit": False,
    "autoPersistKey": True,
    "maxParallelStart": 6,
    "maxParallelJobs": 10,
    "screenshotDir": "",
    "lanAuto": False,
    "lanPorts": "5555",
}


def _default_ui() -> dict:
    return {
        "tileW": 180.0,
        "tileWBeforeSolo": 0.0,
        "sort": "num",
        "filter": "all",
        "theme": "dark",
        "lang": "",
        "syncOff": False,
        "hideOffline": False,
        "sidebar": True,
        "shellHist": [],
        "pushDir": "/sdcard/Download/",
        "filesPath": "/sdcard/",
        "selected": [],
        "lastSingle": "",
    }


class Store:
    """Thread-safe store with delayed atomic writes."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else _find_data_dir()
        self.config_path = self.data_dir / "config.json"
        self.ui_path = self.data_dir / "linux-ui.json"
        self.lock = threading.RLock()
        self.save_blocked = False
        self.ui_blocked = False
        self.load_error: str | None = None
        self._save_timer: threading.Timer | None = None
        self._ui_timer: threading.Timer | None = None
        self.state = {
            "settings": dict(DEFAULT_SETTINGS),
            "devices": {},
            "groups": [],
            "wifiHistory": [],
            "nextNum": 1,
            "solo": None,
            "dupSerials": [],
        }
        self.ui = _default_ui()
        self.load()

    def load(self) -> None:
        raw_text = None
        try:
            raw_text = self.config_path.read_text(encoding="utf-8") if self.config_path.exists() else None
            if raw_text is None:
                state = {}
            else:
                state = json.loads(raw_text) or {}
                if not isinstance(state, dict):
                    raise ValueError("config.json is not an object")
        except Exception as e:  # corrupt config: never overwrite it
            self.state = self._fresh_state()
            self.save_blocked = True
            self.load_error = str(e)
            if raw_text is not None:
                try:
                    self.config_path.with_name(
                        self.config_path.name + time.strftime(".unreadable-%Y%m%d-%H%M%S")
                    ).write_text(raw_text, encoding="utf-8")
                except OSError:
                    pass
            state = None
        if state is not None:
            merged = self._fresh_state()
            merged.update(state)
            settings = dict(DEFAULT_SETTINGS)
            settings.update(state.get("settings") or {})
            merged["settings"] = settings
            merged["devices"] = state.get("devices") if isinstance(state.get("devices"), dict) else {}
            merged["groups"] = list(state.get("groups") or [])
            merged["wifiHistory"] = list(state.get("wifiHistory") or [])
            merged["dupSerials"] = list(state.get("dupSerials") or [])
            merged["solo"] = state.get("solo") or None
            try:
                merged["nextNum"] = max(1, int(state.get("nextNum") or 1))
            except (TypeError, ValueError):
                merged["nextNum"] = 1
            for m in merged["devices"].values():
                if isinstance(m, dict):
                    m.setdefault("label", "")
                    m.setdefault("num", 0)
                    m.setdefault("groups", [])
            self.state = merged
            # migrations matching the C# Store.Load
            s = self.state["settings"]
            try:
                rev = int(s.get("rev") or 0)
            except (TypeError, ValueError):
                rev = 0
            if rev < 3:
                if s.get("thumbMaxSize") == 480 and (
                    (s.get("thumbBitRate") == 300_000 and s.get("thumbFps") == 10)
                    or (s.get("thumbBitRate") == 150_000 and s.get("thumbFps") == 5)
                ):
                    s["thumbBitRate"] = 600_000
                    s["thumbFps"] = 15
                s["rev"] = 3
            if rev < 4:
                s["softwareEncoder"] = False
                s["rev"] = 4
            if not str(s.get("screenshotDir") or "").strip():
                s["screenshotDir"] = str(self.data_dir.parent / "screenshots")
        try:
            if self.ui_path.exists():
                ui = json.loads(self.ui_path.read_text(encoding="utf-8"))
                if isinstance(ui, dict):
                    base = _default_ui()
                    base.update(ui)
                    self.ui = base
        except Exception:
            self.ui = _default_ui()

    def _fresh_state(self) -> dict:
        return {
            "settings": dict(DEFAULT_SETTINGS),
            "devices": {},
            "groups": [],
            "wifiHistory": [],
            "nextNum": 1,
            "solo": None,
            "dupSerials": [],
        }

    @property
    def settings(self) -> dict:
        return self.state["settings"]

    def meta(self, hw_id: str) -> dict:
        with self.lock:
            m = self.state["devices"].get(hw_id)
            if m is None:
                nums = [int(x.get("num") or 0) for x in self.state["devices"].values() if isinstance(x, dict)]
                nxt = max(int(self.state.get("nextNum") or 1), (max(nums) + 1) if nums else 1)
                m = {"label": "", "num": nxt, "groups": []}
                self.state["devices"][hw_id] = m
                self.state["nextNum"] = nxt + 1
                self.save()
            return m

    def suspend_saving(self) -> None:
        self.save_blocked = True
        self.ui_blocked = True

    def save(self) -> None:
        with self.lock:
            if self._save_timer is None:
                self._save_timer = threading.Timer(0.3, self.flush)
                self._save_timer.daemon = True
            self._save_timer.cancel()
            self._save_timer = threading.Timer(0.3, self.flush)
            self._save_timer.daemon = True
            self._save_timer.start()

    def save_ui(self) -> None:
        with self.lock:
            if self._ui_timer is not None:
                self._ui_timer.cancel()
            self._ui_timer = threading.Timer(0.5, self.flush_ui)
            self._ui_timer.daemon = True
            self._ui_timer.start()

    def flush(self) -> None:
        if self.save_blocked:
            return
        with self.lock:
            data = json.dumps(self.state, ensure_ascii=False, indent=2)
        try:
            if self.config_path.exists():
                bak = self.config_path.with_name(self.config_path.name + ".bak")
                bak.write_text(self.config_path.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass
        self._atomic_write(self.config_path, data)

    def flush_ui(self) -> None:
        if self.ui_blocked:
            return
        with self.lock:
            data = json.dumps(self.ui, ensure_ascii=False, indent=2)
        self._atomic_write(self.ui_path, data)

    def _atomic_write(self, path: Path, text: str) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass
