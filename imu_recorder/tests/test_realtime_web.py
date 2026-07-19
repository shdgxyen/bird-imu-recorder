from __future__ import annotations

from fastapi.testclient import TestClient

from imu_recorder.realtime import RealtimeHub
from imu_recorder.webapp import create_app


def test_hub_ring_buffer_and_web_snapshot(tmp_path):
    hub = RealtimeHub(max_records=3, max_raw_frames=2)
    for index in range(5):
        hub.publish(
            {
                "packet_index": index,
                "packet_ok": True,
                "parser": "wit_bt50",
                "raw_hex": f"{index:02x}",
                "gx_dps": float(index),
            }
        )
    snapshot = hub.snapshot()
    assert [row["packet_index"] for row in snapshot["records"]] == [2, 3, 4]
    assert len(snapshot["raw_frames"]) == 2

    csv_path = tmp_path / "imu.csv"
    csv_path.write_text("packet_index,gx_dps\n1,2.0\n", encoding="utf-8")
    client = TestClient(create_app(hub, csv_path))
    response = client.get("/api/snapshot")
    assert response.status_code == 200
    body = response.json()
    assert body["snapshot"]["record_count"] == 3
    assert body["csv"]["available"] is True
    download = client.get("/api/csv")
    assert download.status_code == 200
    assert "1,2.0" in download.text


def test_websocket_receives_snapshot_and_record():
    hub = RealtimeHub(max_records=10)
    client = TestClient(create_app(hub))
    with client.websocket_connect("/ws") as websocket:
        first = websocket.receive_json()
        assert first["type"] == "snapshot"
        hub.publish({"packet_index": 1, "packet_ok": True, "parser": "wit_bt50"})
        event = websocket.receive_json()
        assert event["type"] == "record"
        assert event["record"]["packet_index"] == 1

