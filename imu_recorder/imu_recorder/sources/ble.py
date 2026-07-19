from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime
import time
from typing import Any, Callable, Iterable

from ..capture import CapturePipeline
from .base import SourceError


WIT_SERVICE_UUID = "0000ffe5-0000-1000-8000-00805f9a34fb"
WIT_NOTIFY_UUID = "0000ffe4-0000-1000-8000-00805f9a34fb"
WIT_WRITE_UUID = "0000ffe9-0000-1000-8000-00805f9a34fb"
ISSC_SERVICE_UUID = "49535343-fe7d-4ae5-8fa9-9fafd205e455"
ISSC_NOTIFY_UUID = "49535343-1e4d-4bd9-ba61-23c647249616"
ISSC_WRITE_UUID = "49535343-8841-43f4-a8d4-ecbe34729bb3"

KNOWN_NOTIFY_UUIDS = [WIT_NOTIFY_UUID, ISSC_NOTIFY_UUID]
KNOWN_WRITE_UUIDS = [WIT_WRITE_UUID, ISSC_WRITE_UUID]

RATE_CODES = {10: 0x06, 20: 0x07, 50: 0x08, 100: 0x09, 200: 0x0B}
MODE_CODES = {"imu": 0x00, "displacement": 0x01}
READ_COMMANDS = {
    "mag": bytes.fromhex("FF AA 27 3A 00"),
    "quaternion": bytes.fromhex("FF AA 27 51 00"),
    "temperature": bytes.fromhex("FF AA 27 40 00"),
    "battery": bytes.fromhex("FF AA 27 64 00"),
    "rate": bytes.fromhex("FF AA 27 03 00"),
    "version": bytes.fromhex("FF AA 27 2E 00"),
}


def _device_dict(device: Any, advertisement: Any | None = None) -> dict[str, Any]:
    name = (
        getattr(advertisement, "local_name", None)
        or getattr(device, "name", None)
        or ""
    )
    rssi = getattr(advertisement, "rssi", None)
    if rssi is None:
        rssi = getattr(device, "rssi", None)
    # CoreBluetooth occasionally reports 127 as an unavailable sentinel; it
    # must not outrank a nearby real device in the candidate list.
    if not isinstance(rssi, (int, float)) or rssi > 0 or rssi < -127:
        rssi = None
    metadata = getattr(device, "metadata", {}) or {}
    service_uuids = list(getattr(advertisement, "service_uuids", None) or metadata.get("uuids") or [])
    manufacturer_data = getattr(advertisement, "manufacturer_data", None) or {}
    return {
        "name": name,
        # On macOS this is a CoreBluetooth UUID, not the physical MAC address.
        "address": getattr(device, "address", ""),
        "rssi": rssi,
        "service_uuids": service_uuids,
        "manufacturer_data": {
            str(key): bytes(value).hex(" ") for key, value in manufacturer_data.items()
        },
    }


async def _discover(seconds: float) -> list[tuple[Any, Any | None]]:
    try:
        from bleak import BleakScanner
    except ImportError as exc:  # pragma: no cover
        raise SourceError("缺少 bleak；请先安装项目依赖。") from exc

    try:
        found = await BleakScanner.discover(timeout=max(0.1, seconds), return_adv=True)
    except TypeError:  # Bleak versions before return_adv support.
        devices = await BleakScanner.discover(timeout=max(0.1, seconds))
        return [(device, None) for device in devices]
    except Exception as exc:
        raise SourceError(
            f"BLE 扫描失败：{exc}。请打开蓝牙，并在系统设置中授权终端/Python 使用蓝牙。"
        ) from exc

    if isinstance(found, dict):
        return [(pair[0], pair[1]) for pair in found.values()]
    return [(device, None) for device in found]


async def scan_ble(seconds: float = 10.0) -> list[dict[str, Any]]:
    pairs = await _discover(seconds)
    devices = [_device_dict(device, advertisement) for device, advertisement in pairs]
    return sorted(
        devices,
        key=lambda item: (
            not any(token in str(item["name"]).upper() for token in ("WT", "BWT", "IMU", "901")),
            -(item["rssi"] if isinstance(item["rssi"], (int, float)) else -999),
        ),
    )


