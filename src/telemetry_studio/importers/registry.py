from __future__ import annotations

from pathlib import Path
from typing import Any

from telemetry_studio.core.models import TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError
from telemetry_studio.importers.can_importer import CanLogImporter
from telemetry_studio.importers.csv_importer import SmartCsvImporter
from telemetry_studio.importers.mdf_importer import AsamMdfImporter
from telemetry_studio.importers.motec_ld_importer import MotecLdImporter
from telemetry_studio.importers.tabular_importer import TabularImporter
from telemetry_studio.importers.vbo_importer import VboImporter
from telemetry_studio.importers.xrk_importer import AimXrkImporter


class ImporterRegistry:
    """Central plugin registry that routes telemetry files to the right format parser."""

    def __init__(self) -> None:
        self._importers: list[BaseImporter] = []

    def register(self, importer: BaseImporter) -> None:
        self._importers.append(importer)

    @property
    def importers(self) -> list[BaseImporter]:
        return list(self._importers)

    def supported_extensions(self) -> list[str]:
        exts: list[str] = []
        for imp in self._importers:
            for e in imp.extensions:
                if e not in exts:
                    exts.append(e)
        return exts

    def qt_file_dialog_filter(self) -> str:
        all_patterns = " ".join(f"*{ext}" for ext in self.supported_extensions())
        parts = [f"Tutti i file telemetrici ({all_patterns})"]
        for imp in self._importers:
            pats = " ".join(f"*{e}" for e in imp.extensions)
            parts.append(f"{imp.name} ({pats})")
        parts.append("Tutti i file (*.*)")
        return ";;".join(parts)

    def load_file(self, path: str | Path, **options: Any) -> TelemetrySession:
        p = Path(path)
        if not p.is_file():
            raise ImporterError(f"File non trovato: {p}")

        for imp in self._importers:
            if imp.can_read(p):
                return imp.load(p, **options)

        # Fallback attempt with SmartCsvImporter for custom text extensions (e.g. .log)
        try:
            return SmartCsvImporter().load(p, **options)
        except Exception as exc:
            raise ImporterError(
                f"Formato file '{p.suffix}' non riconosciuto e impossibile leggerlo come testo CSV.\n"
                f"Dettaglio: {exc}"
            ) from exc


def create_default_registry() -> ImporterRegistry:
    reg = ImporterRegistry()
    reg.register(MotecLdImporter())
    reg.register(VboImporter())
    reg.register(AsamMdfImporter())
    reg.register(CanLogImporter())
    reg.register(AimXrkImporter())
    reg.register(TabularImporter())
    reg.register(SmartCsvImporter())
    return reg
