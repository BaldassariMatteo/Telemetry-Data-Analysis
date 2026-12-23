from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from telemetry_studio.core.models import TelemetrySession


class ImporterError(RuntimeError):
    """Base error raised when an importer cannot decode a telemetry file."""


class MissingCompanionFileError(ImporterError):
    """Raised when an importer needs an auxiliary file (e.g. a .dbc for CAN logs)."""

    def __init__(self, message: str, file_filter: str = "DBC Files (*.dbc)") -> None:
        super().__init__(message)
        self.file_filter = file_filter


class BaseImporter(ABC):
    """Abstract plugin interface for reading a motorsport telemetry file format."""

    name: str = "Base Importer"
    extensions: tuple[str, ...] = ()

    def can_read(self, path: Path) -> bool:
        return path.suffix.lower() in self.extensions

    @abstractmethod
    def load(self, path: Path, **options: Any) -> TelemetrySession:
        """Parse `path` and return a canonical `TelemetrySession`."""
