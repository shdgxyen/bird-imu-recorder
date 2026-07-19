from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

from .metrics import CaptureMetrics
from .schema import PRODUCT_MODEL, PRODUCT_URL


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, target)
    return target


def build_capture_report(
    metrics: CaptureMetrics,
    *,
    source_type: str,
    source_id: str,
    baudrate: int | None = None,
    csv_path: str | Path | None = None,
    raw_path: str | Path | None = None,
    gatt: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    snap = metrics.snapshot()
    state = snap["transmission_capable"]
    live_hardware_source = source_type in {"ble", "serial", "bluetooth_spp"}
    pipeline_operational = metrics.packets_parsed_ok > 0 and metrics.records_written > 0
    hardware_data_parsed = live_hardware_source and metrics.packets_parsed_ok > 0
    hardware_stream_observed = live_hardware_source and metrics.bytes_received > 0
    if not live_hardware_source:
        # Simulation/replay validates software, never the physical sensor.
        state = "unknown"
    if error and metrics.bytes_received == 0:
        state = "false"
    hardware_verified = live_hardware_source and state == "true"
    if not live_hardware_source and pipeline_operational:
        recommendation = "采集软件链路已通过模拟/回放验证；仍需连接 BT50 实机完成传输验收。"
    elif state == "true":
        recommendation = "实时数据稳定且转动变化已检测到，可以用于鸟体姿态和运动行为记录。"
    elif metrics.bytes_received > 0 and metrics.packets_parsed_ok > 0:
        recommendation = "已收到并解析数据；请轻轻转动传感器完成动态验证，并检查实际通知帧率。"
    elif metrics.bytes_received > 0:
        recommendation = "已收到原始数据但协议未完全识别，请保留 raw.bin 和 GATT 报告用于补充解析。"
    else:
        recommendation = "未收到持续数据。确认传感器已开机，断开手机 App，并授予电脑蓝牙权限后重试。"

    report: dict[str, Any] = {
        "product_url": PRODUCT_URL,
        "product_model": PRODUCT_MODEL,
        "test_time": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "transmission_capable": state,
        "pipeline_operational": pipeline_operational,
        "hardware_verified": hardware_verified,
        "hardware_data_parsed": hardware_data_parsed,
        "hardware_stream_observed": hardware_stream_observed,
        "best_source_type": source_type if source_type else "unknown",
        "best_source_id": source_id or "unknown",
        "baudrate": baudrate,
        "parser": snap["parser"],
        "duration_s": snap["duration_s"],
        "packets_received": snap["packets_received"],
        "packets_parsed_ok": snap["packets_parsed_ok"],
        "data_packets_received": snap["data_packets_received"],
        "auxiliary_packets_received": snap["auxiliary_packets_received"],
        "bytes_received": snap["bytes_received"],
        "estimated_packet_rate_hz": snap["estimated_packet_rate_hz"],
        "estimated_data_rate_hz": snap["estimated_data_rate_hz"],
        "estimated_auxiliary_rate_hz": snap["estimated_auxiliary_rate_hz"],
        "data_span_s": snap["data_span_s"],
        "max_data_gap_s": snap["max_data_gap_s"],
        "stable_data_stream": snap["stable_data_stream"],
        "estimated_byte_rate_Bps": snap["estimated_byte_rate_Bps"],
        "fields_detected": snap["fields_detected"],
        "motion_detected": snap["motion_detected"],
        "parse_success_ratio": snap["parse_success_ratio"],
        "notifications_received": snap["notifications_received"],
        "chunks_received": snap["chunks_received"],
        "records_written": snap["records_written"],
        "raw_packets": snap["raw_packets"],
        "checksum_errors": snap["checksum_errors"],
        "dropped_notifications": snap["dropped_notifications"],
        "csv_path": str(Path(csv_path).resolve()) if csv_path else None,
        "raw_path": str(Path(raw_path).resolve()) if raw_path else None,
        "recommendation": recommendation,
    }
    if gatt is not None:
        report["ble"] = gatt
        for key in (
            "sensor_state",
            "reconnect_enabled",
            "connection_attempts",
            "successful_connections",
            "connection_failures",
            "reconnect_count",
            "active_capture_s",
        ):
            if key in gatt:
                report[key] = gatt[key]
    if error:
        report["error"] = error
    return report
