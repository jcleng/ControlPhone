# ControlPhone Linux Python UI — Design

Date: 2026-12-16
Branch: `feat/linux-python-ui`

## Goal
Port the ControlPhone native desktop experience (currently Windows C#/WPF in `native/`) to Linux as a standalone Python + PySide6 (Qt6) application under `linux/`. The first release covers the core feature set; advanced Windows-native features (OTG/LAN auto-discovery, autoboot, recovery/TWRP helper, xwdb healing, PC keyboard APK) are deferred.

## Decisions (confirmed)
- GUI framework: **PySide6 / Qt6**.
- Video decode: **PyAV (`av`)** per-session decode thread (no system FFmpeg dependency).
- Scope: **core-first** — connections, live grid + large view, touch/keyboard/sync control, batch basics (keys, text/paste, URL, Shell, screenshot), APK install & file push, file browser, settings/theme/languages, WiFi auto-reconnect, LAN scan & pairing, USB↔WiFi, root key persistence.
- Location: standalone `linux/` directory. Nothing under `native/`, `server/` or `public/` is modified except shared config/i18n compatibility.
- Concurrency: **threaded core + Qt signals**. Background threads never block the UI thread.
- Self-contained decisions made without further questions (user instruction): implementation plan written directly; tests via pytest + Qt offscreen; scripts `linux/run.sh`, `linux/setup.py`.

## Architecture
```
linux/
  requirements.txt   run.sh   setup.py   README.md
  controlphone/
    __init__.py __main__.py
    store.py        # data/config.json (compatible with web/C#) + data/linux-ui.json
    i18n.py         # parses public/js/lang/*.js, t(text, *args)
    adb.py          # socket ADB client: track-devices-l, shell, exec, push/install, persist key, LAN helpers
    protocol.py     # scrcpy 5.0 control messages
    scrcpy.py       # ScrcpySession: video+control sockets, shell log tail, reconnect reason, encoder picking
    decoder.py      # PyAV H264 decoder + FrameBuffer (double buffer)
    devices.py      # DeviceManager: device model, transport merging, session lifecycle, info refresh, WiFi reconnect
    actions.py      # Actions: batch tasks (shell/install/push/url/apps/screenshot/tcpip/tousb/root/brightness...), scan, pair
    bridge.py       # Qt QObject signal bridge (queued cross-thread delivery)
    ui/
      theme.py      # dark/light palettes + QSS
      main_window.py
      tile.py       # PhoneTile widget: canvas frame, overlays, mouse touch, selection, context menu
      viewer.py     # large single-device view
      dialogs.py    # settings, scan, pair, info, groups, shell, apps, files, donate, diagnostics, task results
      widgets.py    # toasts, task cards, flow layout, icons
  tests/
```

### Threading
- ADB track thread: `host:track-devices-l`, reconnect on failure, emit device changes.
- Per device: `thumb` ScrcpySession (grid) and on-demand `hq` session (viewer); each has a control reader thread + video reader/decoder thread (decode inline on the video thread, like C#), writer thread batching control messages (dedupe stale touch moves, keep-alives every ~1s).
- Limiters for start/info/probe/batch concurrency.
- All cross-thread notifications go through `Bridge` Qt signals (queued connection); UI never blocks on ADB.

### Linux specifics
- ADB path: `$ADB` → `PATH` (`shutil.which('adb')`) → `vendor/platform-tools/adb`.
- scrcpy-server: reuse `vendor/scrcpy-*/scrcpy-server` or `$CP_SCRCPY_SERVER`; `linux/setup.py` downloads official scrcpy Linux release (v5.0) verified by SHA-256 if missing.
- ADB pubkey: `$ANDROID_VENDOR_KEYS` or `$HOME/.android/adbkey.pub`.
- Settings default `killAdbOnExit` = False (same effective behaviour as C# default).
- External `scrcpy` command picked from `PATH`/`vendor` for native window/OTG.

### UI
- Top bar: sidebar toggle, brand, online/total, selected count, bandwidth, sync toggle, solo pill, live toggle, tile size slider, fit, sort, language, donate, theme, settings.
- Sidebar: search, filters with counts, groups, connection panel (address, history, USB→WiFi, LAN scan, pairing, scrcpy OTG, restart ADB, diagnostics, remove offline).
- Action bar: select all/none/invert, device keys, text, paste, apps, install APK, push files, URL, shell, screenshot, more menu.
- Grid: flow layout of tiles; tile displays live frame + number/title/battery/model/transport/error overlays; click select, Ctrl+click toggle, Shift+click range, drag marquee select, double-click header zoom, context menu; mouse = touch; keyboard typing to hovered/viewer phone; Ctrl+V paste; F3 sync toggle; Ctrl+A, Esc.
- Viewer: large screen with tools, prev/next, close; focus mode hides grid when enabled.
- Toasts + task cards bottom-right; settings/scan/pair/etc. dialogs; translations loaded from `public/js/lang/*.js`.

### Testing
- pytest unit tests: store round-trip, protocol bytes, i18n, addr parsing, limiter, host scanning helpers.
- Qt offscreen smoke test: build main window with fake manager data, render, open dialogs/screenshot.
- Manual real-device verification documented in `linux/README.md`.

## Out of scope (first version)
OTG/LAN auto-discovery (`lanAuto` scanning loop), autoboot (`n9autoboot.rc`), recovery/TWRP helper, xwdb healing, PC keyboard APK, data import from old versions, self-test screenshot harness, other-ADB-server detection/kill.
