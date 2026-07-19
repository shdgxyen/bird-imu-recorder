from imu_recorder.parsers import AsciiParser, RawParser


def test_ascii_six_and_nine_number_rows_with_fragmentation() -> None:
    parser = AsciiParser()
    assert parser.feed(b"1,-2,3,4,-5") == []
    first = parser.feed(b",6\n")
    second = parser.feed(b"1 2 3 4 5 6 -7 -8 9\r\n")

    assert first[0].packet_ok
    assert first[0].values == {
        "ax_g": 1.0,
        "ay_g": -2.0,
        "az_g": 3.0,
        "gx_dps": 4.0,
        "gy_dps": -5.0,
        "gz_dps": 6.0,
    }
    assert second[0].values["roll_deg"] == -7.0
    assert second[0].values["pitch_deg"] == -8.0
    assert second[0].values["yaw_deg"] == 9.0


def test_ascii_header_maps_reordered_and_extra_columns() -> None:
    parser = AsciiParser()
    packets = parser.feed(b"time,gz,ax,temp\n12.5,-3,0.25,24.75\n")

    assert packets[0].frame_type == "header"
    assert packets[1].frame_type == "data_header"
    assert packets[1].values == {
        "sensor_time": 12.5,
        "gz_dps": -3.0,
        "ax_g": 0.25,
        "temp_c": 24.75,
    }


def test_ascii_flushes_final_unterminated_line() -> None:
    parser = AsciiParser()
    parser.feed(b"1,2,3,4,5,6")
    result = parser.flush()
    assert len(result) == 1
    assert result[0].packet_ok


def test_raw_parser_preserves_unknown_binary() -> None:
    raw = b"\x00\xff\x10\x99"
    packet = RawParser().feed(raw)[0]
    assert packet.raw == raw
    assert packet.raw_text is None
    assert not packet.packet_ok
