# ControlPhone for Linux (Python UI)

A native Linux desktop port of ControlPhone 2 (the Windows C#/WPF app in `native/`) written in Python with **PySide6 (Qt 6)** and **PyAV (FFmpeg)**. It talks to the adb server directly over its socket (127.0.0.1:5037), runs one `scrcpy-server 5.0` session per phone and decodes H.264 on a per-phone thread. It shares `data/config.json` (names, numbers, groups, settings) and the translations in `public/js/lang/*.js` with the web and Windows versions.

## Requirements

- Linux with X11 or Wayland and a working desktop session
- Python 3.10+
- `adb` in `PATH` (Android platform-tools; e.g. `sudo apt install adb`)
- `scrcpy-server` 5.0 — fetched by `linux/setup.py` into `vendor/scrcpy-linux-x86_64-v5.0/`, or point `CP_SCRCPY_SERVER` at an existing `scrcpy-server` file
- Optional: `scrcpy` in `PATH` (or in `vendor/scrcpy-linux-x86_64-v5.0/scrcpy`) for *Open with scrcpy* and *OTG mode*

Install Python dependencies (system Python or a virtualenv):

```bash
python3 -m pip install -r linux/requirements.txt
python3 linux/setup.py          # downloads scrcpy v5.0 for Linux (only if not in vendor/)
```

## Run

```bash
linux/run.sh
# or
cd linux && python3 -m controlphone
```

Options:

```text
--single ADDR     only connect/control one phone and show it large
--lang CODE       UI language: vi, en, zh-CN, zh-TW, de, fr
--data-dir DIR    data directory (default: <repo>/data or $CP_DATA_DIR)
--scrcpy-server F path to scrcpy-server
--selftest DIR    render offscreen screenshots with fake devices (XDG/offscreen) and exit
```

Environment variables: `ADB` (adb binary path), `ANDROID_ADB_SERVER_PORT` (default 5037), `CP_DATA_DIR`, `CP_SCRCPY_SERVER`, `CP_KEEP_ADB`, `QT_QPA_PLATFORM`.

## On each phone

Android 5.0+ with **Developer options → USB debugging** enabled; plug in and tap **Allow**.

## Features (first release)

- USB / Wi-Fi connections: IP:port connect, Wi-Fi history, LAN scan (follows the PC's netmask up to /22), pairing code (Android 11+), USB → Wi-Fi (`adb tcpip`) and Wi-Fi → USB, restart ADB, remove offline devices
- Live grid of phone screens (flow layout, tile size slider, fit-to-screen, sort by number/name/status/battery, filters & groups with per-filter select), hide offline, solo ("show only these phones")
- Large single-phone view (HQ stream) with prev/next, focus mode (other tiles stop decoding), tool column, and footer (apps, files, info, scrcpy)
- Touch: mouse on a phone screen = finger (tap/swipe/long-press, drag off the edge lifts the finger), right-click or side button = Back, middle button = Home, wheel scroll (Shift + wheel in grid, Alt + drag pinch), fast fling tail, Shift+click range selection, .apk drag & drop install
- Keyboard: typing while hovering a tile or with the large view focused sends text to that phone (IME commit, e.g. Vietnamese Telex); arrow/navigation keys; F3 toggles sync; Ctrl+A / Esc select; Ctrl+V pastes PC clipboard to selected phones; Ctrl+click multi-select and automatic group sync
- Batch tools for selected phones: Back/Home/Recents/Power/Volume/Unlock/Screen off-on, text, paste, apps (open/stop/clear/uninstall), install APK, push files, open URL, ADB shell (with root option & history), screenshots (saved to `screenshots/`), brightness, stay-awake, reboot, USB↔Wi-Fi, root check, persist ADB key, persistent ADB WiFi
- Tile right-click menu: zoom, install APK, import/export files, ADB commands submenu (device info, battery, storage, RAM, IP/WiFi, current app, installed apps, WiFi/data on/off, clear cache, close background apps, battery 100%/restore, custom command, reboot), network settings, system settings, pause/resume viewing, rename, renumber, groups, apps, info, screenshot, native scrcpy, reconnect, reboot
- File browser per phone: list, enter folders, upload, download, delete (only `/sdcard`, `/storage`, `/data/local/tmp`)
- Diagnostics dialog (adb connections vs tiles, probe errors, copy report)
- Settings: grid quality presets/custom (size/bitrate/fps), HQ quality, parallel start/jobs, preferred transport, auto-reconnect Wi-Fi, ADB key auto-persist, power-on/screen-off on connect, focus viewer, theme, screenshot folder
- Theme (dark/light) and languages (vi, en, zh-CN, zh-TW, de, fr) from `public/js/lang/*.js`
- Rooted phones: automatic ADB key persistence (`/data/misc/adb/adb_keys`) and Android 11+ revocation timeout disabled (`adb_allowed_connection_time=0`)
- Data stored in `data/config.json` (compatible with web/C#) and `data/linux-ui.json`; session log on scrcpy start failure in `data/logs/scrcpy-<serial>.log`
- Keyboard shortcuts: `Ctrl+A` select all · `Esc` deselect / close viewer · `F3` toggle sync · `Ctrl+V` paste to selected phones · `Ctrl+wheel` or `Ctrl+=` / `Ctrl+-` resize tiles

Not in this first release (planned follow-ups): OTG/LAN auto-discovery loop (`lanAuto`), autoboot `n9autoboot.rc` installer, recovery/TWRP helper, xwdb healing, PC keyboard APK, import from older data folders, other-adb-server detection/kill, start-up mode chooser window (`--single` covers single-phone mode).

## Structure

```
linux/
  requirements.txt  run.sh  setup.py  README.md
  controlphone/
    __main__.py    entry point & offscreen self-test harness
    store.py       config.json + linux-ui.json persistence
    i18n.py        parses public/js/lang/*.js
    adb.py         socket adb client, track-devices-l, persist key, stop adb
    protocol.py    scrcpy 5.0 control messages
    scrcpy.py      ScrcpySession (video + control sockets, encoder picking, keep-alive)
    decoder.py     PyAV H.264 decoder + double-buffered frames
    devices.py     DeviceManager + PhoneDevice
    actions.py     batch operations, LAN scan, file/app listing, scrcpy launcher
    phonecontrol.py named key/control actions
    bridge.py      Qt signals for cross-thread notifications
    fakedevices.py fake devices for UI self-test
    ui/
      theme.py     palettes + QSS
      widgets.py   icons, toasts, task cards, flow layout, base dialog
      tile.py      painted phone tile
      viewer.py    large view
      dialogs.py   all dialogs
      main_window.py
  tests/
```

## Tests

```bash
cd linux
python3 -m pytest tests -q
QT_QPA_PLATFORM=offscreen PYTHONPATH=. python3 -m controlphone --selftest /tmp/cp-shots
```

## Troubleshooting

- **No devices appear** — check `adb devices` in a terminal and that `adb` is in `PATH`. The sidebar footer shows the adb and scrcpy-server paths in use and `data/logs/scrcpy-<serial>.log` has the scrcpy-server output when a stream fails to start.
- **Tile stuck on "Connecting…"** — right-click → "Kết nối lại luồng hình" or restart ADB in the sidebar.
- **Wi-Fi connection refused** — some ROMs block ADB over TCP (common on Samsung Android 11+); use the pairing-code dialog.
- **OpenGL/Qt platform issues** — set `QT_QPA_PLATFORM=wayland` or `xcb` explicitly.
