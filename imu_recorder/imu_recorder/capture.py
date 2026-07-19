from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from .metrics import CaptureMetrics
from .schema import make_record
from .writer import BufferedCsvWriter, RawBinaryWriter


class CapturePipeline:
    def __init__(
        self,
        *,
        parser: Any,
        csv_path: str | Path,
        source_type: str,
        source_id: str,
        raw_path: str | Path | None = None,
        hub: Any | None = None,
    ) -> None:
        self.parser = parser
        self.csv_path = Path(csv_path)
        self.raw_path = Path(raw_path) if raw_path else None
        self.source_type = source_type
        self.source_id = source_id
        self.source_detail: dict[str, Any] = {}
        self.hub = hub
        self.metrics = CaptureMetrics()
        self.start_monotonic_ns = self.metrics.started_ns
        self.csv_writer = BufferedCsvWriter(self.csv_path)
        self.raw_writer = RawBinaryWriter(self.raw_path) if self.raw_path else None
        self.packet_index = 0
        self.closed = False

    def set_source(self, source_type: str, source_id: str) -> None:
        self.source_type = source_type
        self.source_id = source_id

    def process_chunk(
        self,
        data: bytes,
        *,
        rssi: float | int | None = None,
        notification: bool = False,
        timestamp_ns: int | None = None,
        monotonic_ns: int | None = None,
    ) -> int:
        if self.closed:
            raise RuntimeError("capture pipeline is closed")
        if not data:
            return 0
        timestamp_ns = timestamp_ns if timestamp_ns is not None else time.time_ns()
        monotonic_ns = monotonic_ns if monotonic_ns is not None else time.monotonic_ns()
        self.metrics.note_chunk(data, notification=notification)
        if self.raw_writer:
            self.raw_writer.write(data)
        packets = self.parser.feed(data)
        for packet in packets:
            self._write_packet(packet, rssi, timestamp_ns, monotonic_ns)
        return len(packets)

    def _write_packet(
        self,
        packet: Any,
        rssi: float | int | None,
        timestamp_ns: int | None = None,
        monotonic_ns: int | None = None,
    ) -> None:
        self.packet_index += 1
        record = make_record(
            packet,
            source_type=self.source_type,
            source_id=self.source_id,
            packet_index=self.packet_index,
            start_monotonic_ns=self.start_monotonic_ns,
            rssi=rssi,
            timestamp_ns=timestamp_ns,
            monotonic_ns=monotonic_ns,
        )
        self.csv_writer.write(record)
        self.metrics.note_packet(record)
        if self.hub is not None:
            try:
                self.hub.publish(record, self.metrics.snapshot())
            except Exception:
                # The recorder must keep writing even if a browser disconnects.
                pass

    def close(self) -> None:
        if self.closed:
            return
        try:
            for packet in self.parser.flush():
                self._write_packet(packet, None)
        finally:
            self.metrics.finish()
            self.csv_writer.close()
            if self.raw_writer:
                self.raw_writer.close()
            self.closed = True

    def __enter__(self) -> "CapturePipeline":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
