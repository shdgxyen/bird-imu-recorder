"""Common parser types used by the recorder.

The parsers deliberately do not attach timestamps.  A source owns the receive
timestamp while a parser only turns a byte stream into protocol packets.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


PacketValue = float | str | None


@dataclass
class ParsedPacket:
    """One frame (or one explicitly preserved malformed fragment)."""

    parser: str
    packet_ok: bool
    raw: bytes
    raw_text: str | None
    values: dict[str, PacketValue] = field(default_factory=dict)
    notes: str = ""
    frame_type: str = ""


class BaseParser(ABC):
    """Small streaming-parser interface shared by every implementation."""

    name = "base"

    @abstractmethod
    def feed(self, data: bytes) -> list[ParsedPacket]:
        """Consume zero or more bytes and return every complete packet."""

    @abstractmethod
    def flush(self) -> list[ParsedPacket]:
        """Finish the stream and return any buffered fragment."""


def printable_text(data: bytes) -> str | None:
    """Return decoded text only when a raw chunk is plausibly human-readable."""

    if not data:
        return ""
    try:
        value = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if all(character.isprintable() or character in "\r\n\t" for character in value):
        return value
    return None
