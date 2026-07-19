from __future__ import annotations

import csv
from pathlib import Path
import threading
import time
from typing import Any

from .schema import CSV_FIELDS


class BufferedCsvWriter:
    def __init__(self, path: str | Path, *, batch_size: int = 200, flush_interval_s: float = 1.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("w", encoding="utf-8", newline="")
        self._writer = csv.DictWriter(self._file, fieldnames=CSV_FIELDS, extrasaction="ignore")
        self._writer.writeheader()
        self._buffer: list[dict[str, Any]] = []
        self._batch_size = max(1, batch_size)
        self._flush_interval_s = max(0.05, flush_interval_s)
        self._last_flush = time.monotonic()
        self._lock = threading.Lock()
        self.closed = False

    def write(self, record: dict[str, Any]) -> None:
        with self._lock:
            if self.closed:
                raise RuntimeError("CSV writer is already closed")
            normalized = dict(record)
            if isinstance(normalized.get("packet_ok"), bool):
                normalized["packet_ok"] = "true" if normalized["packet_ok"] else "false"
            self._buffer.append(normalized)
            now = time.monotonic()
            if len(self._buffer) >= self._batch_size or now - self._last_flush >= self._flush_interval_s:
                self._flush_locked()

    def _flush_locked(self) -> None:
        if self._buffer:
            self._writer.writerows(self._buffer)
            self._buffer.clear()
        self._file.flush()
        self._last_flush = time.monotonic()

    def flush(self) -> None:
        with self._lock:
            if not self.closed:
                self._flush_locked()

    def close(self) -> None:
        with self._lock:
            if self.closed:
                return
            self._flush_locked()
            self._file.close()
            self.closed = True

    def __enter__(self) -> "BufferedCsvWriter":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class RawBinaryWriter:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("wb")
        self._lock = threading.Lock()
        self.closed = False

    def write(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            if not self.closed:
                self._file.write(data)

    def close(self) -> None:
        with self._lock:
            if self.closed:
                return
            self._file.flush()
            self._file.close()
            self.closed = True

