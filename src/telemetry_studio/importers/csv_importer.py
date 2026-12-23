from __future__ import annotations

from pathlib import Path
import re
from typing import Any
import numpy as np

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError


_NUMERIC_RE = re.compile(r"^[+-]?(\d+([.,]\d*)?|[.,]\d+)([eE][+-]?\d+)?$")


def _is_numeric_token(tok: str) -> bool:
    t = tok.strip().strip('"')
    return bool(t) and bool(_NUMERIC_RE.match(t))


def _split_line(line: str, sep: str) -> list[str]:
    return [p.strip().strip('"') for p in line.strip().split(sep)]


class SmartCsvImporter(BaseImporter):
    """Universal importer for generic CSV/TSV, AiM Race Studio CSV, and MoTeC CSV exports."""

    name = "CSV / TSV / AiM & MoTeC CSV"
    extensions = (".csv", ".tsv", ".txt")

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        raw_lines = [ln for ln in text.splitlines() if ln.strip()]
        if len(raw_lines) < 2:
            raise ImporterError(f"Il file CSV '{path.name}' non contiene abbastanza righe.")

        # Detect delimiter from the tail of the file (where numeric rows live)
        sample_tail = raw_lines[-min(25, len(raw_lines)) :]
        best_sep = ","
        best_count = -1
        for candidate in (",", ";", "\t"):
            counts = [ln.count(candidate) for ln in sample_tail]
            med = int(np.median(counts))
            if med > best_count:
                best_count = med
                best_sep = candidate

        if best_count < 1:
            raise ImporterError(f"Impossibile rilevare il separatore di colonne in '{path.name}'.")

        expected_cols = best_count + 1

        # Locate the first numeric data row matching the table column count
        first_data_idx = -1
        for idx, ln in enumerate(raw_lines):
            parts = _split_line(ln, best_sep)
            if len(parts) >= 2 and abs(len(parts) - expected_cols) <= max(2, expected_cols // 5):
                if not _is_numeric_token(parts[0]):
                    continue
                check_slice = parts[: min(12, len(parts))]
                num_hits = sum(1 for p in check_slice if _is_numeric_token(p))
                if num_hits >= max(2, int(0.85 * len(check_slice))):
                    first_data_idx = idx
                    break

        if first_data_idx <= 0:
            raise ImporterError(f"Nessuna intestazione colonne o dati numerici trovati in '{path.name}'.")

        # Parse pre-header metadata (AiM / MoTeC key-value lines) & locate column names + optional units row
        meta_kv: dict[str, str] = {}
        beacons: list[float] = []
        sample_rate_meta: float = 0.0

        # Check whether the row immediately before data is a units row or column names row
        prev1 = _split_line(raw_lines[first_data_idx - 1], best_sep)
        data0 = _split_line(raw_lines[first_data_idx], best_sep)
        n_cols = len(data0)

        col_names: list[str]
        col_units: list[str]

        if first_data_idx >= 2:
            prev2 = _split_line(raw_lines[first_data_idx - 2], best_sep)
            # Heuristic: if prev2 also has ~n_cols non-empty names, prev2=headers & prev1=units
            if abs(len(prev2) - n_cols) <= 2 and abs(len(prev1) - n_cols) <= 2 and len(prev2) >= 2:
                # Check if prev2 isn't a 2-column metadata line when n_cols > 2
                if not (n_cols > 3 and sum(1 for x in prev2 if x) <= 2):
                    col_names = prev2
                    col_units = prev1
                    meta_end = first_data_idx - 2
                else:
                    col_names = prev1
                    col_units = [""] * len(col_names)
                    meta_end = first_data_idx - 1
            else:
                col_names = prev1
                col_units = [""] * len(col_names)
                meta_end = first_data_idx - 1
        else:
            col_names = prev1
            col_units = [""] * len(col_names)
            meta_end = 0

        for ln in raw_lines[:meta_end]:
            parts = _split_line(ln, best_sep)
            if len(parts) >= 2 and parts[0]:
                key = parts[0].lower()
                meta_kv[key] = parts[1]
                if "beacon" in key:
                    for tok in parts[1:]:
                        tok_clean = tok.replace(",", ".")
                        try:
                            beacons.append(float(tok_clean))
                        except ValueError:
                            pass
                elif "sample rate" in key or "samplerate" in key:
                    try:
                        sample_rate_meta = float(parts[1].split()[0].replace(",", "."))
                    except ValueError:
                        pass

        # Parse numeric matrix quickly
        data_lines = raw_lines[first_data_idx:]
        use_comma_decimal = best_sep == ";" and any("," in p for p in data0)
        rows: list[list[float]] = []
        for ln in data_lines:
            if use_comma_decimal:
                ln = ln.replace(",", ".")
            parts = _split_line(ln, best_sep)
            if len(parts) < 2:
                continue
            row_vals: list[float] = []
            for c_idx in range(min(len(col_names), len(parts))):
                tok = parts[c_idx]
                try:
                    row_vals.append(float(tok))
                except ValueError:
                    row_vals.append(np.nan)
            if len(row_vals) < len(col_names):
                row_vals.extend([np.nan] * (len(col_names) - len(row_vals)))
            rows.append(row_vals)

        if not rows:
            raise ImporterError(f"Nessuna riga dati valida letta da '{path.name}'.")

        mat = np.asarray(rows, dtype=np.float64)
        # Replace sparse NaNs via forward/zero fill
        mat = np.nan_to_num(mat, nan=0.0)

        # Find time column
        time_col_idx = -1
        for idx, cname in enumerate(col_names):
            cl = cname.lower().strip()
            if cl in ("time", "timestamp", "t", "elapsed time", "tempo", "time (s)"):
                time_col_idx = idx
                break

        if time_col_idx >= 0:
            t_vec = mat[:, time_col_idx].copy()
            u_time = col_units[time_col_idx].lower().strip() if time_col_idx < len(col_units) else "s"
            if u_time in ("ms", "msec", "milliseconds"):
                t_vec = t_vec / 1000.0
            t_vec = t_vec - t_vec[0]
        else:
            hz = sample_rate_meta if sample_rate_meta > 0 else 100.0
            t_vec = np.arange(mat.shape[0], dtype=np.float64) / hz

        # Ensure strictly non-decreasing timestamps
        if t_vec.size > 1 and np.any(np.diff(t_vec) < 0):
            order = np.argsort(t_vec)
            t_vec = t_vec[order]
            mat = mat[order]

        meta = SessionMetadata(
            source_path=str(path),
            source_format=meta_kv.get("format", "CSV Telemetry"),
            driver=meta_kv.get("racer", meta_kv.get("driver", "Driver")),
            vehicle=meta_kv.get("vehicle", meta_kv.get("car", "Race Car")),
            venue=meta_kv.get("venue", meta_kv.get("track", path.stem)),
            session_date=meta_kv.get("date", ""),
            comment=meta_kv.get("comment", ""),
            extra=meta_kv,
        )
        session = TelemetrySession(metadata=meta)

        for idx, cname in enumerate(col_names):
            if idx == time_col_idx or not cname:
                continue
            unit = col_units[idx] if idx < len(col_units) else ""
            # Handle embedded unit in header like "Speed [km/h]" or "Speed (km/h)"
            m_unit = re.match(r"^(.+?)\s*[\[\(]([^\]\)]+)[\]\)]$", cname)
            if m_unit and not unit:
                cname = m_unit.group(1).strip()
                unit = m_unit.group(2).strip()
            session.add_channel(Channel(name=cname, unit=unit, time=t_vec, values=mat[:, idx]))

        detect_and_populate_laps(session, explicit_beacons=beacons if beacons else None)
        return session
