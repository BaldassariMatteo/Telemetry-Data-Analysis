from __future__ import annotations

from pathlib import Path
from typing import Any
import numpy as np

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError


class AsamMdfImporter(BaseImporter):
    """Importer for Automotive & Motorsport ASAM MDF / MDF4 (.mf4, .mdf, .dat) files."""

    name = "Automotive ASAM MDF / MDF4 (.mf4, .mdf, .dat)"
    extensions = (".mf4", ".mdf", ".dat")

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        try:
            from asammdf import MDF
        except ImportError as exc:
            raise ImporterError(
                "Libreria 'asammdf' non disponibile per leggere file MDF4."
            ) from exc

        try:
            mdf = MDF(str(path))
        except Exception as exc:
            raise ImporterError(f"Errore nell'apertura del file MDF '{path.name}': {exc}") from exc

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format=f"ASAM MDF v{mdf.version}",
                venue=path.stem,
                session_date=str(getattr(mdf.header, "start_time", "")),
                comment=str(getattr(mdf.header, "comment", "")),
            )
        )

        try:
            for ch_name in mdf.channels_db:
                if ch_name.lower() in ("time", "t", "$master$"):
                    continue
                try:
                    sig = mdf.get(ch_name)
                except Exception:
                    continue
                if sig is None or len(sig.samples) == 0:
                    continue
                samples = np.asarray(sig.samples)
                if not np.issubdtype(samples.dtype, np.number):
                    continue
                timestamps = np.asarray(sig.timestamps, dtype=np.float64)
                if timestamps.size > 0:
                    timestamps = timestamps - timestamps[0]
                vals = np.nan_to_num(samples.astype(np.float64), nan=0.0)
                unit = str(getattr(sig, "unit", "") or "")
                session.add_channel(Channel(name=ch_name, unit=unit, time=timestamps, values=vals))
        finally:
            mdf.close()

        if not session.channels:
            raise ImporterError(f"Nessun segnale numerico trovato nel file MDF '{path.name}'.")

        detect_and_populate_laps(session)
        return session
