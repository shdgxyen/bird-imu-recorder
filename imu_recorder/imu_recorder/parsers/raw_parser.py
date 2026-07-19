"""Lossless fallback for an unknown byte protocol."""

from __future__ import annotations

from .base import BaseParser, ParsedPacket, printable_text


class RawParser(BaseParser):
    """Emit each received chunk without interpreting it.

    ``packet_ok`` is false by design: bytes were received successfully, but no
    sensor packet has been validated.  This distinction lets the capture report
    classify an active unknown stream as ``partial`` instead of fully parsed.
    """

    name = "raw"

    def feed(self, data: bytes) -> list[ParsedPacket]:
        if not data:
            return []
        raw = bytes(data)
        return [
            ParsedPacket(
                parser=self.name,
                packet_ok=False,
                raw=raw,
                raw_text=printable_text(raw),
                values={},
                notes="unknown protocol; raw bytes preserved",
                frame_type="raw",
            )
        ]

    def flush(self) -> list[ParsedPacket]:
        return []
