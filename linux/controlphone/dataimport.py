"""Import data (numbers, names, groups, settings) from older ControlPhone versions' data folders.
Ported from native/ControlPhone/Core/DataImport.cs."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .store import Store


@dataclass
class Candidate:
    dir: str
    phones: int
    modified: float


def _norm(p: str | Path) -> str:
    try:
        return str(Path(p).resolve()).rstrip("/\\")
    except OSError:
        return str(p)


def find_previous(own_data_dir: str | Path | None = None, exe_dir: str | Path | None = None, user_folders: bool = True) -> list[Candidate]:
    own = _norm(own_data_dir or (STORE_DIR[0] if STORE_DIR else Path.cwd()))
    found: dict[str, Candidate] = {}
    homes = [Path(os.path.expanduser("~"))]
    try:
        # Inside Flatpak $HOME points at the private ~/.var/app/<id> directory, while the
        # host home (with the user's Downloads/Desktop/Documents) is the passwd entry home.
        import pwd

        real = Path(pwd.getpwuid(os.getuid()).pw_dir)
        if real not in homes:
            homes.append(real)
    except Exception:  # noqa: BLE001
        pass
    exe = Path(exe_dir) if exe_dir else Path.cwd()
    roots: list[tuple[Path, bool]] = [(exe.parent, False), (exe.parent.parent, False)]
    if user_folders:
        for home in homes:
            for name in ("Downloads", "Desktop", "Documents"):
                d = home / name
                if d.is_dir() and all(d != r for r, _ in roots):
                    roots.append((d, True))

    def try_dir(d: Path) -> None:
        data = d / "data"
        key = _norm(data)
        if key == own or key in found:
            return
        cfg = data / "config.json"
        if not cfg.is_file():
            return
        try:
            obj = json.loads(cfg.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        devs = obj.get("devices") if isinstance(obj, dict) else None
        phones = len(devs) if isinstance(devs, dict) else 0
        if phones > 0:
            found[key] = Candidate(str(data), phones, cfg.stat().st_mtime)

    for root, name_filter in roots:
        if not root.is_dir():
            continue
        try:
            if not name_filter:
                try_dir(root)
            subs = []
            for x in sorted(root.iterdir()):
                if x.is_dir():
                    subs.append(x)
                if len(subs) >= 300:
                    break
            for x in subs:
                if name_filter and "controlphone" not in x.name.lower():
                    continue
                try_dir(x)
                try:
                    children = [y for y in sorted(x.iterdir()) if y.is_dir()][:50]
                except OSError:
                    children = []
                for y in children:
                    try_dir(y)
        except OSError:
            continue
    return sorted(found.values(), key=lambda c: -c.modified)


def import_data(from_data_dir: str | Path, to_data_dir: str | Path | None = None) -> None:
    to = Path(to_data_dir) if to_data_dir else (STORE_DIR[0] if STORE_DIR else Path.cwd())
    to.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for name in ("config.json", "native-ui.json", "linux-ui.json"):
        src = Path(from_data_dir) / name
        if not src.is_file():
            continue
        dst = to / name
        if dst.exists():
            try:
                (to / f"{name}.before-import-{stamp}").write_bytes(dst.read_bytes())
            except OSError:
                pass
        dst.write_bytes(src.read_bytes())


# filled by the store module on import to avoid a circular import
STORE_DIR: list[Path] = []


def set_store_dir(path: Path) -> None:
    STORE_DIR[:] = [path]
