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
# Official Linux release: https://github.com/Genymobile/scrcpy/releases/download/v5.0/scrcpy-linux-x86_64-v5.0.tar.gz
# SHA-256 from the release's SHA256SUMS.txt (verified on download like tools/setup.js does for Windows).
URL = f"https://github.com/Genymobile/scrcpy/releases/download/{VERSION}/scrcpy-linux-x86_64-{VERSION}.tar.gz"
SHA256 = "f052ad9eb981879e8c5f066c5ef122b39b6c9853b383d6497219030e6549baed"


def already_present() -> bool:
    if (TARGET / "scrcpy-server").is_file():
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


def main() -> int:
    force = "--force" in sys.argv
    if already_present() and not force:
        print(f"scrcpy-server already present: {TARGET}")
        return 0
    VENDOR.mkdir(parents=True, exist_ok=True)
    archive = VENDOR / f"scrcpy-linux-{VERSION}.tar.gz"
    print(f"Downloading scrcpy {VERSION} from GitHub (Genymobile/scrcpy)...")
    try:
        download(URL, archive)
    except Exception as e:  # noqa: BLE001
        print(f"Download failed: {e}", file=sys.stderr)
        if archive.exists():
            archive.unlink()
        return 1
    data = archive.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        archive.unlink(missing_ok=True)
        print(f"SHA-256 mismatch ({digest}) — downloaded file removed.", file=sys.stderr)
        return 1
    print("SHA-256 OK. Extracting...")
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        allowed = []
        for m in members:
            name = Path(m.name)
            if name.is_absolute() or ".." in name.parts:
                continue
            allowed.append(m)
        tf.extractall(VENDOR, members=allowed)
    archive.unlink()
    # find extracted root
    roots = [p for p in VENDOR.glob("scrcpy-*") if p.is_dir()]
    extracted = next((p for p in roots if "linux" in p.name.lower()), TARGET)
    if extracted != TARGET and extracted.exists():
        if TARGET.exists():
            shutil.rmtree(TARGET)
        extracted.rename(TARGET)
    server = TARGET / "scrcpy-server"
    if not server.is_file():
        print(f"scrcpy-server not found in {TARGET}", file=sys.stderr)
        return 1
    scrcpy_bin = TARGET / "scrcpy"
    if scrcpy_bin.is_file():
        os.chmod(scrcpy_bin, 0o755)
    print(f"Done: {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
