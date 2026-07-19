from __future__ import annotations

from typing import Any


class SourceError(RuntimeError):
    """A recoverable device error with optional diagnostic evidence."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details
