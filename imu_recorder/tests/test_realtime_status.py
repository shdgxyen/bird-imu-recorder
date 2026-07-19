from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from imu_recorder.realtime import RealtimeHub
from imu_recorder.webapp import create_app


def test_status_is_kept_in_snapshot_and_broadcast_over_websocket():
    hub = RealtimeHub(max_records=4)
    client = TestClient(create_app(hub))

    with client.websocket_connect("/ws") as websocket:
        initial = websocket.receive_json()
        assert initial["snapshot"]["sensor_state"] == "disconnected"
        assert initial["snapshot"]["status"]["sensor_state"] == "disconnected"

        event = hub.publish_status(
            "connecting",
            {"attempt": 2, "message": "scanning"},
            {"reconnect_count": 1},
        )
        received = websocket.receive_json()

    assert event["type"] == "status"
    assert received["type"] == "status"
    assert received["sensor_state"] == "connecting"
    assert received["status"]["attempt"] == 2
    assert received["metrics"]["reconnect_count"] == 1
    snapshot = hub.snapshot()
    assert snapshot["sensor_state"] == "connecting"
    assert snapshot["metrics"]["sensor_state"] == "connecting"


def test_publish_metrics_does_not_create_a_record_and_can_update_state():
    hub = RealtimeHub()

    event = hub.publish_metrics(
        {"sensor_state": "connected", "notifications_received": 17}
    )

    assert event["type"] == "metrics"
    assert event["metrics"]["notifications_received"] == 17
    assert event["status"]["sensor_state"] == "connected"
    snapshot = hub.snapshot()
    assert snapshot["record_count"] == 0
    assert snapshot["sensor_state"] == "connected"


def test_status_delivery_stays_bounded_and_non_blocking():
    async def exercise() -> None:
        hub = RealtimeHub()
        async with hub.subscriber(max_queue=1) as queue:
            hub.publish({"packet_index": 1, "packet_ok": True})
            hub.publish_status("reconnecting", {"next_retry_s": 1.0})
            # call_soon_threadsafe schedules delivery even on the current loop.
            await asyncio.sleep(0)
            event = queue.get_nowait()

        assert event["type"] == "status"
        assert event["status"]["sensor_state"] == "reconnecting"
        assert hub.snapshot()["metrics"]["subscriber_dropped"] >= 1

    asyncio.run(exercise())


def test_invalid_sensor_state_is_rejected_without_mutating_snapshot():
    hub = RealtimeHub()

    with pytest.raises(ValueError):
        hub.publish_status("pairing")
    with pytest.raises(ValueError):
        hub.publish_metrics({"sensor_state": "pairing", "attempt": 9})

    snapshot = hub.snapshot()
    assert snapshot["sensor_state"] == "disconnected"
    assert "attempt" not in snapshot["metrics"]
