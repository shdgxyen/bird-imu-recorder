from __future__ import annotations

import csv
import json
from itertools import islice

from imu_recorder.cli import _write_capture_reports, main
from imu_recorder.sources.replay import simulated_frames


def test_simulate_cli_creates_standard_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = main(
        [
            "simulate",
            "--duration",
            "0.2",
            "--rate",
            "50",
            "--fast",
            "--out",
            "session/imu.csv",
            "--raw-out",
            "session/raw.bin",
            "--report-out",
            "session/report.json",
        ]
    )
    assert result == 0
    with (tmp_path / "session/imu.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
        assert stream.closed is False
    assert len(rows) == 10
    assert all(row["parser"] == "wit_bt50" for row in rows)
    assert (tmp_path / "session/raw.bin").stat().st_size == 200
    report = json.loads((tmp_path / "session/report.json").read_text(encoding="utf-8"))
    assert report["packets_received"] == 10
    assert report["packets_parsed_ok"] == 10
    assert report["data_mode"] == "imu"
    assert report["transmission_capable"] == "unknown"
    assert report["pipeline_operational"] is True
    assert report["hardware_verified"] is False
    assert not (tmp_path / "data/capture_report.json").exists()
    assert not (tmp_path / "data/last_capture_attempt.json").exists()


def test_configure_requires_explicit_confirmation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["configure-bt50", "--name", "WT"]) == 2


def test_zero_duration_simulation_is_unbounded():
    frames = list(islice(simulated_frames(rate_hz=50.0, duration=0), 5))
    assert len(frames) == 5
    assert all(len(frame) == 20 and frame[:2] == b"\x55\x61" for frame in frames)


def test_failed_retry_does_not_overwrite_verified_hardware_report(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    verified = {"hardware_verified": True, "transmission_capable": "true", "run": "good"}
    failed = {"hardware_verified": False, "transmission_capable": "false", "run": "retry"}
    _write_capture_reports(tmp_path / "good.json", verified, update_hardware_latest=True)
    _write_capture_reports(tmp_path / "failed.json", failed, update_hardware_latest=True)
    latest = json.loads((tmp_path / "data/capture_report.json").read_text(encoding="utf-8"))
    attempt = json.loads((tmp_path / "data/last_capture_attempt.json").read_text(encoding="utf-8"))
    assert latest["run"] == "good"
    assert attempt["run"] == "retry"
