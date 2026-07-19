import struct

from imu_recorder.parsers import AutoParser


def test_auto_detects_fragmented_bt50_after_noise() -> None:
    frame = b"\x55\x61" + struct.pack("<9h", *range(9))
    parser = AutoParser()
    assert parser.feed(b"noise\x55") == []
    result = parser.feed(frame[1:])
    assert parser.selected_parser == "wit_bt50"
    assert len(result) == 1
    assert result[0].packet_ok


def test_auto_detects_witmotion11() -> None:
    frame = b"\x55\x51" + struct.pack("<4h", 1, 2, 3, 4)
    frame += bytes((sum(frame) & 0xFF,))
    parser = AutoParser()
    result = parser.feed(frame)
    assert parser.selected_parser == "witmotion11"
    assert result[0].frame_type == "0x51"


def test_auto_detects_ascii_header_and_rows() -> None:
    parser = AutoParser()
    result = parser.feed(b"ax,ay,az,gx,gy,gz\n1,2,3,4,5,6\n")
    assert parser.selected_parser == "ascii"
    assert [packet.frame_type for packet in result] == ["header", "data_header"]


def test_auto_flushes_short_unknown_stream_as_raw() -> None:
    parser = AutoParser()
    assert parser.feed(b"\x01\x02\x03") == []
    result = parser.flush()
    assert parser.selected_parser == "raw"
    assert result[0].raw == b"\x01\x02\x03"
