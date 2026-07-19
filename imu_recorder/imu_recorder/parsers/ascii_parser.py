"""Streaming parser for common line-oriented IMU output."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .base import BaseParser, ParsedPacket


_SPLIT_RE = re.compile(r"[,;\t ]+")
_NON_NAME_RE = re.compile(r"[^a-z0-9_\u4e00-\u9fff]+")

_SIX_FIELDS = ("ax_g", "ay_g", "az_g", "gx_dps", "gy_dps", "gz_dps")
_NINE_FIELDS = _SIX_FIELDS + ("roll_deg", "pitch_deg", "yaw_deg")


def _clean_name(value: str) -> str:
    value = value.strip().lower()
    value = value.replace("°", "deg").replace("℃", "c")
    return _NON_NAME_RE.sub("", value)


_ALIASES: dict[str, str] = {
    # acceleration
    "ax": "ax_g",
    "accx": "ax_g",
    "acc_x": "ax_g",
    "accelerationx": "ax_g",
    "xacc": "ax_g",
    "axg": "ax_g",
    "加速度x": "ax_g",
    "ay": "ay_g",
    "accy": "ay_g",
    "acc_y": "ay_g",
    "accelerationy": "ay_g",
    "yacc": "ay_g",
    "ayg": "ay_g",
    "加速度y": "ay_g",
    "az": "az_g",
    "accz": "az_g",
    "acc_z": "az_g",
    "accelerationz": "az_g",
    "zacc": "az_g",
    "azg": "az_g",
    "加速度z": "az_g",
    # angular velocity (Wit software frequently labels these WX/WY/WZ)
    "gx": "gx_dps",
    "gyrox": "gx_dps",
    "gyro_x": "gx_dps",
    "wx": "gx_dps",
    "gxdps": "gx_dps",
    "角速度x": "gx_dps",
    "gy": "gy_dps",
    "gyroy": "gy_dps",
    "gyro_y": "gy_dps",
    "wy": "gy_dps",
    "gydps": "gy_dps",
    "角速度y": "gy_dps",
    "gz": "gz_dps",
    "gyroz": "gz_dps",
    "gyro_z": "gz_dps",
    "wz": "gz_dps",
    "gzdps": "gz_dps",
    "角速度z": "gz_dps",
    # Euler angles
    "roll": "roll_deg",
    "rolldeg": "roll_deg",
    "angle_x": "roll_deg",
    "anglex": "roll_deg",
    "横滚角": "roll_deg",
    "pitch": "pitch_deg",
    "pitchdeg": "pitch_deg",
    "angle_y": "pitch_deg",
    "angley": "pitch_deg",
    "俯仰角": "pitch_deg",
    "yaw": "yaw_deg",
    "yawdeg": "yaw_deg",
    "angle_z": "yaw_deg",
    "anglez": "yaw_deg",
    "航向角": "yaw_deg",
    # quaternion / temperature / time
    "q0": "qw",
    "qw": "qw",
    "q1": "qx",
    "qx": "qx",
    "q2": "qy",
    "qy": "qy",
    "q3": "qz",
    "qz": "qz",
    "temp": "temp_c",
    "temperature": "temp_c",
    "tempc": "temp_c",
    "温度": "temp_c",
    "time": "sensor_time",
    "timestamp": "sensor_time",
}


def _tokens(text: str) -> list[str]:
    return [token for token in _SPLIT_RE.split(text.strip()) if token]


def _float_tokens(tokens: Sequence[str]) -> list[float] | None:
    try:
        return [float(token) for token in tokens]
    except ValueError:
        return None


def looks_like_ascii_packet(data: bytes) -> bool:
    """A conservative probe used by :class:`AutoParser`."""

    try:
        text = data.decode("utf-8").strip("\r\n \t")
    except UnicodeDecodeError:
        return False
    if not text:
        return False
    tokens = _tokens(text)
    numbers = _float_tokens(tokens)
    if numbers is not None and len(numbers) in (6, 9):
        return True
    mapped = [_ALIASES.get(_clean_name(token)) for token in tokens]
    return len(tokens) >= 2 and sum(name is not None for name in mapped) >= 2


class AsciiParser(BaseParser):
    """Parse newline-delimited tables or positional six/nine-number rows."""

    name = "ascii"

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._columns: list[str | None] | None = None
        self._header_tokens: list[str] | None = None

    @property
    def columns(self) -> tuple[str | None, ...] | None:
        return tuple(self._columns) if self._columns is not None else None

    def feed(self, data: bytes) -> list[ParsedPacket]:
        if data:
            self._buffer.extend(data)
        packets: list[ParsedPacket] = []
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break
            raw = bytes(self._buffer[:newline])
            del self._buffer[: newline + 1]
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            if raw.strip():
                packets.append(self._parse_line(raw))
        return packets

    def flush(self) -> list[ParsedPacket]:
        if not self._buffer:
            return []
        raw = bytes(self._buffer)
        self._buffer.clear()
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        if not raw.strip():
            return []
        return [self._parse_line(raw)]

    def _parse_line(self, raw: bytes) -> ParsedPacket:
        try:
            text = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return ParsedPacket(
                parser=self.name,
                packet_ok=False,
                raw=raw,
                raw_text=raw.decode("utf-8", errors="replace"),
                values={},
                notes="line is not valid UTF-8",
                frame_type="invalid_text",
            )

        tokens = _tokens(text)
        numbers = _float_tokens(tokens)
        if numbers is None:
            mapped = [_ALIASES.get(_clean_name(token)) for token in tokens]
            recognized = sum(name is not None for name in mapped)
            if len(tokens) >= 2 and recognized >= 2:
                self._columns = mapped
                self._header_tokens = tokens
                return ParsedPacket(
                    parser=self.name,
                    packet_ok=True,
                    raw=raw,
                    raw_text=text,
                    values={"columns": ",".join(tokens)},
                    notes=f"ASCII header detected ({recognized}/{len(tokens)} known columns)",
                    frame_type="header",
                )
            return ParsedPacket(
                parser=self.name,
                packet_ok=False,
                raw=raw,
                raw_text=text,
                values={},
                notes="text line is neither a recognized header nor numeric data",
                frame_type="invalid_text",
            )

        if self._columns is not None and len(numbers) == len(self._columns):
            values = {
                name: number
                for name, number in zip(self._columns, numbers, strict=True)
                if name is not None
            }
            if values:
                return ParsedPacket(
                    parser=self.name,
                    packet_ok=True,
                    raw=raw,
                    raw_text=text,
                    values=values,
                    notes="mapped using ASCII header",
                    frame_type="data_header",
                )

        positional: tuple[str, ...] | None = None
        if len(numbers) == 6:
            positional = _SIX_FIELDS
        elif len(numbers) == 9:
            positional = _NINE_FIELDS
        if positional is not None:
            return ParsedPacket(
                parser=self.name,
                packet_ok=True,
                raw=raw,
                raw_text=text,
                values=dict(zip(positional, numbers, strict=True)),
                frame_type=f"data_{len(numbers)}",
            )

        mismatch_note = "expected 6 or 9 numeric fields"
        if self._columns is not None:
            mismatch_note += f" (active header has {len(self._columns)} columns)"
        return ParsedPacket(
            parser=self.name,
            packet_ok=False,
            raw=raw,
            raw_text=text,
            values={f"value_{index}": value for index, value in enumerate(numbers)},
            notes=mismatch_note,
            frame_type="numeric_unknown",
        )
