"""Thread-safe real-time fan-out for the local IMU dashboard.

``RealtimeHub.publish`` is intentionally synchronous: serial/BLE readers can
call it from their worker thread without knowing which asyncio event loop runs
the web server.  Subscribers are asyncio queues owned by their respective
loops; delivery is bridged with ``call_soon_threadsafe``.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any


SENSOR_STATES = frozenset(
    {"connecting", "connected", "reconnecting", "disconnected"}
)


def _json_safe(value: Any) -> Any:
    """Return a detached value that FastAPI's strict JSON encoder can handle."""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_json_safe(item) for item in value]

    # numpy scalar values and similar objects usually expose item().
    item_method = getattr(value, "item", None)
    if callable(item_method):
        try:
            return _json_safe(item_method())
        except (TypeError, ValueError):
            pass
    return str(value)


class RealtimeHub:
    """Keep recent samples and fan them out to asynchronous subscribers.

    The record buffer is bounded to 1,000 samples by default, and each
    subscriber has a separate bounded queue.  When a slow browser falls behind,
    only its oldest queued event is discarded; acquisition and CSV logging are
    never blocked.
    """

    def __init__(self, max_records: int = 1000, max_raw_frames: int = 20) -> None:
        if max_records < 1:
            raise ValueError("max_records must be at least 1")
        if max_raw_frames < 1:
            raise ValueError("max_raw_frames must be at least 1")

        self._records: deque[dict[str, Any]] = deque(maxlen=max_records)
        self._raw_frames: deque[dict[str, Any]] = deque(maxlen=max_raw_frames)
        self._publish_times: deque[float] = deque()
        self._metrics: dict[str, Any] = {}
        self._status: dict[str, Any] = {
            "sensor_state": "disconnected",
            "updated_at": None,
        }
        self._published = 0
        self._invalid_records = 0
        self._subscriber_dropped = 0

        self._lock = threading.RLock()
        self._subscribers: dict[
            int, tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]
        ] = {}
        self._next_subscriber_id = 1

    @property
    def max_records(self) -> int:
        """Maximum number of records included in a snapshot."""

        return self._records.maxlen or 0

    def publish(
        self,
        record: dict[str, Any],
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Store and broadcast one record without blocking the producer.

        This method is safe to call from the main thread, a serial worker, a
        Bleak callback, or the web server's asyncio loop.  The returned event is
        useful in tests and should be treated as immutable.
        """

        if not isinstance(record, Mapping):
            raise TypeError("record must be a dictionary-like mapping")
        if metrics is not None and not isinstance(metrics, Mapping):
            raise TypeError("metrics must be a dictionary-like mapping or None")

        safe_record = _json_safe(record)
        if not isinstance(safe_record, dict):  # Defensive; Mapping above guarantees this.
            safe_record = dict(record)

        now = time.monotonic()
        with self._lock:
            self._published += 1
            if safe_record.get("packet_ok") is False:
                self._invalid_records += 1

            self._records.append(safe_record)
            raw_frame = self._make_raw_frame(safe_record)
            if raw_frame is not None:
                self._raw_frames.append(raw_frame)

            self._publish_times.append(now)
            cutoff = now - 2.0
            while self._publish_times and self._publish_times[0] < cutoff:
                self._publish_times.popleft()

            if metrics is not None:
                safe_metrics = _json_safe(metrics)
                if isinstance(safe_metrics, dict):
                    self._metrics.update(safe_metrics)

            effective_metrics = self._effective_metrics_locked()
            event = {
                "type": "record",
                "record": safe_record,
                "metrics": effective_metrics,
            }
            subscribers = list(self._subscribers.items())

        self._broadcast(event, subscribers)
        return event

    def publish_status(
        self,
        sensor_state: str,
        details: Mapping[str, Any] | None = None,
        metrics: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Synchronously publish a sensor connection-state transition.

        Status delivery uses the same bounded, thread-safe subscriber queues as
        records.  A stalled browser can therefore never block BLE/serial
        acquisition.  ``details`` is replaced on every transition so an old
        disconnect error does not linger after a successful reconnect.
        """

        normalized_state = str(sensor_state).strip().lower()
        if normalized_state not in SENSOR_STATES:
            allowed = ", ".join(sorted(SENSOR_STATES))
            raise ValueError(f"sensor_state must be one of: {allowed}")
        if details is not None and not isinstance(details, Mapping):
            raise TypeError("details must be a dictionary-like mapping or None")
        if metrics is not None and not isinstance(metrics, Mapping):
            raise TypeError("metrics must be a dictionary-like mapping or None")

        safe_details = _json_safe(details or {})
        if not isinstance(safe_details, dict):  # Defensive; Mapping guarantees this.
            safe_details = {}
        status = {
            **safe_details,
            "sensor_state": normalized_state,
            "updated_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        }

        with self._lock:
            self._status = status
            if metrics is not None:
                safe_metrics = _json_safe(metrics)
                if isinstance(safe_metrics, dict):
                    self._metrics.update(safe_metrics)
            # Keep heartbeat-only clients informed even when no records arrive.
            self._metrics["sensor_state"] = normalized_state
            event = {
                "type": "status",
                "status": dict(status),
                "sensor_state": normalized_state,
                "metrics": self._effective_metrics_locked(),
            }
            subscribers = list(self._subscribers.items())

        self._broadcast(event, subscribers)
        return event

    def publish_metrics(self, metrics: Mapping[str, Any]) -> dict[str, Any]:
        """Synchronously merge and broadcast metrics without publishing a record."""

        if not isinstance(metrics, Mapping):
            raise TypeError("metrics must be a dictionary-like mapping")
        safe_metrics = _json_safe(metrics)
        if not isinstance(safe_metrics, dict):  # Defensive; Mapping guarantees this.
            safe_metrics = {}
        supplied_state = safe_metrics.get("sensor_state")
        normalized_state: str | None = None
        if supplied_state is not None:
            normalized_state = str(supplied_state).strip().lower()
            if normalized_state not in SENSOR_STATES:
                allowed = ", ".join(sorted(SENSOR_STATES))
                raise ValueError(f"sensor_state must be one of: {allowed}")

        with self._lock:
            self._metrics.update(safe_metrics)
            if normalized_state is not None:
                self._status = {
                    **self._status,
                    "sensor_state": normalized_state,
                    "updated_at": datetime.now()
                    .astimezone()
                    .isoformat(timespec="milliseconds"),
                }
            event = {
                "type": "metrics",
                "metrics": self._effective_metrics_locked(),
                "status": dict(self._status),
            }
            subscribers = list(self._subscribers.items())

        self._broadcast(event, subscribers)
        return event

    def snapshot(self) -> dict[str, Any]:
        """Return a detached, JSON-safe snapshot of current dashboard state."""

        with self._lock:
            records = [dict(record) for record in self._records]
            raw_frames = [dict(frame) for frame in self._raw_frames]
            latest = dict(records[-1]) if records else None
            return {
                "records": records,
                "latest": latest,
                "metrics": self._effective_metrics_locked(),
                "status": dict(self._status),
                "sensor_state": self._status["sensor_state"],
                "raw_frames": raw_frames,
                "buffer_capacity": self.max_records,
                "record_count": len(records),
            }

    @asynccontextmanager
    async def subscriber(
        self, max_queue: int = 256
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Register an asyncio queue for the lifetime of an ``async with`` block."""

        if max_queue < 1:
            raise ValueError("max_queue must be at least 1")
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue)
        with self._lock:
            subscriber_id = self._next_subscriber_id
            self._next_subscriber_id += 1
            self._subscribers[subscriber_id] = (loop, queue)
        try:
            yield queue
        finally:
            with self._lock:
                self._subscribers.pop(subscriber_id, None)

    async def subscribe(self, max_queue: int = 256) -> AsyncIterator[dict[str, Any]]:
        """Yield events until the consuming task is cancelled or stops iterating."""

        async with self.subscriber(max_queue=max_queue) as queue:
            while True:
                yield await queue.get()

    def _offer_event(
        self,
        subscriber_id: int,
        queue: asyncio.Queue[dict[str, Any]],
        event: dict[str, Any],
    ) -> None:
        """Offer an event on the queue's owning asyncio loop."""

        with self._lock:
            if subscriber_id not in self._subscribers:
                return
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            else:
                with self._lock:
                    self._subscriber_dropped += 1
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # A defensive fallback for unusual queue implementations.
            with self._lock:
                self._subscriber_dropped += 1

    def _broadcast(
        self,
        event: dict[str, Any],
        subscribers: list[
            tuple[
                int,
                tuple[
                    asyncio.AbstractEventLoop,
                    asyncio.Queue[dict[str, Any]],
                ],
            ]
        ],
    ) -> None:
        """Schedule a JSON-safe event on subscriber loops without waiting."""

        stale_subscribers: list[int] = []
        for subscriber_id, (loop, queue) in subscribers:
            if loop.is_closed():
                stale_subscribers.append(subscriber_id)
                continue
            try:
                loop.call_soon_threadsafe(
                    self._offer_event, subscriber_id, queue, event
                )
            except RuntimeError:
                # The loop can close between is_closed() and scheduling.
                stale_subscribers.append(subscriber_id)

        if stale_subscribers:
            with self._lock:
                for subscriber_id in stale_subscribers:
                    self._subscribers.pop(subscriber_id, None)

    def _effective_metrics_locked(self) -> dict[str, Any]:
        metrics = dict(self._metrics)
        cutoff = time.monotonic() - 2.0
        while self._publish_times and self._publish_times[0] < cutoff:
            self._publish_times.popleft()
        packet_rate = 0.0
        if len(self._publish_times) >= 2:
            span = self._publish_times[-1] - self._publish_times[0]
            if span > 0:
                packet_rate = (len(self._publish_times) - 1) / span

        # Producer-supplied values win; these keys make a useful dashboard even
        # when capture code publishes records without a Metrics instance.
        metrics.setdefault("packet_rate_hz", round(packet_rate, 3))
        metrics.setdefault("packets_received", self._published)
        metrics.setdefault("invalid_records", self._invalid_records)
        metrics.setdefault("subscriber_dropped", self._subscriber_dropped)
        metrics.setdefault("sensor_state", self._status["sensor_state"])
        metrics["buffered_records"] = len(self._records)
        return _json_safe(metrics)

    @staticmethod
    def _make_raw_frame(record: dict[str, Any]) -> dict[str, Any] | None:
        raw_text = record.get("raw_text")
        raw_hex = record.get("raw_hex")
        if raw_text in (None, "") and raw_hex in (None, ""):
            return None
        return {
            "pc_time_iso": record.get("pc_time_iso"),
            "packet_index": record.get("packet_index"),
            "parser": record.get("parser"),
            "packet_ok": record.get("packet_ok"),
            "raw_text": raw_text,
            "raw_hex": raw_hex,
        }


__all__ = ["RealtimeHub", "SENSOR_STATES"]
