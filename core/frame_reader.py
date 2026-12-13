"""Interrupt stalled FFmpeg pipe reads, including on Windows."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable


class FrameReader:
    """One watchdog per process. Only time spent waiting for a frame counts."""

    def __init__(self, process: subprocess.Popen, timeout: float = 120,
                 cancelled: Callable[[], bool] | None = None):
        self.process = process
        self.timeout = timeout
        self.cancelled = cancelled
        self._condition = threading.Condition()
        self._deadline = None
        self._closed = False
        self._timed_out = False
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        with self._condition:
            while not self._closed:
                if self._deadline is None:
                    self._condition.wait()
                    continue
                left = self._deadline - time.monotonic()
                if left <= 0 or (self.cancelled and self.cancelled()):
                    self._timed_out = left <= 0
                    # Closing a buffered pipe while read() holds its lock can deadlock.
                    # Kill the writer first so the reading thread receives EOF.
                    try:
                        self.process.kill()
                    except OSError:
                        pass
                    return
                self._condition.wait(min(left, 0.2) if self.cancelled else left)

    def read(self, size: int) -> bytes:
        with self._condition:
            self._deadline = time.monotonic() + self.timeout
            self._condition.notify()
        try:
            # Popen's default buffered stdout reads up to size or EOF.
            data = self.process.stdout.read(size)
        finally:
            with self._condition:
                self._deadline = None
        if self._timed_out:
            raise RuntimeError(f"FFmpeg 读取画面超时（{self.timeout:g} 秒），请检查媒体文件和渲染器。")
        return data

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify()
        self._thread.join()
