import math
import struct

import pytest

from imu_recorder.parsers import WitBt50Parser


def bt61(*values: int) -> bytes:
    assert len(values) == 9
    return b"\x55\x61" + struct.pack("<9h", *values)


def bt71(start: int, *values: int, signed: bool = False) -> bytes:
    assert len(values) <= 8
    values = values + (0,) * (8 - len(values))
    fmt = "<8h" if signed else "<8H"
    return b"\x55\x71" + start.to_bytes(2, "little") + struct.pack(fmt, *values)


def test_bt50_fragmentation_multiple_frames_noise_and_signed_scaling() -> None:
    first = bt61(16384, -16384, -1, 8192, -8192, -32768, 16384, -16384, 1)
    second = bt61(0, 0, 2048, 0, 0, 0, 0, 0, 0)
    parser = WitBt50Parser()

    assert parser.feed(b"garbage\x55") == []
    result = parser.feed(first[1:] + second)

    assert len(result) == 2
    packet = result[0]
    assert packet.packet_ok
    assert packet.values["ax_g"] == 8.0
    assert packet.values["ay_g"] == -8.0
    assert math.isclose(packet.values["az_g"], -16.0 / 32768.0)
    assert packet.values["gx_dps"] == 500.0
    assert packet.values["gy_dps"] == -500.0
    assert packet.values["gz_dps"] == -2000.0
    assert packet.values["roll_deg"] == 90.0
    assert packet.values["pitch_deg"] == -90.0
    assert "resynchronized after 7 noise byte(s)" in packet.notes


def test_bt50_61_has_no_checksum_byte() -> None:
    # Byte 19 is yaw's high byte, not a checksum.  An arbitrary sum is valid.
    frame = bt61(1, 2, 3, 4, 5, 6, 7, 8, -12345)
    assert (sum(frame[:-1]) & 0xFF) != frame[-1]
    packet = WitBt50Parser().feed(frame)[0]
    assert packet.packet_ok
    assert packet.raw == frame
    assert "no integrity byte" in packet.notes


def test_bt50_displacement_mode_is_explicit() -> None:
    packet = WitBt50Parser(mode="displacement").feed(
        bt61(-100, 200, -300, -10, 20, -30, 16384, 0, -16384)
    )[0]
    assert packet.frame_type == "0x61_displacement"
    assert packet.values["x_mm"] == -100.0
    assert packet.values["vy_mm_s"] == 20.0
    assert packet.values["yaw_deg"] == -90.0
    assert "ax_g" not in packet.values


def test_bt50_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError):
        WitBt50Parser(mode="magic")


def test_bt50_71_magnetic_and_temperature_replies() -> None:
    magnetic = bt71(0x3A, -120, 240, -360, 0, 0, 0, 0, 0, signed=True)
    temperature = bt71(0x40, -1234, signed=True)
    result = WitBt50Parser().feed(magnetic + temperature)

    assert result[0].frame_type == "0x71_reg_0x003A"
    assert result[0].values["hx_raw"] == -120.0
    assert result[0].values["hy_raw"] == 240.0
    assert result[0].values["hz_raw"] == -360.0
    assert result[1].values["temp_c"] == -12.34


def test_bt50_71_quaternion_battery_and_rate_replies() -> None:
    quaternion = bt71(0x51, 16384, -16384, 8192, -8192, signed=True)
    battery = bt71(0x64, 370)
    rate = bt71(0x03, 0x0B)
    result = WitBt50Parser().feed(quaternion + battery + rate)

    assert result[0].values["qw"] == 0.5
    assert result[0].values["qx"] == -0.5
    assert result[0].values["qy"] == 0.25
    assert result[0].values["qz"] == -0.25
    assert result[1].values["battery_voltage_v"] == 3.7
    assert result[1].values["battery_percent"] == 45.0
    assert result[2].values["rate_code"] == 11.0
    assert result[2].values["return_rate_hz"] == 200.0


def test_bt50_register_window_decodes_known_address_inside_window() -> None:
    # 0x40 is the third register of this response, not necessarily its start.
    packet = WitBt50Parser().feed(bt71(0x3E, 1, 2, 2534))[0]
    assert packet.values["temp_c"] == 25.34
