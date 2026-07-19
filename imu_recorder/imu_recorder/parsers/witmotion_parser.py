"""Streaming parser for the classic WitMotion 11-byte protocol."""

from __future__ import annotations

import struct

from .base import BaseParser, ParsedPacket


_FRAME_SIZE = 11
_SUPPORTED_TYPES = frozenset((0x51, 0x52, 0x53, 0x54, 0x59))


class WitMotion11Parser(BaseParser):
    """Parse ``55 51/52/53/54/59 ... checksum`` frames.

    A bad checksum is emitted once with ``packet_ok=False``.  Resynchronization
    then searches for the next plausible 0x55 header instead of assuming that
    the damaged candidate was correctly aligned.
    """

    name = "witmotion11"

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._skipped_noise = 0

    def feed(self, data: bytes) -> list[ParsedPacket]:
        if data:
            self._buffer.extend(data)
        packets: list[ParsedPacket] = []

        while True:
            header = self._buffer.find(0x55)
            if header < 0:
                self._skipped_noise += len(self._buffer)
                self._buffer.clear()
                break
            if header:
                self._skipped_noise += header
                del self._buffer[:header]
            if len(self._buffer) < 2:
                break
            if self._buffer[1] not in _SUPPORTED_TYPES:
                self._skipped_noise += 1
                del self._buffer[0]
                continue
            if len(self._buffer) < _FRAME_SIZE:
                break

            raw = bytes(self._buffer[:_FRAME_SIZE])
            checksum_ok = (sum(raw[:10]) & 0xFF) == raw[10]
            notes = self._take_noise_note()
            if checksum_ok:
                del self._buffer[:_FRAME_SIZE]
                packets.append(self._decode(raw, notes))
                continue

            if notes:
                notes += "; "
            notes += f"checksum mismatch: expected 0x{sum(raw[:10]) & 0xFF:02X}, got 0x{raw[10]:02X}"
            packets.append(
                ParsedPacket(
                    parser=self.name,
                    packet_ok=False,
                    raw=raw,
                    raw_text=None,
                    values={},
                    notes=notes,
                    frame_type=f"0x{raw[1]:02X}",
                )
            )

            nested_header = self._next_plausible_header(limit=_FRAME_SIZE)
            if nested_header is None:
                del self._buffer[:_FRAME_SIZE]
            else:
                self._skipped_noise += nested_header
                del self._buffer[:nested_header]

        return packets

    def flush(self) -> list[ParsedPacket]:
        if not self._buffer:
            self._skipped_noise = 0
            return []
        raw = bytes(self._buffer)
        self._buffer.clear()
        notes = self._take_noise_note()
        if notes:
            notes += "; "
        notes += f"incomplete WitMotion frame ({len(raw)}/{_FRAME_SIZE} bytes)"
        return [
            ParsedPacket(
                parser=self.name,
                packet_ok=False,
                raw=raw,
                raw_text=None,
                values={},
                notes=notes,
                frame_type="incomplete",
            )
        ]

    def _take_noise_note(self) -> str:
        if not self._skipped_noise:
            return ""
        count = self._skipped_noise
        self._skipped_noise = 0
        return f"resynchronized after {count} noise byte(s)"

    def _next_plausible_header(self, *, limit: int) -> int | None:
        last = min(len(self._buffer) - 2, limit - 1)
        for index in range(1, last + 1):
            if self._buffer[index] == 0x55 and self._buffer[index + 1] in _SUPPORTED_TYPES:
                return index
        return None

    def _decode(self, raw: bytes, notes: str) -> ParsedPacket:
        frame_type = raw[1]
        values: dict[str, float | str | None]
        if frame_type == 0x51:
            ax, ay, az, temp = struct.unpack_from("<hhhh", raw, 2)
            values = {
                "ax_g": ax / 32768.0 * 16.0,
                "ay_g": ay / 32768.0 * 16.0,
                "az_g": az / 32768.0 * 16.0,
                "temp_c": temp / 100.0,
            }
        elif frame_type == 0x52:
            gx, gy, gz, voltage = struct.unpack_from("<hhhh", raw, 2)
            values = {
                "gx_dps": gx / 32768.0 * 2000.0,
                "gy_dps": gy / 32768.0 * 2000.0,
                "gz_dps": gz / 32768.0 * 2000.0,
                "voltage_v": voltage / 100.0,
            }
        elif frame_type == 0x53:
            roll, pitch, yaw = struct.unpack_from("<hhh", raw, 2)
            version = int.from_bytes(raw[8:10], "little", signed=False)
            values = {
                "roll_deg": roll / 32768.0 * 180.0,
                "pitch_deg": pitch / 32768.0 * 180.0,
                "yaw_deg": yaw / 32768.0 * 180.0,
                "version_raw": float(version),
            }
        elif frame_type == 0x54:
            hx, hy, hz, temp = struct.unpack_from("<hhhh", raw, 2)
            values = {
                "hx_raw": float(hx),
                "hy_raw": float(hy),
                "hz_raw": float(hz),
                "temp_c": temp / 100.0,
            }
        else:  # 0x59 quaternion
            qw, qx, qy, qz = struct.unpack_from("<hhhh", raw, 2)
            values = {
                "qw": qw / 32768.0,
                "qx": qx / 32768.0,
                "qy": qy / 32768.0,
                "qz": qz / 32768.0,
            }
        return ParsedPacket(
            parser=self.name,
            packet_ok=True,
            raw=raw,
            raw_text=None,
            values=values,
            notes=notes,
            frame_type=f"0x{frame_type:02X}",
        )


# Backward-compatible name used by the original project specification.
WitMotionParser = WitMotion11Parser
