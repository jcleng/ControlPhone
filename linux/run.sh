#!/usr/bin/env bash
# Run ControlPhone on Linux (Python + PySide6 UI).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"

if ! command -v adb >/dev/null 2>&1 && [ ! -x "${ADB:-}" ] && [ ! -x "$HERE/../vendor/platform-tools/adb" ]; then
  echo "Warning: adb not found in PATH. Install Android platform-tools (e.g. sudo apt install adb)." >&2
fi

if ! "$PY" -c "import PySide6, av, numpy" >/dev/null 2>&1; then
  echo "Missing Python dependencies (PySide6, av, numpy). Run: $PY -m pip install -r \"$HERE/requirements.txt\"" >&2
  exit 1
fi
if [ -z "${CP_SCRCPY_SERVER:-}" ] && ! ls "$HERE"/../vendor/scrcpy-*/scrcpy-server >/dev/null 2>&1; then
  case " $* " in
    *" --selftest "*) : ;;  # self-test uses fake devices: no scrcpy-server needed
    *)
      echo "scrcpy-server not found; fetching it with linux/setup.py ..." >&2
      "$PY" "$HERE/setup.py" || true
      ;;
  esac
fi
# adb from vendor scrcpy dir when present and not in PATH
if [ -z "${ADB:-}" ] && ! command -v adb >/dev/null 2>&1; then
  for c in "$HERE"/../vendor/scrcpy-linux-*/adb; do
    [ -x "$c" ] && export ADB="$c" && break
  done
fi

cd "$HERE"
exec env PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m controlphone "$@"
