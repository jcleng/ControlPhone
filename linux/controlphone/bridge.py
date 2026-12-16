"""Qt signal bridge: background threads emit signals, the UI thread receives them queued."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, Signal


class Bridge(QObject):
    devicesChanged = Signal()
    log = Signal(str, str)  # level, message
    clipboard = Signal(str, str)  # device id, text
    taskUpdated = Signal(object)  # BatchTask
    toast = Signal(str, str, int)  # message, kind, ms
    trackList = Signal(object)
    callMain = Signal(object)

    def __init__(self):
        super().__init__()
        self._pending = False
        self._lock = threading.Lock()

    def changed(self) -> None:
        """Debounced (~100 ms) device-changed notification, safe to call from any thread."""
        with self._lock:
            if self._pending:
                return
            self._pending = True

        def fire():
            time.sleep(0.1)
            with self._lock:
                self._pending = False
            try:
                self.devicesChanged.emit()
            except RuntimeError:
                pass

        threading.Thread(target=fire, daemon=True).start()
