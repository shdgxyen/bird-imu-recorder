from __future__ import annotations

import math
from pathlib import Path
import struct
import time
from typing import Iterator

from ..capture import CapturePipeline


def _scaled(value: float, full_scale: float) -> int:
    return max(-32768, min(32767, round(value / full_scale * 32768)))


def encode_bt50_imu(
    *,
    ax_g: float,
    ay_g: float,
    az_g: float,
    gx_dps: float,
    gy_dps: float,
    gz_dps: float,
    roll_deg: float,
    pitch_deg: float,
    yaw_deg: float,
) -> bytes:
    """Build one documented WT9011DCL-BT50 0x55/0x61 frame."""

    values = [
        _scaled(ax_g, 16.0),
        _scaled(ay_g, 16.0),
        _scaled(az_g, 16.0),
        _scaled(gx_dps, 2000.0),
        _scaled(gy_dps, 2000.0),
        _scaled(gz_dps, 2000.0),
        _scaled(roll_deg, 180.0),
        _scaled(pitch_deg, 180.0),
        _scaled(yaw_deg, 180.0),
    ]
    return b"\x55\x61" + struct.pack("<9h", *values)


def simulated_frames(rate_hz: float, duration: float) -> Iterator[bytes]:
    count: int | None = None if duration <= 0 else max(1, round(rate_hz * duration))
    index = 0
    while count is None or index < count:
        t = index / rate_hz
        yield encode_bt50_imu(
            ax_g=0.15 * math.sin(t * 2.3),
            ay_g=0.10 * math.cos(t * 1.7),
            az_g=1.0 + 0.04 * math.sin(t * 3.1),
            gx_dps=35.0 * math.cos(t * 2.3),
            gy_dps=-24.0 * math.sin(t * 1.7),
            gz_dps=18.0 * math.cos(t * 1.1),
            roll_deg=22.0 * math.sin(t * 0.9),
            pitch_deg=14.0 * math.cos(t * 0.7),
            yaw_deg=((t * 24.0 + 180.0) % 360.0) - 180.0,
        )
        index += 1


def run_simulation(
    *, pipeline: CapturePipeline, rate_hz: float = 50.0, duration: float = 10.0, realtime: bool = True
) -> None:
    interval = 1.0 / rate_hz
    target = time.monotonic()
    for index, frame in enumerate(simulated_frames(rate_hz, duration)):
        # Deliberately fragment some frames to validate stream buffering.
        split = 7 + (index % 8)
        pipeline.process_chunk(frame[:split], notification=True)
        pipeline.process_chunk(frame[split:], notification=True)
        if realtime:
            target += interval
            delay = target - time.monotonic()
            if delay > 0:
                time.sleep(delay)


def replay_file(
    path: str | Path,
    *,
    pipeline: CapturePipeline,
    chunk_size: int = 256,
    chunk_interval_s: float = 0.0,
) -> None:
    source = Path(path)
    with source.open("rb") as stream:
        while True:
            chunk = stream.read(max(1, chunk_size))
            if not chunk:
                break
            pipeline.process_chunk(chunk)
            if chunk_interval_s > 0:
                time.sleep(chunk_interval_s)


__all__ = ["encode_bt50_imu", "replay_file", "run_simulation", "simulated_frames"]
