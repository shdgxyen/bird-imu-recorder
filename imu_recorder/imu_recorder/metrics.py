from __future__ import annotations

from collections import Counter
import math
import time
from typing import Any

from .schema import MEASUREMENT_FIELDS


class CaptureMetrics:
    def __init__(self) -> None:
        self.started_ns = time.monotonic_ns()
        self.finished_ns: int | None = None
        self.bytes_received = 0
        self.chunks_received = 0
        self.notifications_received = 0
        self.packets_received = 0
        self.packets_parsed_ok = 0
        self.records_written = 0
        self.checksum_errors = 0
        self.raw_packets = 0
        self.data_packets = 0
        self.auxiliary_packets = 0
        self.dropped_notifications = 0
        self.parsers: Counter[str] = Counter()
        self.fields_detected: set[str] = set()
        self._ranges: dict[str, list[float]] = {}
        self._first_packet_ns: int | None = None
        self._last_packet_ns: int | None = None
        self._first_data_packet_ns: int | None = None
        self._last_data_packet_ns: int | None = None
        self._first_aux_packet_ns: int | None = None
        self._last_aux_packet_ns: int | None = None
        self._max_data_gap_s = 0.0

    @property
    def duration_s(self) -> float:
        end = self.finished_ns if self.finished_ns is not None else time.monotonic_ns()
        return max(0.0, (end - self.started_ns) / 1_000_000_000)

    def note_chunk(self, data: bytes, *, notification: bool = False) -> None:
        self.chunks_received += 1
        self.bytes_received += len(data)
        if notification:
            self.notifications_received += 1

    def note_packet(self, record: dict[str, Any]) -> None:
        now_ns = time.monotonic_ns()
        self.packets_received += 1
        self.records_written += 1
        parser = str(record.get("parser") or "raw")
        self.parsers[parser] += 1
        if bool(record.get("packet_ok")):
            self.packets_parsed_ok += 1
        else:
            self.raw_packets += 1
        self._first_packet_ns = self._first_packet_ns or now_ns
        self._last_packet_ns = now_ns
        notes = str(record.get("notes") or "").lower()
        is_auxiliary = parser == "wit_bt50" and "frame_type=0x71" in notes
        if is_auxiliary:
            self.auxiliary_packets += 1
            self._first_aux_packet_ns = self._first_aux_packet_ns or now_ns
            self._last_aux_packet_ns = now_ns
        else:
            self.data_packets += 1
            if self._last_data_packet_ns is not None:
                self._max_data_gap_s = max(
                    self._max_data_gap_s,
                    (now_ns - self._last_data_packet_ns) / 1_000_000_000,
                )
            self._first_data_packet_ns = self._first_data_packet_ns or now_ns
            self._last_data_packet_ns = now_ns
        if "checksum mismatch" in notes:
            self.checksum_errors += 1
        for field in MEASUREMENT_FIELDS:
            value = record.get(field)
            if value in (None, ""):
                continue
            self.fields_detected.add(field)
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(number):
                continue
            if field not in self._ranges:
                self._ranges[field] = [number, number]
            else:
                self._ranges[field][0] = min(self._ranges[field][0], number)
                self._ranges[field][1] = max(self._ranges[field][1], number)

    def finish(self) -> None:
        if self.finished_ns is None:
            self.finished_ns = time.monotonic_ns()

    def motion_detected(self) -> bool:
        thresholds = {
            "ax_g": 0.05,
            "ay_g": 0.05,
            "az_g": 0.05,
            "gx_dps": 5.0,
            "gy_dps": 5.0,
            "gz_dps": 5.0,
            "roll_deg": 2.0,
            "pitch_deg": 2.0,
            "yaw_deg": 2.0,
        }
        return any(
            self._ranges.get(field, [0.0, 0.0])[1] - self._ranges.get(field, [0.0, 0.0])[0] >= limit
            for field, limit in thresholds.items()
        )

    def transmission_capable(self) -> str:
        if self.bytes_received == 0 or self.packets_received == 0:
            return "false"
        rate = self.packet_rate_hz()
        parsed_ratio = self.packets_parsed_ok / max(1, self.packets_received)
        if (
            rate >= 1.0
            and parsed_ratio >= 0.90
            and self.motion_detected()
            and self.data_span_s() >= 10.0
            and self._max_data_gap_s <= 2.0
        ):
            return "true"
        return "partial"

    def data_span_s(self) -> float:
        if self._first_data_packet_ns is None or self._last_data_packet_ns is None:
            return 0.0
        return max(
            0.0,
            (self._last_data_packet_ns - self._first_data_packet_ns) / 1_000_000_000,
        )

    def packet_rate_hz(self) -> float:
        # For BT50 this deliberately excludes 0x71 register replies, otherwise
        # polling temperature/battery would make a 10 Hz device appear faster.
        if self.data_packets:
            return self._event_rate(
                self.data_packets, self._first_data_packet_ns, self._last_data_packet_ns
            )
        return self._event_rate(
            self.packets_received, self._first_packet_ns, self._last_packet_ns
        )

    def auxiliary_rate_hz(self) -> float:
        return self._event_rate(
            self.auxiliary_packets, self._first_aux_packet_ns, self._last_aux_packet_ns
        )

    @staticmethod
    def _event_rate(count: int, first_ns: int | None, last_ns: int | None) -> float:
        if count < 2 or first_ns is None or last_ns is None or last_ns <= first_ns:
            return 0.0
        return (count - 1) / ((last_ns - first_ns) / 1_000_000_000)

    def byte_rate_bps(self) -> float:
        return self.bytes_received / self.duration_s if self.duration_s > 0 else 0.0

    def dominant_parser(self) -> str:
        if not self.parsers:
            return "unknown"
        return self.parsers.most_common(1)[0][0]

    def snapshot(self) -> dict[str, Any]:
        parsed_ratio = self.packets_parsed_ok / max(1, self.packets_received)
        return {
            "duration_s": round(self.duration_s, 3),
            "bytes_received": self.bytes_received,
            "chunks_received": self.chunks_received,
            "notifications_received": self.notifications_received,
            "packets_received": self.packets_received,
            "packets_parsed_ok": self.packets_parsed_ok,
            "records_written": self.records_written,
            "raw_packets": self.raw_packets,
            "data_packets_received": self.data_packets,
            "auxiliary_packets_received": self.auxiliary_packets,
            "checksum_errors": self.checksum_errors,
            "dropped_notifications": self.dropped_notifications,
            "estimated_packet_rate_hz": round(self.packet_rate_hz(), 3),
            "estimated_data_rate_hz": round(self.packet_rate_hz(), 3),
            "estimated_auxiliary_rate_hz": round(self.auxiliary_rate_hz(), 3),
            "packet_rate_hz": round(self.packet_rate_hz(), 3),
            "data_span_s": round(self.data_span_s(), 3),
            "max_data_gap_s": round(self._max_data_gap_s, 3),
            "stable_data_stream": self.data_span_s() >= 10.0 and self._max_data_gap_s <= 2.0,
            "estimated_byte_rate_Bps": round(self.byte_rate_bps(), 3),
            "parse_success_ratio": round(parsed_ratio, 4),
            "parser": self.dominant_parser(),
            "fields_detected": sorted(self.fields_detected),
            "motion_detected": self.motion_detected(),
            "transmission_capable": self.transmission_capable(),
        }
