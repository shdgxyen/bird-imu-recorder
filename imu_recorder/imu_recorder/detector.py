from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .schema import PRODUCT_MODEL, PRODUCT_URL
from .sources.ble import scan_ble
from .sources.serial import list_serial_ports


async def detect_devices(*, ble_seconds: float = 8.0) -> dict[str, Any]:
    errors: list[str] = []
    try:
        serial_ports = list_serial_ports()
    except Exception as exc:
        serial_ports = []
        errors.append(f"serial: {exc}")
    try:
        ble_devices = await scan_ble(ble_seconds)
    except Exception as exc:
        ble_devices = []
        errors.append(f"ble: {exc}")

    likely_ble = [
        item
        for item in ble_devices
        if any(token in str(item.get("name", "")).upper() for token in ("WT", "BWT", "IMU", "901"))
    ]
    if likely_ble:
        recommendation = (
            f"优先尝试 BLE 设备 {likely_ble[0].get('name') or likely_ble[0].get('address')}；"
            "BT50 的 USB-C 口用于充电，不应期待它产生串口数据。"
        )
        best_source_type = "ble"
        best_source_id = likely_ble[0].get("address") or "unknown"
    elif serial_ports:
        recommendation = "发现串口，但本型号以 BLE 为主；请先核对端口是否确属传感器。"
        best_source_type = "serial"
        best_source_id = serial_ports[0]["device"]
    else:
        recommendation = "未发现候选设备。请打开传感器，断开手机 App，并授予电脑蓝牙权限后重试。"
        best_source_type = "unknown"
        best_source_id = "unknown"

    return {
        "product_url": PRODUCT_URL,
        "product_model": PRODUCT_MODEL,
        "protocol_url": "https://wit-motion.yuque.com/wumwnr/docs/ycui87fgg1mepk1u",
        "test_time": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "transmission_capable": "unknown",
        "best_source_type": best_source_type,
        "best_source_id": best_source_id,
        "serial_ports": serial_ports,
        "ble_devices": ble_devices,
        "errors": errors,
        "recommendation": recommendation,
    }


__all__ = ["detect_devices"]
