from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
import time


STANDARD_CSV_FIELDS = [
    "pc_time_iso",
    "pc_time_ns",
    "elapsed_s",
    "source_type",
    "source_id",
    "packet_index",
    "parser",
    "packet_ok",
    "raw_hex",
    "raw_text",
    "ax_g",
    "ay_g",
    "az_g",
    "gx_dps",
    "gy_dps",
    "gz_dps",
    "roll_deg",
    "pitch_deg",
    "yaw_deg",
    "qw",
    "qx",
    "qy",
    "qz",
    "temp_c",
    "rssi",
    "notes",
]

# The project specification fixes the first 26 columns above.  BT50-specific
# fields follow them so displacement/register data is not silently discarded.
EXTENDED_CSV_FIELDS = [
    "x_mm",
    "y_mm",
    "z_mm",
    "vx_mm_s",
    "vy_mm_s",
    "vz_mm_s",
    "hx_raw",
    "hy_raw",
    "hz_raw",
    "battery_voltage_v",
    "battery_percent",
    "return_rate_hz",
    "register_start",
    "bt50_data_mode",
]

CSV_FIELDS = STANDARD_CSV_FIELDS + EXTENDED_CSV_FIELDS

MEASUREMENT_FIELDS = [
    "ax_g",
    "ay_g",
    "az_g",
    "gx_dps",
    "gy_dps",
    "gz_dps",
    "roll_deg",
    "pitch_deg",
    "yaw_deg",
    "qw",
    "qx",
    "qy",
    "qz",
    "temp_c",
    "x_mm",
    "y_mm",
    "z_mm",
    "vx_mm_s",
    "vy_mm_s",
    "vz_mm_s",
    "hx_raw",
    "hy_raw",
    "hz_raw",
    "battery_voltage_v",
    "battery_percent",
    "return_rate_hz",
    "register_start",
    "bt50_data_mode",
]

PRODUCT_URL = "https://detail.tmall.com/item.htm?id=723976837857&skuId=5200355858329"
PRODUCT_MODEL = "WT9011DCL-BT50"


def utc_iso_from_ns(timestamp_ns: int) -> str:
    value = datetime.fromtimestamp(timestamp_ns / 1_000_000_000, tz=timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_record(
    packet: Any,
    *,
    source_type: str,
    source_id: str,
    packet_index: int,
    start_monotonic_ns: int,
    rssi: float | int | None = None,
    timestamp_ns: int | None = None,
    monotonic_ns: int | None = None,
) -> dict[str, Any]:
    timestamp_ns = timestamp_ns if timestamp_ns is not None else time.time_ns()
    monotonic_ns = monotonic_ns if monotonic_ns is not None else time.monotonic_ns()
    values: Mapping[str, Any] = getattr(packet, "values", {}) or {}
    raw = bytes(getattr(packet, "raw", b"") or b"")
    frame_type = str(getattr(packet, "frame_type", "") or "")
    notes = str(getattr(packet, "notes", "") or "")
    if frame_type and frame_type not in notes:
        notes = "; ".join(part for part in (notes, f"frame_type={frame_type}") if part)

    record: dict[str, Any] = {field: "" for field in CSV_FIELDS}
    record.update(
        {
            "pc_time_iso": utc_iso_from_ns(timestamp_ns),
            "pc_time_ns": timestamp_ns,
            "elapsed_s": round((monotonic_ns - start_monotonic_ns) / 1_000_000_000, 9),
            "source_type": source_type,
            "source_id": source_id,
            "packet_index": packet_index,
            "parser": str(getattr(packet, "parser", "raw") or "raw"),
            "packet_ok": bool(getattr(packet, "packet_ok", False)),
            "raw_hex": raw.hex(" "),
            "raw_text": getattr(packet, "raw_text", None) or "",
            "rssi": "" if rssi is None else rssi,
            "notes": notes,
        }
    )
    for field in MEASUREMENT_FIELDS:
        if field in values and values[field] is not None:
            record[field] = values[field]
    return record


def default_session_paths(base_dir: str | Path = "data") -> dict[str, Path]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    session_dir = Path(base_dir) / "sessions" / stamp
    return {
        "session_dir": session_dir,
        "csv": session_dir / "imu.csv",
        "raw": session_dir / "raw.bin",
        "capture_report": session_dir / "capture_report.json",
        "gatt_report": session_dir / "gatt.json",
    }