async def _resolve_device(
    *, address: str | None, name: str | None, scan_seconds: float, attempts: int = 3
) -> tuple[Any, Any | None]:
    attempts = max(1, int(attempts))
    wanted = address.casefold() if address else None
    token = (name or "WT").casefold()
    for _ in range(attempts):
        pairs = await _discover(scan_seconds)
        if wanted:
            for device, adv in pairs:
                if str(getattr(device, "address", "")).casefold() == wanted:
                    return device, adv
            continue
        matches = []
        for device, adv in pairs:
            label = _device_dict(device, adv)
            if token in str(label["name"]).casefold():
                matches.append((device, adv, label))
        if matches:
            matches.sort(
                key=lambda item: item[2]["rssi"] if isinstance(item[2]["rssi"], (int, float)) else -999,
                reverse=True,
            )
            return matches[0][0], matches[0][1]

    if address:
        raise SourceError(f"扫描时未找到 BLE 设备标识 {address}。")
    raise SourceError(f"扫描时未找到名称包含“{name or 'WT'}”的 BLE 设备。")


def _gatt_report(services: Iterable[Any]) -> dict[str, Any]:
    report_services = []
    notify_candidates: list[str] = []
    write_candidates: list[str] = []
    for service in services:
        characteristics = []
        for char in service.characteristics:
            props = [str(value).lower() for value in (char.properties or [])]
            uuid = str(char.uuid).lower()
            characteristics.append({"uuid": uuid, "handle": getattr(char, "handle", None), "properties": props})
            if "notify" in props or "indicate" in props:
                notify_candidates.append(uuid)
            if "write-without-response" in props or "write" in props:
                write_candidates.append(uuid)
        report_services.append(
            {"uuid": str(service.uuid).lower(), "description": getattr(service, "description", ""), "characteristics": characteristics}
        )
    return {
        "services": report_services,
        "notify_candidates": _prioritize(notify_candidates, KNOWN_NOTIFY_UUIDS),
        "write_candidates": _prioritize(write_candidates, KNOWN_WRITE_UUIDS),
    }


def _prioritize(values: Iterable[str], preferred: Iterable[str]) -> list[str]:
    unique = list(dict.fromkeys(str(value).lower() for value in values))
    rank = {value.lower(): index for index, value in enumerate(preferred)}
    return sorted(unique, key=lambda value: (rank.get(value, len(rank)), unique.index(value)))


async def _write(client: Any, characteristic: str, command: bytes) -> None:
    try:
        await client.write_gatt_char(characteristic, command, response=False)
    except Exception:
        # A few bridges expose only write-with-response despite the official
        # module using write-without-response.
        await client.write_gatt_char(characteristic, command, response=True)


