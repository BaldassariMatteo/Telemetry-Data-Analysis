from __future__ import annotations

from pathlib import Path
from typing import Any
import numpy as np

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError


def _vbox_time_to_seconds(tok: str) -> float:
    """Convert VBOX HHMMSS.sss UTC token to seconds since midnight."""
    val = tok.strip()
    if len(val) >= 6 and ("." not in val[:6]):
        hh = int(val[0:2])
        mm = int(val[2:4])
        ss = float(val[4:])
        return hh * 3600.0 + mm * 60.0 + ss
    return float(val)


class VboImporter(BaseImporter):
    """Importer for Racelogic VBOX (.vbo) motorsport GPS/CAN telemetry logs."""

    name = "Racelogic VBOX (.vbo)"
    extensions = (".vbo",)

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        lines = text.splitlines()

        section = ""
        header_names: list[str] = []
        units: list[str] = []
        col_names: list[str] = []
        comments: list[str] = []
        data_lines: list[str] = []

        for raw in lines:
            s = raw.strip()
            if not s:
                continue
            low = s.lower()
            if low.startswith("[") and low.endswith("]"):
                section = low[1:-1].strip()
                continue

            if section == "header":
                header_names.append(s)
            elif section == "channel units":
                units.append(s)
            elif section == "comments":
                comments.append(s)
            elif section == "column names":
                col_names.extend(s.split())
            elif section == "data":
                data_lines.append(s)

        if not data_lines:
            raise ImporterError(f"Sezione [data] mancante o vuota nel file VBOX '{path.name}'.")

        if not col_names:
            col_names = [h.replace(" ", "_") for h in header_names]

        n_cols = len(col_names)
        time_idx = next(
            (i for i, c in enumerate(col_names) if c.lower() in ("time", "utc")),
            1 if n_cols > 1 else 0,
        )

        rows: list[list[float]] = []
        for ln in data_lines:
            parts = ln.split()
            if len(parts) < 2:
                continue
            row: list[float] = []
            for i in range(min(n_cols, len(parts))):
                try:
                    if i == time_idx:
                        row.append(_vbox_time_to_seconds(parts[i]))
                    else:
                        row.append(float(parts[i]))
                except ValueError:
                    row.append(0.0)
            if len(row) < n_cols:
                row.extend([0.0] * (n_cols - len(row)))
            rows.append(row)

        if not rows:
            raise ImporterError(f"Nessun campione numerico valido nel file VBOX '{path.name}'.")

        mat = np.asarray(rows, dtype=np.float64)
        t_raw = mat[:, time_idx]
        # Unwrap midnight rollover (86400 s)
        diffs = np.diff(t_raw)
        rollovers = np.where(diffs < -43200.0)[0]
        for r_idx in rollovers:
            t_raw[r_idx + 1 :] += 86400.0
        t_vec = t_raw - t_raw[0]

        driver, vehicle, venue = "Driver", "VBOX Vehicle", path.stem
        for c in comments:
            cl = c.lower()
            if cl.startswith("driver:"):
                driver = c.split(":", 1)[1].strip()
            elif cl.startswith("vehicle:"):
                vehicle = c.split(":", 1)[1].strip()
            elif cl.startswith("venue:") or cl.startswith("track:"):
                venue = c.split(":", 1)[1].strip()

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format="Racelogic VBOX (.vbo)",
                driver=driver,
                vehicle=vehicle,
                venue=venue,
                comment="; ".join(comments[:4]),
            )
        )

        for i, cname in enumerate(col_names):
            if i == time_idx:
                continue
            cl = cname.lower()
            vals = mat[:, i].copy()
            unit = units[i] if i < len(units) else ""

            if cl in ("lat", "latitude"):
                # VBOX stores latitude in arc-minutes -> convert to decimal degrees
                vals = vals / 60.0
                cname = "GPS_Lat"
                unit = "deg"
            elif cl in ("long", "lon", "longitude"):
                # VBOX stores longitude in arc-minutes with West=+ / East=- -> invert & /60
                vals = -vals / 60.0
                cname = "GPS_Lon"
                unit = "deg"
            elif cl in ("velocity", "vel", "velocity_kmh"):
                cname = "Speed"
                unit = unit or "km/h"

            session.add_channel(Channel(name=cname, unit=unit, time=t_vec, values=vals))

        detect_and_populate_laps(session)
        return session
