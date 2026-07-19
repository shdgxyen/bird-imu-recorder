"""Parser for WT9011DCL-BT50's dedicated 20-byte BLE protocol."""

from __future__ import annotations

import struct

from .base import BaseParser, ParsedPacket


_FRAME_SIZE = 20
_SIGNATURES = (b"\x55\x61", b"\x55\x71")

_RATE_HZ: dict[int, float | None] = {
    0x00: 0.1,
    0x01: 0.2,
    0x02: 0.5,
    0x03: 1.0,
    0x04: 2.0,
    0x05: 5.0,
    0x06: 10.0,
    0x07: 20.0,
    0x08: 50.0,
    0x09: 100.0,
    0x0B: 200.0,
    0x0C: None,  # single-shot return
}


def _battery_percent(register_value: int) -> float:
    """Map the 0x64 register using the dedicated BT50 voltage table."""

    if register_value > 413:
        return 100.0
    thresholds = (
        (406, 95.0),
        (402, 90.0),
        (397, 85.0),
        (393, 80.0),
        (390, 75.0),
        (386, 70.0),
        (384, 65.0),
        (381, 60.0),
        (376, 55.0),
        (373, 50.0),
        (370, 45.0),
        (368, 40.0),
        (366, 35.0),
        (364, 30.0),
        (362, 25.0),
        (359, 20.0),
        (355, 15.0),
        (350, 10.0),
        (342, 5.0),
    )
    for minimum, percent in thresholds:
        if register_value >= minimum:
            return percent
    return 0.0


