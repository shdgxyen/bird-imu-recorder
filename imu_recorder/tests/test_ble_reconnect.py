from __future__ import annotations

import asyncio
import csv
from pathlib import Path
from typing import Any, Callable

import bleak
import pytest

from imu_recorder.capture import CapturePipeline
from imu_recorder.cli import _build_parser
from imu_recorder.parsers import AutoParser
from imu_recorder.sources import ble as ble_source
from imu_recorder.sources.base import SourceError
from imu_recorder.sources.replay import encode_bt50_imu


FRAME = encode_bt50_imu(
    ax_g=0.1,
    ay_g=0.2,
    az_g=1.0,
    gx_dps=1.0,
    gy_dps=2.0,
    gz_dps=3.0,
    roll_deg=4.0,
    pitch_deg=5.0,
    yaw_deg=6.0,
)


class _Characteristic:
    def __init__(self, uuid: str, properties: list[str]) -> None:
        self.uuid = uuid
        self.properties = properties
        self.handle = 1


class _Service:
    uuid = ble_source.WIT_SERVICE_UUID
    description = "fake WIT service"
    characteristics = [
        _Characteristic(ble_source.WIT_NOTIFY_UUID, ["notify"]),
        _Characteristic(ble_source.WIT_WRITE_UUID, ["write-without-response"]),
    ]


class _Device:
    address = "FAKE-COREBLUETOOTH-UUID"
    name = "WT9011DCL-BT50"
    metadata: dict[str, Any] = {}


class _Advertisement:
    local_name = "WT9011DCL-BT50"
    rssi = -42
    service_uuids = [ble_source.WIT_SERVICE_UUID]
    manufacturer_data: dict[int, bytes] = {}


def _pipeline(tmp_path: Path, name: str) -> CapturePipeline:
    return CapturePipeline(
        parser=AutoParser(bt50_mode="imu"),
        csv_path=tmp_path / f"{name}.csv",
        raw_path=tmp_path / f"{name}.raw.bin",
        source_type="ble",
        source_id="fake",
    )


async def _resolve_fake_device(**_: Any) -> tuple[_Device, _Advertisement]:
    return _Device(), _Advertisement()


class _StreamingClient:
    """Small BleakClient stand-in that emits one valid frame per connection."""

    instances: list["_StreamingClient"] = []

    def __init__(self, *_: Any, **__: Any) -> None:
        self.is_connected = True
        self.services = [_Service()]
        self.started_notify: list[str] = []
        self.stopped_notify: list[str] = []
        type(self).instances.append(self)

    async def __aenter__(self) -> "_StreamingClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        self.is_connected = False

    async def start_notify(self, uuid: str, callback: Callable[[Any, bytearray], None]) -> None:
        self.started_notify.append(uuid)
        callback(_Service.characteristics[0], bytearray(FRAME))

    async def stop_notify(self, uuid: str) -> None:
        self.stopped_notify.append(uuid)

    async def write_gatt_char(self, *_: Any, **__: Any) -> None:
        return None


def _capture_options(**overrides: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "duration": 0.08,
        "name": "WT",
        "candidate_seconds": 0.02,
        "reconnect": True,
        "reconnect_initial_delay": 0.001,
        "reconnect_max_delay": 0.005,
    }
    options.update(overrides)
    return options


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def test_retries_when_initial_scan_fails_then_captures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_calls = 0

    async def flaky_resolve(**_: Any) -> tuple[_Device, _Advertisement]:
        nonlocal resolve_calls
        resolve_calls += 1
        if resolve_calls == 1:
            raise SourceError("第一次扫描未找到设备")
        return _Device(), _Advertisement()

    _StreamingClient.instances = []
    monkeypatch.setattr(bleak, "BleakClient", _StreamingClient)
    monkeypatch.setattr(ble_source, "_resolve_device", flaky_resolve)
    pipeline = _pipeline(tmp_path, "scan-retry")

    try:
        report = asyncio.run(
            ble_source.capture_ble(pipeline=pipeline, **_capture_options())
        )
    finally:
        pipeline.close()

    assert resolve_calls >= 2
    assert len(_StreamingClient.instances) == 1
    assert pipeline.metrics.packets_received == 1
    assert report["received_notifications"] == 1
    assert len(_csv_rows(tmp_path / "scan-retry.csv")) == 1


def test_retries_when_initial_connection_fails_then_captures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ConnectOnceClient(_StreamingClient):
        connection_attempts = 0

        async def __aenter__(self) -> "ConnectOnceClient":
            type(self).connection_attempts += 1
            if type(self).connection_attempts == 1:
                self.is_connected = False
                raise OSError("simulated connection failure")
            return self

    ConnectOnceClient.instances = []
    ConnectOnceClient.connection_attempts = 0
    monkeypatch.setattr(bleak, "BleakClient", ConnectOnceClient)
    monkeypatch.setattr(ble_source, "_resolve_device", _resolve_fake_device)
    pipeline = _pipeline(tmp_path, "connect-retry")

    try:
        asyncio.run(ble_source.capture_ble(pipeline=pipeline, **_capture_options()))
    finally:
        pipeline.close()

    assert ConnectOnceClient.connection_attempts == 2
    assert pipeline.metrics.packets_received == 1
    assert len(_csv_rows(tmp_path / "connect-retry.csv")) == 1


