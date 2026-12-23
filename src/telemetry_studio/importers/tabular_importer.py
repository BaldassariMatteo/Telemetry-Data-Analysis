from __future__ import annotations

from pathlib import Path
from typing import Any
import numpy as np
import polars as pl

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError


class TabularImporter(BaseImporter):
    """High-speed Polars importer for Parquet, JSON, NDJSON, and Excel (.xlsx) telemetry files."""

    name = "Parquet / JSON / Excel (.parquet, .json, .xlsx)"
    extensions = (".parquet", ".json", ".ndjson", ".xlsx")

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        ext = path.suffix.lower()
        try:
            if ext == ".parquet":
                df = pl.read_parquet(path)
            elif ext == ".json":
                df = pl.read_json(path)
            elif ext == ".ndjson":
                df = pl.read_ndjson(path)
            elif ext == ".xlsx":
                df = pl.read_excel(path)
            else:
                raise ImporterError(f"Estensione tabellare non supportata: {ext}")
        except Exception as exc:
            raise ImporterError(f"Errore lettura file '{path.name}': {exc}") from exc

        if df.height < 2 or df.width < 2:
            raise ImporterError(f"Il file '{path.name}' contiene troppi pochi dati.")

        # Select numeric columns
        num_cols = [c for c, dt in zip(df.columns, df.dtypes) if dt.is_numeric()]
        if not num_cols:
            raise ImporterError(f"Nessuna colonna numerica trovata in '{path.name}'.")

        time_col = next(
            (c for c in num_cols if c.lower() in ("time", "timestamp", "t", "elapsed_time", "tempo")),
            None,
        )
        if time_col is not None:
            t_vec = df[time_col].to_numpy().astype(np.float64)
            t_vec = np.nan_to_num(t_vec, nan=0.0)
            t_vec = t_vec - t_vec[0]
        else:
            t_vec = np.arange(df.height, dtype=np.float64) / 100.0

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format=f"Tabular ({ext})",
                venue=path.stem,
            )
        )

        for col in num_cols:
            if col == time_col:
                continue
            vals = np.nan_to_num(df[col].to_numpy().astype(np.float64), nan=0.0)
            session.add_channel(Channel(name=col, unit="", time=t_vec, values=vals))

        detect_and_populate_laps(session)
        return session
