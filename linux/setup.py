#!/usr/bin/env python3
"""Download the official scrcpy Linux release (portable) to vendor/scrcpy-linux-v5.0.

Only the scrcpy-server (pushed to the phones) and optionally the scrcpy binary (used for
"OTG mode" / "open with scrcpy") are needed by the Linux Python UI.
Usage: python3 linux/setup.py [--force]
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

VERSION = "v5.0"
ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
TARGET = VENDOR / f"scrcpy-linux-x86_64-{VERSION}"
# Official assets: scrcpy-server-v5.0 (the universal server jar pushed to phones) and the Linux tarball
# (optional: only needed for "open with scrcpy" / OTG mode). SHA-256 values from the release's SHA256SUMS.txt.
SERVER_URL = f"https://github.com/Genymobile/scrcpy/releases/download/{VERSION}/scrcpy-server-{VERSION}"
SERVER_SHA256 = "26cbc9ad0aced6c2282455bef4fb43462605c1f8758c74b4ab1dbf818c229daa"
URL = f"https://github.com/Genymobile/scrcpy/releases/download/{VERSION}/scrcpy-linux-x86_64-{VERSION}.tar.gz"
SHA256 = "f052ad9eb981879e8c5f066c5ef122b39b6c9853b383d6497219030e6549baed"


def already_present() -> bool:
    if (TARGET / "scrcpy-server").is_file():
        return True
    if Path(__file__).resolve().parent.joinpath("controlphone", "scrcpy-server").is_file():
        return True
    return any((VENDOR).glob("scrcpy-*/scrcpy-server"))


def download(url: str, dest: Path, redirects: int = 5) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "ControlPhone-setup"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        if resp.status in (301, 302, 303, 307, 308) and redirects > 0:
            loc = resp.headers.get("Location")
            if loc:
                download(loc, dest, redirects - 1)
                return
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status} — {url}")
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        with dest.open("wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total and sys.stdout.isatty():
                    sys.stdout.write(f"\r  {got / 1048576:.1f} / {total / 1048576:.1f} MB")
                    sys.stdout.flush()
        if sys.stdout.isatty():
            sys.stdout.write("\n")


def _sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _download_verified(url: str, dest: Path, expected: str) -> bool:
    try:
        download(url, dest)
    except Exception as e:  # noqa: BLE001
        print(f"Download failed: {e}", file=sys.stderr)
        dest.unlink(missing_ok=True)
        return False
    if expected and _sha(dest) != expected:
        print(f"SHA-256 mismatch for {dest.name} — removed.", file=sys.stderr)
        dest.unlink(missing_ok=True)
        return False
    return True


def main() -> int:
    force = "--force" in sys.argv
    local_server = Path(__file__).resolve().parent / "controlphone" / "scrcpy-server"
    if already_present() and not force:
        print(f"scrcpy-server already present: {local_server if local_server.is_file() else TARGET}")
        return 0
    VENDOR.mkdir(parents=True, exist_ok=True)
    TARGET.mkdir(parents=True, exist_ok=True)
    server_dst = TARGET / "scrcpy-server"
    print(f"Downloading scrcpy-server {VERSION} from GitHub (Genymobile/scrcpy)...")
    if not _download_verified(SERVER_URL, server_dst, SERVER_SHA256):
        print("Could not download scrcpy-server.", file=sys.stderr)
        return 1
    print(f"scrcpy-server OK ({server_dst.stat().st_size} bytes, SHA-256 verified)")
    # make it immediately usable by the app even if vendor/ is not looked at
    if not local_server.exists() or force:
        local_server.write_bytes(server_dst.read_bytes())
    # optional: the Linux scrcpy binary (used only for "open with scrcpy" / OTG mode)
    archive = VENDOR / f"scrcpy-linux-x86_64-{VERSION}.tar.gz"
    print(f"Downloading optional scrcpy {VERSION} Linux release (for scrcpy window / OTG mode)...")
    if _download_verified(URL, archive, SHA256):
        try:
            with tarfile.open(archive, "r:gz") as tf:
                members = []
                for m in tf.getmembers():
                    name = Path(m.name)
                    if name.is_absolute() or ".." in name.parts:
                        continue
                    members.append(m)
                tf.extractall(VENDOR, members=members)
            roots = [p for p in VENDOR.glob("scrcpy-*") if p.is_dir()]
            extracted = next((p for p in roots if "linux" in p.name.lower()), None)
            if extracted and extracted != TARGET:
                shutil.rmtree(TARGET, ignore_errors=True)
                extracted.rename(TARGET)
            bin_path = TARGET / "scrcpy"
            if bin_path.is_file():
                os.chmod(bin_path, 0o755)
        except Exception as e:  # noqa: BLE001
            print(f"Could not extract optional scrcpy release: {e}", file=sys.stderr)
    else:
        print("Optional scrcpy binary not downloaded (the UI still works without it).", file=sys.stderr)
    archive.unlink(missing_ok=True)
    print(f"Done: {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