def test_disconnect_reconnects_and_appends_to_same_csv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class DisconnectOnceClient(_StreamingClient):
        connection_number = 0

        def __init__(self, *_: Any, **__: Any) -> None:
            super().__init__()
            type(self).connection_number += 1
            self.number = type(self).connection_number

        async def start_notify(
            self, uuid: str, callback: Callable[[Any, bytearray], None]
        ) -> None:
            await super().start_notify(uuid, callback)
            if self.number == 1:
                loop = asyncio.get_running_loop()

                def disconnect_and_wake_reader() -> None:
                    self.is_connected = False
                    # Wake a queue wait immediately so the test need not wait for
                    # the normal 500 ms health-check timeout.
                    callback(_Service.characteristics[0], bytearray())

                loop.call_later(0.005, disconnect_and_wake_reader)

    DisconnectOnceClient.instances = []
    DisconnectOnceClient.connection_number = 0
    monkeypatch.setattr(bleak, "BleakClient", DisconnectOnceClient)
    monkeypatch.setattr(ble_source, "_resolve_device", _resolve_fake_device)
    pipeline = _pipeline(tmp_path, "disconnect-retry")

    try:
        asyncio.run(
            ble_source.capture_ble(
                pipeline=pipeline,
                **_capture_options(duration=0.12),
            )
        )
    finally:
        pipeline.close()

    assert DisconnectOnceClient.connection_number >= 2
    assert pipeline.metrics.packets_received >= 2
    rows = _csv_rows(tmp_path / "disconnect-retry.csv")
    assert len(rows) >= 2
    assert [int(row["packet_index"]) for row in rows[:2]] == [1, 2]
    assert {row["source_id"] for row in rows} == {_Device.address}


def test_zero_duration_keeps_reconnecting_capture_alive_until_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _StreamingClient.instances = []
    monkeypatch.setattr(bleak, "BleakClient", _StreamingClient)
    monkeypatch.setattr(ble_source, "_resolve_device", _resolve_fake_device)
    pipeline = _pipeline(tmp_path, "unbounded")

    async def exercise() -> None:
        task = asyncio.create_task(
            ble_source.capture_ble(
                pipeline=pipeline,
                **_capture_options(duration=0),
            )
        )
        await asyncio.sleep(0.03)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    try:
        asyncio.run(exercise())
    finally:
        pipeline.close()

    assert pipeline.metrics.packets_received == 1
    assert len(_csv_rows(tmp_path / "unbounded.csv")) == 1


def test_no_reconnect_fails_after_one_attempt_and_cli_exposes_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_calls = 0

    async def always_missing(**_: Any) -> tuple[Any, Any]:
        nonlocal resolve_calls
        resolve_calls += 1
        raise SourceError("模拟未找到 BLE 设备")

    monkeypatch.setattr(ble_source, "_resolve_device", always_missing)
    pipeline = _pipeline(tmp_path, "no-reconnect")

    async def exercise() -> None:
        with pytest.raises(SourceError, match="未找到 BLE 设备"):
            await asyncio.wait_for(
                ble_source.capture_ble(
                    pipeline=pipeline,
                    **_capture_options(duration=0, reconnect=False),
                ),
                timeout=0.1,
            )

    try:
        asyncio.run(exercise())
    finally:
        pipeline.close()

    assert resolve_calls == 1
    args = _build_parser().parse_args(["capture-ble", "--no-reconnect"])
    assert (
        getattr(args, "reconnect", None) is False
        or getattr(args, "no_reconnect", False) is True
    )


def test_notification_timeout_reconnects_when_client_stays_logically_connected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class SilentFirstClient(_StreamingClient):
        connection_number = 0

        def __init__(self, *_: Any, **__: Any) -> None:
            super().__init__()
            type(self).connection_number += 1
            self.number = type(self).connection_number

        async def start_notify(
            self, uuid: str, callback: Callable[[Any, bytearray], None]
        ) -> None:
            self.started_notify.append(uuid)
            callback(_Service.characteristics[0], bytearray(FRAME))
            if self.number == 1:
                # Simulate a stale CoreBluetooth connection: Bleak continues to
                # report is_connected=True, but the sensor sends nothing else.
                return

            # A healthy replacement connection keeps notifications arriving
            # more frequently than the watchdog timeout.
            loop = asyncio.get_running_loop()
            for index in range(1, 50):
                loop.call_later(
                    index * 0.003,
                    callback,
                    _Service.characteristics[0],
                    bytearray(FRAME),
                )

    SilentFirstClient.instances = []
    SilentFirstClient.connection_number = 0
    monkeypatch.setattr(bleak, "BleakClient", SilentFirstClient)
    monkeypatch.setattr(ble_source, "_resolve_device", _resolve_fake_device)
    pipeline = _pipeline(tmp_path, "notification-timeout")

    try:
        asyncio.run(
            ble_source.capture_ble(
                pipeline=pipeline,
                **_capture_options(
                    duration=0.08,
                    notification_timeout=0.01,
                ),
            )
        )
    finally:
        pipeline.close()

    assert SilentFirstClient.connection_number >= 2
    assert pipeline.metrics.packets_received >= 2
    rows = _csv_rows(tmp_path / "notification-timeout.csv")
    assert len(rows) >= 2
    assert [int(row["packet_index"]) for row in rows] == list(
        range(1, len(rows) + 1)
    )
    assert {row["source_id"] for row in rows} == {_Device.address}
