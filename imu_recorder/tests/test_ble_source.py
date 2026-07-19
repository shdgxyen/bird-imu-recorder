from __future__ import annotations

import asyncio
import csv
from pathlib import Path
from typing import Any

import bleak
import pytest

from imu_recorder.capture import CapturePipeline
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


def test_selects_ffe4_and_handles_400_notification_burst_without_drops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BurstClient:
        last_instance: "BurstClient | None" = None

        def __init__(self, *_: Any, **__: Any) -> None:
            self.is_connected = True
            self.services = [_Service()]
            self.started_notify: list[str] = []
            self.stopped_notify: list[str] = []
            type(self).last_instance = self

        async def __aenter__(self) -> "BurstClient":
            return self

        async def __aexit__(self, *_: Any) -> None:
            self.is_connected = False

        async def start_notify(self, uuid: str, callback: Any) -> None:
            self.started_notify.append(uuid)
            for _ in range(400):
                callback(_Service.characteristics[0], bytearray(FRAME))

        async def stop_notify(self, uuid: str) -> None:
            self.stopped_notify.append(uuid)

        async def write_gatt_char(self, *_: Any, **__: Any) -> None:
            return None

    monkeypatch.setattr(bleak, "BleakClient", BurstClient)
    monkeypatch.setattr(ble_source, "_resolve_device", _resolve_fake_device)
    pipeline = _pipeline(tmp_path, "burst")

    try:
        report = asyncio.run(
            ble_source.capture_ble(
                pipeline=pipeline,
                duration=0.2,
                name="WT",
                candidate_seconds=0.2,
            )
        )
    finally:
        pipeline.close()

    assert report["selected_notify_characteristic"] == ble_source.WIT_NOTIFY_UUID
    assert report["received_notifications"] == 400
    assert pipeline.metrics.notifications_received == 400
    assert pipeline.metrics.packets_received == 400
    assert pipeline.metrics.dropped_notifications == 0
    assert (tmp_path / "burst.raw.bin").stat().st_size == 400 * len(FRAME)
    with (tmp_path / "burst.csv").open(newline="", encoding="utf-8") as stream:
        assert len(list(csv.DictReader(stream))) == 400

    client = BurstClient.last_instance
    assert client is not None
    assert client.started_notify == [ble_source.WIT_NOTIFY_UUID]
    assert client.stopped_notify == [ble_source.WIT_NOTIFY_UUID]


def test_unbounded_capture_exits_when_ble_disconnects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class DisconnectingClient:
        def __init__(self, *_: Any, **__: Any) -> None:
            self.is_connected = True
            self.services = [_Service()]

        async def __aenter__(self) -> "DisconnectingClient":
            return self

        async def __aexit__(self, *_: Any) -> None:
            self.is_connected = False

        async def start_notify(self, _: str, callback: Any) -> None:
            callback(_Service.characteristics[0], bytearray(FRAME))
            asyncio.get_running_loop().call_later(0.01, self._disconnect)

        def _disconnect(self) -> None:
            self.is_connected = False

        async def stop_notify(self, _: str) -> None:
            return None

        async def write_gatt_char(self, *_: Any, **__: Any) -> None:
            return None

    monkeypatch.setattr(bleak, "BleakClient", DisconnectingClient)
    monkeypatch.setattr(ble_source, "_resolve_device", _resolve_fake_device)
    pipeline = _pipeline(tmp_path, "disconnect")

    async def capture_until_disconnect() -> None:
        await asyncio.wait_for(
            ble_source.capture_ble(
                pipeline=pipeline,
                duration=0,
                name="WT",
                reconnect=False,
            ),
            timeout=1.2,
        )

    try:
        with pytest.raises(SourceError, match="BLE 连接已断开") as caught:
            asyncio.run(capture_until_disconnect())
    finally:
        pipeline.close()

    assert pipeline.metrics.notifications_received == 1
    assert pipeline.metrics.packets_received == 1
    assert caught.value.details is not None
    assert caught.value.details["services"][0]["uuid"] == ble_source.WIT_SERVICE_UUID


def test_missing_device_is_reported_as_source_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def missing_device(**_: Any) -> tuple[Any, Any]:
        raise SourceError("扫描时未找到 BLE 设备标识 MISSING")

    monkeypatch.setattr(ble_source, "_resolve_device", missing_device)
    pipeline = _pipeline(tmp_path, "missing")

    try:
        with pytest.raises(SourceError, match="未找到 BLE 设备"):
            asyncio.run(
                ble_source.capture_ble(
                    pipeline=pipeline,
                    duration=0.1,
                    address="MISSING",
                    name=None,
                    reconnect=False,
                )
            )
    finally:
        pipeline.close()

    assert pipeline.metrics.bytes_received == 0
    assert pipeline.metrics.packets_received == 0
