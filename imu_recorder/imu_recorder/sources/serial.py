from __future__ import annotations

import time
from typing import Any, Iterable

from ..capture import CapturePipeline
from ..parsers import AutoParser
from .base import SourceError


BAUD_CANDIDATES = [
    9600,
    19200,
    38400,
    57600,
    115200,
    230400,
    460800,
    500000,
    921600,
    1000000,
]


def list_serial_ports() -> list[dict[str, Any]]:
    """Return serial ports as JSON-safe dictionaries."""

    try:
        from serial.tools import list_ports
    except ImportError as exc:  # pragma: no cover - dependency installation issue
        raise SourceError("缺少 pyserial；请先安装项目依赖。") from exc

    ports: list[dict[str, Any]] = []
    for port in sorted(list_ports.comports(), key=lambda item: item.device):
        ports.append(
            {
                "device": port.device,
                "description": port.description or "",
                "manufacturer": port.manufacturer or "",
                "product": port.product or "",
                "serial_number": port.serial_number or "",
                "vid": port.vid,
                "pid": port.pid,
                "hwid": port.hwid or "",
            }
        )
    return ports


def _open_serial(port: str, baudrate: int):
    try:
        import serial
    except ImportError as exc:  # pragma: no cover
        raise SourceError("缺少 pyserial；请先安装项目依赖。") from exc

    try:
        return serial.Serial(port=port, baudrate=baudrate, timeout=0.05)
    except (OSError, serial.SerialException) as exc:
        raise SourceError(
            f"无法打开串口 {port}（{baudrate} baud）：{exc}。"
            "请关闭厂商上位机并检查端口权限。"
        ) from exc


def probe_baudrate(
    port: str,
    *,
    candidates: Iterable[int] = BAUD_CANDIDATES,
    seconds_per_baud: float = 3.0,
    mode: str = "imu",
) -> tuple[int, bytes, dict[str, Any]]:
    """Try common rates, preferring a stream with recognized packets."""

    candidate_list = [int(value) for value in candidates]
    raw_fallback: tuple[int, bytes, dict[str, Any]] | None = None
    attempts: list[dict[str, Any]] = []
    last_open_error: SourceError | None = None

    for baud in candidate_list:
        received = bytearray()
        parser = AutoParser(bt50_mode=mode)
        parsed_ok = 0
        packets = 0
        started = time.monotonic()
        try:
            connection = _open_serial(port, baud)
        except SourceError as exc:
            last_open_error = exc
            attempts.append({"baudrate": baud, "bytes": 0, "packets": 0, "error": str(exc)})
            continue

        try:
            # Clear stale input so each candidate is assessed independently.
            try:
                connection.reset_input_buffer()
            except Exception:
                pass
            while time.monotonic() - started < max(0.1, seconds_per_baud):
                chunk = connection.read(1024)
                if not chunk:
                    continue
                received.extend(chunk)
                for packet in parser.feed(chunk):
                    packets += 1
                    if packet.packet_ok and packet.parser != "raw":
                        parsed_ok += 1
                if parsed_ok >= 2:
                    break
        finally:
            connection.close()

        detail = {
            "baudrate": baud,
            "bytes": len(received),
            "packets": packets,
            "parsed_ok": parsed_ok,
        }
        attempts.append(detail)
        if parsed_ok:
            detail["attempts"] = attempts
            return baud, bytes(received), detail
        if received and (raw_fallback is None or len(received) > len(raw_fallback[1])):
            raw_fallback = (baud, bytes(received), detail)

    if raw_fallback is not None:
        raw_fallback[2]["attempts"] = attempts
        raw_fallback[2]["raw_fallback"] = True
        return raw_fallback
    if last_open_error is not None and len(attempts) == len(candidate_list):
        raise last_open_error
    raise SourceError(f"串口 {port} 在常用波特率下未收到数据。")


def capture_serial(
    *,
    port: str,
    baud: str | int,
    duration: float,
    pipeline: CapturePipeline,
    mode: str = "imu",
    probe_seconds: float = 3.0,
) -> dict[str, Any]:
    """Capture a serial byte stream until duration expires or Ctrl+C."""

    if str(baud).lower() == "auto":
        selected_baud, prebuffer, probe = probe_baudrate(
            port, seconds_per_baud=probe_seconds, mode=mode
        )
    else:
        try:
            selected_baud = int(baud)
        except (TypeError, ValueError) as exc:
            raise SourceError(f"无效波特率：{baud}") from exc
        prebuffer = b""
        probe = {"baudrate": selected_baud, "manual": True}

    pipeline.set_source("serial", port)
    connection = _open_serial(port, selected_baud)
    started = time.monotonic()
    try:
        if prebuffer:
            pipeline.process_chunk(prebuffer)
        while duration <= 0 or time.monotonic() - started < duration:
            chunk = connection.read(1024)
            if chunk:
                pipeline.process_chunk(chunk)
    finally:
        connection.close()

    return {
        "port": port,
        "baudrate": selected_baud,
        "probe": probe,
        "bytes_received": pipeline.metrics.bytes_received,
        "packets_received": pipeline.metrics.packets_received,
    }


__all__ = [
    "BAUD_CANDIDATES",
    "capture_serial",
    "list_serial_ports",
    "probe_baudrate",
]
