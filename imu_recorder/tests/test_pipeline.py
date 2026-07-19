from __future__ import annotations

import csv

from imu_recorder.capture import CapturePipeline
from imu_recorder.parsers import AutoParser
from imu_recorder.report import build_capture_report
from imu_recorder.sources.replay import encode_bt50_imu


def test_pipeline_writes_fragmented_bt50_frame_and_report(tmp_path):
    csv_path = tmp_path / "imu.csv"
    raw_path = tmp_path / "raw.bin"
    frame = encode_bt50_imu(
        ax_g=-1.25,
        ay_g=0.5,
        az_g=1.0,
        gx_dps=-100.0,
        gy_dps=25.0,
        gz_dps=0.0,
        roll_deg=-45.0,
        pitch_deg=12.0,
        yaw_deg=90.0,
    )
    pipeline = CapturePipeline(
        parser=AutoParser(bt50_mode="imu"),
        csv_path=csv_path,
        raw_path=raw_path,
        source_type="ble",
        source_id="test-device",
    )
    pipeline.process_chunk(frame[:3], notification=True)
    pipeline.process_chunk(frame[3:13], notification=True)
    pipeline.process_chunk(frame[13:], notification=True)
    pipeline.close()

    with csv_path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1
    assert rows[0]["parser"] == "wit_bt50"
    assert rows[0]["packet_ok"] == "true"
    assert float(rows[0]["ax_g"]) == -1.25
    assert float(rows[0]["roll_deg"]) == -45.0
    assert raw_path.read_bytes() == frame

    report = build_capture_report(
        pipeline.metrics,
        source_type="ble",
        source_id="test-device",
        csv_path=csv_path,
        raw_path=raw_path,
    )
    assert report["packets_received"] == 1
    assert report["packets_parsed_ok"] == 1
    assert report["checksum_errors"] == 0


def test_unknown_stream_is_preserved_as_raw(tmp_path):
    payload = bytes(range(80))
    pipeline = CapturePipeline(
        parser=AutoParser(),
        csv_path=tmp_path / "unknown.csv",
        raw_path=tmp_path / "unknown.bin",
        source_type="test",
        source_id="unknown",
    )
    pipeline.process_chunk(payload)
    pipeline.close()
    with (tmp_path / "unknown.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1
    assert rows[0]["parser"] == "raw"
    assert rows[0]["packet_ok"] == "false"
    assert bytes.fromhex(rows[0]["raw_hex"]) == payload


def test_displacement_fields_are_not_dropped(tmp_path):
    # Same 20-byte physical frame, explicitly interpreted in AGPVSEL=1 mode.
    frame = b"\x55\x61" + (
        (12).to_bytes(2, "little", signed=True)
        + (-34).to_bytes(2, "little", signed=True)
        + (56).to_bytes(2, "little", signed=True)
        + (7).to_bytes(2, "little", signed=True)
        + (-8).to_bytes(2, "little", signed=True)
        + (9).to_bytes(2, "little", signed=True)
        + (0).to_bytes(2, "little", signed=True) * 3
    )
    csv_path = tmp_path / "displacement.csv"
    pipeline = CapturePipeline(
        parser=AutoParser(bt50_mode="displacement"),
        csv_path=csv_path,
        source_type="ble",
        source_id="test-device",
    )
    pipeline.process_chunk(frame)
    pipeline.close()
    with csv_path.open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert row["x_mm"] == "12.0"
    assert row["y_mm"] == "-34.0"
    assert row["vz_mm_s"] == "9.0"
    assert row["bt50_data_mode"] == "displacement"


def test_bt50_register_replies_do_not_inflate_data_packet_count(tmp_path):
    data = encode_bt50_imu(
        ax_g=0,
        ay_g=0,
        az_g=1,
        gx_dps=0,
        gy_dps=0,
        gz_dps=0,
        roll_deg=0,
        pitch_deg=0,
        yaw_deg=0,
    )
    register_reply = b"\x55\x71\x40\x00" + b"\x00" * 16
    pipeline = CapturePipeline(
        parser=AutoParser(bt50_mode="imu"),
        csv_path=tmp_path / "rates.csv",
        source_type="ble",
        source_id="test-device",
    )
    pipeline.process_chunk(data)
    pipeline.process_chunk(register_reply)
    pipeline.close()
    snapshot = pipeline.metrics.snapshot()
    assert snapshot["data_packets_received"] == 1
    assert snapshot["auxiliary_packets_received"] == 1


def test_short_burst_cannot_claim_stable_realtime_transmission(tmp_path):
    pipeline = CapturePipeline(
        parser=AutoParser(bt50_mode="imu"),
        csv_path=tmp_path / "burst.csv",
        source_type="ble",
        source_id="test-device",
    )
    for yaw in range(12):
        pipeline.process_chunk(
            encode_bt50_imu(
                ax_g=yaw / 20,
                ay_g=0,
                az_g=1,
                gx_dps=yaw * 10,
                gy_dps=0,
                gz_dps=0,
                roll_deg=yaw,
                pitch_deg=0,
                yaw_deg=yaw,
            )
        )
    pipeline.close()
    assert pipeline.metrics.motion_detected() is True
    assert pipeline.metrics.transmission_capable() == "partial"
    assert pipeline.metrics.snapshot()["stable_data_stream"] is False
