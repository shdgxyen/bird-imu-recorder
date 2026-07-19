import math
import struct

from imu_recorder.parsers import WitMotion11Parser


def wit11(kind: int, *values: int) -> bytes:
    frame = b"\x55" + bytes((kind,)) + struct.pack("<4h", *values)
    return frame + bytes((sum(frame) & 0xFF,))


def test_witmotion_fragmented_acceleration_and_negative_values() -> None:
    frame = wit11(0x51, 16384, -16384, -1, 2534)
    parser = WitMotion11Parser()
    assert parser.feed(frame[:4]) == []
    result = parser.feed(frame[4:])[0]

    assert result.packet_ok
    assert result.frame_type == "0x51"
    assert result.raw == frame
    assert result.values["ax_g"] == 8.0
    assert result.values["ay_g"] == -8.0
    assert math.isclose(result.values["az_g"], -16.0 / 32768.0)
    assert result.values["temp_c"] == 25.34


def test_witmotion_multiple_frames_and_noise_resync() -> None:
    gyro = wit11(0x52, -32768, 16384, -1, 370)
    angle = wit11(0x53, 16384, -8192, 0, 123)
    parser = WitMotion11Parser()
    result = parser.feed(b"noise\x55\x20junk" + gyro + angle)

    assert len(result) == 2
    assert result[0].values["gx_dps"] == -2000.0
    assert result[0].values["gy_dps"] == 1000.0
    assert "resynchronized" in result[0].notes
    assert result[1].values["roll_deg"] == 90.0
    assert result[1].values["pitch_deg"] == -45.0


def test_witmotion_checksum_failure_is_reported_then_recovers() -> None:
    damaged = bytearray(wit11(0x51, 1, 2, 3, 4))
    damaged[-1] ^= 0x80
    good = wit11(0x59, 16384, -16384, 8192, -8192)
    result = WitMotion11Parser().feed(bytes(damaged) + good)

    assert len(result) == 2
    assert not result[0].packet_ok
    assert "checksum mismatch" in result[0].notes
    assert result[1].packet_ok
    assert result[1].values == {"qw": 0.5, "qx": -0.5, "qy": 0.25, "qz": -0.25}


def test_witmotion_54_magnetic_frame() -> None:
    result = WitMotion11Parser().feed(wit11(0x54, -10, 20, -30, 2210))[0]
    assert result.values["hx_raw"] == -10.0
    assert result.values["hy_raw"] == 20.0
    assert result.values["hz_raw"] == -30.0
    assert result.values["temp_c"] == 22.1
