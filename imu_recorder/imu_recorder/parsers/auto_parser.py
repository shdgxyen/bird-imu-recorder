"""Protocol auto-detection for a single IMU byte stream."""

from __future__ import annotations

from .ascii_parser import AsciiParser, looks_like_ascii_packet
from .base import BaseParser, ParsedPacket
from .raw_parser import RawParser
from .wit_bt50_parser import WitBt50Parser
from .witmotion_parser import WitMotion11Parser


_WIT11_TYPES = frozenset((0x51, 0x52, 0x53, 0x54, 0x59))
_BT50_TYPES = frozenset((0x61, 0x71))


class AutoParser(BaseParser):
    """Select one protocol from a short prefix, then stream to that parser.

    A physical IMU connection normally carries one framing protocol, so the
    selection is intentionally sticky.  Register replies and realtime BT50
    packets can still interleave because both are handled by ``WitBt50Parser``.
    """

    name = "auto"

    def __init__(
        self,
        *,
        bt50_mode: str = "inertial",
        mode: str | None = None,
        raw_threshold: int = 64,
    ) -> None:
        if raw_threshold < 2:
            raise ValueError("raw_threshold must be at least 2")
        self._buffer = bytearray()
        self._active: BaseParser | None = None
        # ``mode`` is the short CLI/source spelling; keep ``bt50_mode`` for a
        # self-documenting parser-only API.
        self._bt50_mode = mode if mode is not None else bt50_mode
        self._raw_threshold = raw_threshold

    @property
    def active_parser(self) -> BaseParser | None:
        return self._active

    @property
    def selected_parser(self) -> str | None:
        return self._active.name if self._active is not None else None

    def feed(self, data: bytes) -> list[ParsedPacket]:
        if self._active is not None:
            return self._active.feed(data)
        if data:
            self._buffer.extend(data)
        self._select_if_possible()
        if self._active is None:
            return []
        pending = bytes(self._buffer)
        self._buffer.clear()
        return self._active.feed(pending)

    def flush(self) -> list[ParsedPacket]:
        if self._active is None:
            if not self._buffer:
                return []
            self._active = RawParser()
            pending = bytes(self._buffer)
            self._buffer.clear()
            packets = self._active.feed(pending)
            packets.extend(self._active.flush())
            return packets
        packets: list[ParsedPacket] = []
        if self._buffer:
            pending = bytes(self._buffer)
            self._buffer.clear()
            packets.extend(self._active.feed(pending))
        packets.extend(self._active.flush())
        return packets

    def _select_if_possible(self) -> None:
        binary = self._earliest_binary_signature()
        if binary is not None:
            _, protocol = binary
            if protocol == "bt50":
                self._active = WitBt50Parser(mode=self._bt50_mode)
            else:
                self._active = WitMotion11Parser()
            return

        newline = self._buffer.find(b"\n")
        if newline >= 0:
            first_nonempty: bytes | None = None
            for candidate in bytes(self._buffer[: newline + 1]).splitlines():
                if candidate.strip():
                    first_nonempty = candidate
                    break
            if first_nonempty is not None and looks_like_ascii_packet(first_nonempty):
                self._active = AsciiParser()
                return
            # A completed, non-ASCII-looking line is enough evidence for raw.
            if first_nonempty is not None:
                self._active = RawParser()
                return

        if len(self._buffer) >= self._raw_threshold:
            # Do not throw away a split binary header, or a long printable
            # ASCII row whose newline simply arrived in the next read.
            if self._buffer.endswith(b"\x55"):
                return
            try:
                prefix = self._buffer.decode("utf-8")
            except UnicodeDecodeError:
                prefix = ""
            if prefix and len(self._buffer) < 4096 and all(
                character.isprintable() or character in "\r\n\t" for character in prefix
            ):
                return
            self._active = RawParser()

    def _earliest_binary_signature(self) -> tuple[int, str] | None:
        matches: list[tuple[int, str]] = []
        data = self._buffer
        for index in range(max(0, len(data) - 1)):
            if data[index] != 0x55:
                continue
            kind = data[index + 1]
            if kind in _BT50_TYPES:
                matches.append((index, "bt50"))
            elif kind in _WIT11_TYPES:
                matches.append((index, "wit11"))
        return min(matches, key=lambda item: item[0]) if matches else None


def create_parser(name: str = "auto", **kwargs: object) -> BaseParser:
    """Create a parser from CLI-friendly aliases."""

    normalized = name.strip().lower().replace("-", "_")
    if normalized in {"auto", "detect"}:
        return AutoParser(**kwargs)  # type: ignore[arg-type]
    if normalized in {"ascii", "text"}:
        return AsciiParser()
    if normalized in {"wit", "witmotion", "witmotion11", "wit_11"}:
        return WitMotion11Parser()
    if normalized in {"bt50", "wit_bt50", "wt9011dcl_bt50"}:
        return WitBt50Parser(**kwargs)  # type: ignore[arg-type]
    if normalized in {"raw", "unknown"}:
        return RawParser()
    raise ValueError(f"unknown parser: {name!r}")