class WitBt50Parser(BaseParser):
    """Parse interleaved ``55 61`` data and ``55 71`` register replies.

    ``55 61`` contains no checksum byte; all 20 bytes are payload.  Its layout
    depends on register ``0x96`` and cannot be inferred from the frame itself.
    The constructor therefore defaults to the factory inertial mode and allows
    callers that changed 0x96 to explicitly select ``displacement``.
    """

    name = "wit_bt50"

    def __init__(
        self,
        mode: str = "inertial",
        *,
        displacement: bool | None = None,
    ) -> None:
        self._buffer = bytearray()
        self._skipped_noise = 0
        if displacement is not None:
            mode = "displacement" if displacement else "inertial"
        self.set_mode(mode)

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        normalized = mode.strip().lower().replace("-", "_")
        aliases = {
            "default": "inertial",
            "imu": "inertial",
            "agpv0": "inertial",
            "agpv_0": "inertial",
            "inertial": "inertial",
            "position": "displacement",
            "displacement": "displacement",
            "agpv1": "displacement",
            "agpv_1": "displacement",
        }
        try:
            self._mode = aliases[normalized]
        except KeyError as exc:
            raise ValueError("BT50 mode must be 'inertial' or 'displacement'") from exc

    def set_displacement_mode(self, enabled: bool = True) -> None:
        self.set_mode("displacement" if enabled else "inertial")

    def feed(self, data: bytes) -> list[ParsedPacket]:
        if data:
            self._buffer.extend(data)
        packets: list[ParsedPacket] = []
        while True:
            header = self._find_signature()
            if header is None:
                # A final 0x55 may become a signature after the next callback.
                keep = 1 if self._buffer.endswith(b"\x55") else 0
                discard = len(self._buffer) - keep
                if discard:
                    self._skipped_noise += discard
                    del self._buffer[:discard]
                break
            if header:
                self._skipped_noise += header
                del self._buffer[:header]
            if len(self._buffer) < _FRAME_SIZE:
                break
            raw = bytes(self._buffer[:_FRAME_SIZE])
            del self._buffer[:_FRAME_SIZE]
            notes = self._take_noise_note()
            if raw[1] == 0x61:
                packets.append(self._decode_data(raw, notes))
            else:
                packets.append(self._decode_register_reply(raw, notes))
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
        notes += f"incomplete BT50 frame ({len(raw)}/{_FRAME_SIZE} bytes)"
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

    def _find_signature(self) -> int | None:
        positions = [position for signature in _SIGNATURES if (position := self._buffer.find(signature)) >= 0]
        return min(positions) if positions else None

    def _take_noise_note(self) -> str:
        if not self._skipped_noise:
            return ""
        count = self._skipped_noise
        self._skipped_noise = 0
        return f"resynchronized after {count} noise byte(s)"

    def _decode_data(self, raw: bytes, notes: str) -> ParsedPacket:
        fields = struct.unpack_from("<9h", raw, 2)
        if self._mode == "displacement":
            x, y, z, vx, vy, vz, roll, pitch, yaw = fields
            values: dict[str, float | str | None] = {
                "x_mm": float(x),
                "y_mm": float(y),
                "z_mm": float(z),
                "vx_mm_s": float(vx),
                "vy_mm_s": float(vy),
                "vz_mm_s": float(vz),
                "roll_deg": roll / 32768.0 * 180.0,
                "pitch_deg": pitch / 32768.0 * 180.0,
                "yaw_deg": yaw / 32768.0 * 180.0,
                "bt50_data_mode": "displacement",
            }
            frame_name = "0x61_displacement"
        else:
            ax, ay, az, gx, gy, gz, roll, pitch, yaw = fields
            values = {
                "ax_g": ax / 32768.0 * 16.0,
                "ay_g": ay / 32768.0 * 16.0,
                "az_g": az / 32768.0 * 16.0,
                "gx_dps": gx / 32768.0 * 2000.0,
                "gy_dps": gy / 32768.0 * 2000.0,
                "gz_dps": gz / 32768.0 * 2000.0,
                "roll_deg": roll / 32768.0 * 180.0,
                "pitch_deg": pitch / 32768.0 * 180.0,
                "yaw_deg": yaw / 32768.0 * 180.0,
                "bt50_data_mode": "inertial",
            }
            frame_name = "0x61_inertial"
        if notes:
            notes += "; "
        # Avoid labelling a valid frame as an error in consumers that count the
        # word used by classic 11-byte checksum-failure notes.
        notes += "BT50 0x61 protocol provides no integrity byte"
        return ParsedPacket(
            parser=self.name,
            packet_ok=True,
            raw=raw,
            raw_text=None,
            values=values,
            notes=notes,
            frame_type=frame_name,
        )

    def _decode_register_reply(self, raw: bytes, notes: str) -> ParsedPacket:
        start = int.from_bytes(raw[2:4], "little", signed=False)
        unsigned = list(struct.unpack_from("<8H", raw, 4))
        signed = list(struct.unpack_from("<8h", raw, 4))
        values: dict[str, float | str | None] = {
            "register_start": f"0x{start:04X}",
        }
        for offset, value in enumerate(unsigned):
            address = start + offset
            values[f"reg_0x{address:04X}_raw"] = float(value)

        def contains(address: int, count: int = 1) -> bool:
            return start <= address and address + count <= start + 8

        def s16(address: int) -> int:
            return signed[address - start]

        def u16(address: int) -> int:
            return unsigned[address - start]

        decoded: list[str] = []
        if contains(0x3A, 3):
            hx, hy, hz = (s16(0x3A), s16(0x3B), s16(0x3C))
            # The dedicated document and vendor SDK disagree on magnetic unit
            # scaling.  Preserve signed register values until hardware/App
            # comparison establishes the correct conversion for this firmware.
            values.update(
                {
                    "hx_raw": float(hx),
                    "hy_raw": float(hy),
                    "hz_raw": float(hz),
                    "mx_raw": float(hx),
                    "my_raw": float(hy),
                    "mz_raw": float(hz),
                }
            )
            decoded.append("magnetic field (raw signed registers)")
        if contains(0x40):
            values["temp_c"] = s16(0x40) / 100.0
            decoded.append("temperature")
        if contains(0x51, 4):
            values.update(
                {
                    "qw": s16(0x51) / 32768.0,
                    "qx": s16(0x52) / 32768.0,
                    "qy": s16(0x53) / 32768.0,
                    "qz": s16(0x54) / 32768.0,
                }
            )
            decoded.append("quaternion")
        if contains(0x64):
            battery = u16(0x64)
            values.update(
                {
                    "battery_raw": float(battery),
                    "battery_voltage_v": battery / 100.0,
                    "battery_v": battery / 100.0,
                    "battery_percent": _battery_percent(battery),
                }
            )
            decoded.append("battery")
        if contains(0x03):
            rate_code = u16(0x03)
            rate_hz = _RATE_HZ.get(rate_code)
            values["rate_code"] = float(rate_code)
            values["return_rate_hz"] = rate_hz
            values["rate_hz"] = rate_hz
            if rate_code == 0x0C:
                values["rate_mode"] = "single"
            elif rate_code not in _RATE_HZ:
                values["rate_mode"] = "unknown"
            decoded.append("return rate")

        if decoded:
            suffix = "decoded " + ", ".join(decoded)
            notes = f"{notes}; {suffix}" if notes else suffix
        return ParsedPacket(
            parser=self.name,
            packet_ok=True,
            raw=raw,
            raw_text=None,
            values=values,
            notes=notes,
            frame_type=f"0x71_reg_0x{start:04X}",
        )


BT50Parser = WitBt50Parser
