"""H.264 decoding via PyAV with a double-buffered frame store."""
from __future__ import annotations

import threading
import time
from typing import Callable

import av
import numpy as np


class FrameBuffer:
    """Latest BGRA frame (numpy HxWx4 uint8). Double-buffered: decoder publishes, UI takes."""

    def __init__(self):
        self._lock = threading.Lock()
        self._front: np.ndarray | None = None
        self._dirty = False
        self.frames = 0
        self.size = (0, 0)

    def publish(self, arr: np.ndarray) -> None:
        with self._lock:
            self._front = arr
            self._dirty = True
            self.frames += 1
            h, w = arr.shape[:2]
            self.size = (w, h)

    def take(self) -> tuple[np.ndarray, int] | None:
        with self._lock:
            if not self._dirty or self._front is None:
                return None
            self._dirty = False
            return self._front, self.frames

    def mark_dirty(self) -> None:
        with self._lock:
            self._dirty = self._front is not None


class H264Decoder:
    """FFmpeg H.264 decoder through PyAV. One instance per video stream."""

    def __init__(self, threads: int = 1, on_need_key: Callable[[], None] | None = None):
        self.threads = max(1, threads)
        self.output = FrameBuffer()
        self.error: str | None = None
        self.on_need_key = on_need_key
        self._ctx: av.CodecContext | None = None
        self._config: bytes | None = None
        self._wait_key = True
        self._lock = threading.Lock()
        self._open()

    def _open(self) -> None:
        try:
            ctx = av.CodecContext.create("h264", "r")
            ctx.options = {"threads": str(self.threads), "flags": "+low_delay", "flags2": "+fast"}
            self._ctx = ctx
        except Exception as e:  # noqa: BLE001
            self._ctx = None
            self.error = f"FFmpeg H.264 decoder unavailable: {e}"

    def resume(self) -> None:
        self._wait_key = True

    def flush(self) -> None:
        self._wait_key = True
        self._config = None
        self._open()

    def feed(self, is_config: bool, is_key: bool, data: bytes) -> None:
        if self._ctx is None:
            return
        with self._lock:
            if is_config:
                self._config = data
                self._wait_key = True
                return
            if self._wait_key and not is_key:
                return
            if is_key:
                self._wait_key = False
            payload = (self._config + data) if (is_key and self._config) else data
            try:
                pkt = av.Packet(payload)
                frames = self._ctx.decode(pkt)
            except Exception as e:  # noqa: BLE001
                self.error = str(e)
                try:
                    self._ctx.decode(None)
                except Exception:  # noqa: BLE001
                    pass
                self._open()
                self._wait_key = True
                if self.on_need_key:
                    self.on_need_key()
                return
            if frames:
                frame = frames[-1]
                try:
                    # PyAV returns a strided view; QImage needs contiguous rows
                    arr = np.ascontiguousarray(frame.to_ndarray(format="bgra"))
                except Exception as e:  # noqa: BLE001
                    self.error = str(e)
                    return
                self.output.publish(arr)