async def _poll_extra_registers(
    client: Any,
    write_characteristic: str,
    names: list[str],
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        for name in names:
            command = READ_COMMANDS[name]
            await _write(client, write_characteristic, command)
            await asyncio.sleep(0.15)
        try:
            await asyncio.wait_for(stop.wait(), timeout=2.0)
        except TimeoutError:
            pass


def _finish_attempt_report(
    report: dict[str, Any],
    pipeline: CapturePipeline,
    *,
    capture_started: float | None,
    notifications_before: int,
    bytes_before: int,
) -> None:
    active_capture_s = (
        max(0.0, time.monotonic() - capture_started)
        if capture_started is not None
        else 0.0
    )
    report.update(
        {
            "active_capture_s": active_capture_s,
            "received_notifications": pipeline.metrics.notifications_received,
            "bytes_received": pipeline.metrics.bytes_received,
            "session_received_notifications": max(
                0, pipeline.metrics.notifications_received - notifications_before
            ),
            "session_bytes_received": max(0, pipeline.metrics.bytes_received - bytes_before),
        }
    )


async def _capture_ble_once(
    *,
    pipeline: CapturePipeline,
    duration: float,
    address: str | None = None,
    name: str | None = "WT",
    scan_seconds: float = 8.0,
    scan_attempts: int = 3,
    notify_characteristic: str | None = None,
    write_characteristic: str | None = None,
    candidate_seconds: float = 5.0,
    poll_extra: Iterable[str] = (),
    notification_timeout: float = 5.0,
    status_callback: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run one BLE connection until its active duration completes or it fails."""

    try:
        from bleak import BleakClient
    except ImportError as exc:  # pragma: no cover
        raise SourceError("缺少 bleak；请先安装项目依赖。") from exc

    notifications_before = pipeline.metrics.notifications_received
    bytes_before = pipeline.metrics.bytes_received
    capture_started: float | None = None
    report: dict[str, Any] = {}
    device, advertisement = await _resolve_device(
        address=address, name=name, scan_seconds=scan_seconds, attempts=scan_attempts
    )
    label = _device_dict(device, advertisement)
    pipeline.set_source("ble", str(label["address"]))
    queue: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue(maxsize=4096)
    last_notification_at: float | None = None

    def on_notification(_: Any, data: bytearray) -> None:
        nonlocal last_notification_at
        if data:
            last_notification_at = time.monotonic()
        item = (time.time_ns(), bytes(data))
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pipeline.metrics.dropped_notifications += 1

    selected: str | None = None
    poll_task: asyncio.Task[None] | None = None
    stop_poll = asyncio.Event()
    report.update(label)
    try:
        async with BleakClient(device, timeout=20.0) as client:
            if not client.is_connected:
                raise SourceError(f"未能连接 BLE 设备 {label['name'] or label['address']}。")
            gatt = _gatt_report(client.services)
            report.update(gatt)
            candidates = gatt["notify_candidates"]
            if notify_characteristic:
                candidates = _prioritize([notify_characteristic, *candidates], [notify_characteristic])
            if not candidates:
                raise SourceError("设备 GATT 中没有 notify/indicate 特征。")

            # Probe candidates. Any packets received during probing are kept.
            for candidate in candidates:
                before = pipeline.metrics.notifications_received
                try:
                    await client.start_notify(candidate, on_notification)
                except Exception as exc:
                    report.setdefault("notify_probe_errors", {})[candidate] = str(exc)
                    continue
                deadline = time.monotonic() + max(0.2, candidate_seconds)
                while time.monotonic() < deadline:
                    timeout = min(0.25, max(0.01, deadline - time.monotonic()))
                    try:
                        timestamp_ns, data = await asyncio.wait_for(queue.get(), timeout=timeout)
                    except TimeoutError:
                        continue
                    pipeline.process_chunk(data, rssi=label.get("rssi"), notification=True, timestamp_ns=timestamp_ns)
                    if pipeline.metrics.notifications_received > before:
                        selected = candidate
                        break
                if selected:
                    break
                with suppress(Exception):
                    await client.stop_notify(candidate)

            if not selected:
                raise SourceError(
                    "已连接但所有 notify 特征均未产生数据。请断开手机 App，确认传感器已开机。"
                )

            report["selected_notify_characteristic"] = selected
            write_candidates = gatt["write_candidates"]
            selected_write = write_characteristic or (write_candidates[0] if write_candidates else None)
            report["selected_write_characteristic"] = selected_write

            requested = [str(value).lower() for value in poll_extra]
            if requested:
                if not selected_write:
                    raise SourceError("请求了扩展字段，但设备没有可写 GATT 特征。")
                poll_task = asyncio.create_task(
                    _poll_extra_registers(client, selected_write, requested, stop_poll)
                )

            capture_started = time.monotonic()
            report["connection_established"] = True
            report["connected_at"] = datetime.now().astimezone().isoformat(
                timespec="seconds"
            )
            live_detail = getattr(pipeline, "source_detail", None)
            if isinstance(live_detail, dict):
                for key, value in report.items():
                    if key != "active_capture_s":
                        live_detail[key] = value
            if status_callback is not None:
                status_callback(
                    "connected",
                    {
                        "device_name": label.get("name"),
                        "device_id": label.get("address"),
                        "rssi": label.get("rssi"),
                        "notify_characteristic": selected,
                    },
                )

            while duration <= 0 or time.monotonic() - capture_started < duration:
                if not client.is_connected:
                    raise SourceError("BLE 连接已断开，准备重新连接。")
                if poll_task and poll_task.done() and not poll_task.cancelled():
                    poll_error = poll_task.exception()
                    if poll_error is not None:
                        raise SourceError(f"扩展只读寄存器轮询失败：{poll_error}")
                if (
                    notification_timeout > 0
                    and last_notification_at is not None
                    and time.monotonic() - last_notification_at > notification_timeout
                ):
                    report["notification_silence_s"] = round(
                        time.monotonic() - last_notification_at, 3
                    )
                    raise SourceError(
                        f"BLE 仍显示已连接，但连续 {notification_timeout:g} 秒未收到 Notify，"
                        "准备重新连接。"
                    )
                timeout = 0.5
                if duration > 0:
                    timeout = min(
                        timeout,
                        max(0.01, duration - (time.monotonic() - capture_started)),
                    )
                if notification_timeout > 0 and last_notification_at is not None:
                    timeout = min(
                        timeout,
                        max(
                            0.01,
                            notification_timeout
                            - (time.monotonic() - last_notification_at),
                        ),
                    )
                try:
                    timestamp_ns, data = await asyncio.wait_for(queue.get(), timeout=timeout)
                except TimeoutError:
                    continue
                pipeline.process_chunk(data, rssi=label.get("rssi"), notification=True, timestamp_ns=timestamp_ns)

            stop_poll.set()
            if poll_task:
                with suppress(asyncio.CancelledError):
                    await poll_task
            with suppress(Exception):
                await client.stop_notify(selected)
    except asyncio.CancelledError:
        raise
    except SourceError as exc:
        _finish_attempt_report(
            report,
            pipeline,
            capture_started=capture_started,
            notifications_before=notifications_before,
            bytes_before=bytes_before,
        )
        if exc.details:
            report.update(exc.details)
        exc.details = report
        raise
    except Exception as exc:
        _finish_attempt_report(
            report,
            pipeline,
            capture_started=capture_started,
            notifications_before=notifications_before,
            bytes_before=bytes_before,
        )
        raise SourceError(
            f"BLE 采集失败：{exc}。程序将重新扫描；请确认手机 App 未占用设备。",
            details=report,
        ) from exc
    finally:
        stop_poll.set()
        if poll_task and not poll_task.done():
            poll_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await poll_task

    _finish_attempt_report(
        report,
        pipeline,
        capture_started=capture_started,
        notifications_before=notifications_before,
        bytes_before=bytes_before,
    )
    return report


def _merge_attempt_report(aggregate: dict[str, Any], attempt: dict[str, Any]) -> None:
    for key, value in attempt.items():
        if key != "active_capture_s":
            aggregate[key] = value


async def capture_ble(
    *,
    pipeline: CapturePipeline,
    duration: float,
    address: str | None = None,
    name: str | None = "WT",
    scan_seconds: float = 8.0,
    scan_attempts: int = 3,
    notify_characteristic: str | None = None,
    write_characteristic: str | None = None,
    candidate_seconds: float = 5.0,
    poll_extra: Iterable[str] = (),
    reconnect: bool = True,
    reconnect_initial_delay: float = 1.0,
    reconnect_max_delay: float = 15.0,
    notification_timeout: float = 5.0,
) -> dict[str, Any]:
    """Capture BLE data and keep reconnecting without closing the pipeline.

    A finite ``duration`` counts time spent in an established Notify session;
    discovery and reconnect backoff do not consume the requested capture time.
    ``duration=0`` remains active until the caller cancels it (normally Ctrl+C).
    """

    requested = [str(value).strip().lower() for value in poll_extra if str(value).strip()]
    unknown = sorted(set(requested) - set(READ_COMMANDS))
    if unknown:
        raise SourceError(f"未知只读寄存器：{', '.join(unknown)}")
    if reconnect_initial_delay < 0:
        raise SourceError("--reconnect-initial-delay 不能小于 0。")
    if reconnect_max_delay < reconnect_initial_delay:
        raise SourceError("--reconnect-max-delay 不能小于初始重连等待时间。")
    if notification_timeout < 0:
        raise SourceError("--notification-timeout 不能小于 0。")

    aggregate: dict[str, Any] = {
        "reconnect_enabled": bool(reconnect),
        "reconnect_initial_delay_s": float(reconnect_initial_delay),
        "reconnect_max_delay_s": float(reconnect_max_delay),
        "notification_timeout_s": float(notification_timeout),
        "connection_attempts": 0,
        "successful_connections": 0,
        "connection_failures": 0,
        "reconnect_count": 0,
        "active_capture_s": 0.0,
        "sensor_state": "connecting",
        "connection_events_total": 0,
        "connection_events": [],
    }
    # Keep live diagnostics available when asyncio.run is interrupted by Ctrl+C.
    pipeline.source_detail = aggregate
    active_capture_s = 0.0
    retry_delay = float(reconnect_initial_delay)
    current_connection_started: float | None = None

    def emit_status(sensor_state: str, details: dict[str, Any]) -> None:
        nonlocal current_connection_started
        if sensor_state == "connected":
            aggregate["successful_connections"] += 1
            current_connection_started = time.monotonic()
            print(
                f"[BLE] 已连接 {details.get('device_name') or details.get('device_id') or '设备'}，"
                "正在接收 Notify。"
            )
        elif sensor_state in {"connecting", "reconnecting", "disconnected"}:
            current_connection_started = None
        aggregate["sensor_state"] = sensor_state
        aggregate["connection_events_total"] += 1
        event = {
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "state": sensor_state,
            **details,
        }
        events = aggregate["connection_events"]
        events.append(event)
        if len(events) > 100:
            del events[:-100]

        hub = getattr(pipeline, "hub", None)
        publish_status = getattr(hub, "publish_status", None)
        if callable(publish_status):
            metrics = {
                **pipeline.metrics.snapshot(),
                "source_type": pipeline.source_type,
                "source_id": pipeline.source_id,
                "connection_attempts": aggregate["connection_attempts"],
                "successful_connections": aggregate["successful_connections"],
                "reconnect_count": aggregate["reconnect_count"],
                "active_capture_s": round(active_capture_s, 3),
            }
            try:
                publish_status(sensor_state, event, metrics)
            except Exception:
                # Dashboard failures must never stop disk acquisition.
                pass

    try:
        while duration <= 0 or active_capture_s < duration:
            aggregate["connection_attempts"] += 1
            attempt_number = aggregate["connection_attempts"]
            scanning_state = "connecting" if attempt_number == 1 else "reconnecting"
            emit_status(
                scanning_state,
                {
                    "phase": "scanning",
                    "attempt": attempt_number,
                    "target": address or name or "WT",
                },
            )
            if attempt_number == 1:
                print(f"[BLE] 正在扫描并连接 {address or name or 'WT'}……")
            else:
                print(f"[BLE] 正在进行第 {attempt_number} 次连接尝试……")

            remaining = 0.0 if duration <= 0 else max(0.0, duration - active_capture_s)
            try:
                attempt_report = await _capture_ble_once(
                    pipeline=pipeline,
                    duration=remaining,
                    address=address,
                    name=name,
                    scan_seconds=scan_seconds,
                    scan_attempts=scan_attempts,
                    notify_characteristic=notify_characteristic,
                    write_characteristic=write_characteristic,
                    candidate_seconds=candidate_seconds,
                    poll_extra=requested,
                    notification_timeout=notification_timeout,
                    status_callback=emit_status,
                )
            except SourceError as exc:
                attempt_report = dict(exc.details or {})
                _merge_attempt_report(aggregate, attempt_report)
                active_capture_s += float(attempt_report.get("active_capture_s") or 0.0)
                aggregate["active_capture_s"] = round(active_capture_s, 3)
                aggregate["connection_failures"] += 1
                aggregate["last_error"] = str(exc)
                aggregate["last_error_time"] = datetime.now().astimezone().isoformat(
                    timespec="seconds"
                )

                if not reconnect:
                    emit_status(
                        "disconnected",
                        {"reason": "connection_failed", "error": str(exc)},
                    )
                    exc.details = aggregate
                    raise

                if attempt_report.get("connection_established"):
                    retry_delay = float(reconnect_initial_delay)
                aggregate["reconnect_count"] += 1
                wait_s = retry_delay
                emit_status(
                    "reconnecting",
                    {
                        "phase": "backoff",
                        "error": str(exc),
                        "retry_in_s": round(wait_s, 3),
                        "reconnect_count": aggregate["reconnect_count"],
                    },
                )
                print(
                    f"[BLE] {exc} {wait_s:g} 秒后继续重连"
                    f"（已重试 {aggregate['reconnect_count']} 次）。"
                )
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
                retry_delay = min(
                    float(reconnect_max_delay),
                    max(float(reconnect_initial_delay), retry_delay * 2),
                )
                continue

            _merge_attempt_report(aggregate, attempt_report)
            active_capture_s += float(attempt_report.get("active_capture_s") or 0.0)
            aggregate["active_capture_s"] = round(active_capture_s, 3)
            aggregate["received_notifications"] = pipeline.metrics.notifications_received
            aggregate["bytes_received"] = pipeline.metrics.bytes_received

            if duration > 0 and active_capture_s >= duration:
                break

        aggregate["completed"] = True
        emit_status(
            "disconnected",
            {"reason": "capture_completed", "active_capture_s": round(active_capture_s, 3)},
        )
        return aggregate
    except asyncio.CancelledError:
        if current_connection_started is not None:
            active_capture_s += max(0.0, time.monotonic() - current_connection_started)
        aggregate["active_capture_s"] = round(active_capture_s, 3)
        aggregate["received_notifications"] = pipeline.metrics.notifications_received
        aggregate["bytes_received"] = pipeline.metrics.bytes_received
        emit_status("disconnected", {"reason": "cancelled"})
        raise


async def configure_bt50(
    *,
    address: str | None = None,
    name: str | None = "WT",
    rate_hz: int = 200,
    mode: str = "imu",
    scan_seconds: float = 8.0,
    scan_attempts: int = 3,
    write_characteristic: str | None = None,
) -> dict[str, Any]:
    """Explicitly change BT50 mode/rate and save; never called by capture."""

    if rate_hz not in RATE_CODES:
        raise SourceError(f"本工具仅允许已核对的回传率：{', '.join(map(str, RATE_CODES))} Hz。")
    if mode not in MODE_CODES:
        raise SourceError("mode 必须是 imu 或 displacement。")
    try:
        from bleak import BleakClient
    except ImportError as exc:  # pragma: no cover
        raise SourceError("缺少 bleak；请先安装项目依赖。") from exc

    device, advertisement = await _resolve_device(
        address=address, name=name, scan_seconds=scan_seconds, attempts=scan_attempts
    )
    label = _device_dict(device, advertisement)
    async with BleakClient(device, timeout=20.0) as client:
        gatt = _gatt_report(client.services)
        writes = gatt["write_candidates"]
        selected_write = write_characteristic or (writes[0] if writes else None)
        if not selected_write:
            raise SourceError("设备 GATT 中没有可写特征，无法配置。")
        commands = [
            bytes.fromhex("FF AA 69 88 B5"),
            bytes((0xFF, 0xAA, 0x03, RATE_CODES[rate_hz], 0x00)),
            bytes((0xFF, 0xAA, 0x96, MODE_CODES[mode], 0x00)),
            bytes.fromhex("FF AA 00 00 00"),
        ]
        for command in commands:
            await _write(client, selected_write, command)
            await asyncio.sleep(0.2)
        # Read-back is asynchronous on the notify characteristic; this command
        # at least requests the configured rate for a subsequent capture.
        await _write(client, selected_write, READ_COMMANDS["rate"])
    return {
        **label,
        "write_characteristic": selected_write,
        "rate_hz_requested": rate_hz,
        "mode_requested": mode,
        "saved": True,
        "note": "设备无写入 ACK；请重新采集并按通知帧率核验。",
    }


__all__ = [
    "ISSC_NOTIFY_UUID",
    "ISSC_WRITE_UUID",
    "READ_COMMANDS",
    "WIT_NOTIFY_UUID",
    "WIT_WRITE_UUID",
    "capture_ble",
    "configure_bt50",
    "scan_ble",
]
