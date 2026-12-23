from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any
import numpy as np

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError, MissingCompanionFileError


class CanLogImporter(BaseImporter):
    """Importer for raw CAN Bus logs (.blf, .asc, .trc) decoded with a .dbc database."""

    name = "CAN Bus Log (.blf, .asc) + .dbc"
    extensions = (".blf", ".asc")

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        try:
            import can
            import cantools
        except ImportError as exc:
            raise ImporterError(
                "Librerie 'python-can' e 'cantools' necessarie per leggere log CAN."
            ) from exc

        dbc_opt = options.get("companion_path") or options.get("dbc_path")
        dbc_path: Path | None = Path(dbc_opt) if dbc_opt else None

        if dbc_path is None or not dbc_path.is_file():
            # Auto-discover a .dbc in the same folder
            same_stem = path.with_suffix(".dbc")
            if same_stem.is_file():
                dbc_path = same_stem
            else:
                candidates = list(path.parent.glob("*.dbc"))
                if len(candidates) == 1:
                    dbc_path = candidates[0]

        if dbc_path is None or not dbc_path.is_file():
            raise MissingCompanionFileError(
                f"Per decodificare il log CAN '{path.name}' seleziona il file database CAN (.dbc).",
                file_filter="CAN Database (*.dbc)",
            )

        db = cantools.database.load_file(str(dbc_path))
        msg_by_id = {m.frame_id: m for m in db.messages}

        sig_times: dict[str, list[float]] = defaultdict(list)
        sig_vals: dict[str, list[float]] = defaultdict(list)
        sig_units: dict[str, str] = {}

        t0: float | None = None
        reader = can.LogReader(str(path))
        try:
            for msg in reader:
                spec = msg_by_id.get(msg.arbitration_id)
                if spec is None:
                    continue
                if t0 is None:
                    t0 = float(msg.timestamp)
                t_rel = max(0.0, float(msg.timestamp) - t0)
                try:
                    decoded = spec.decode(msg.data, decode_choices=False)
                except Exception:
                    continue
                for s_name, s_val in decoded.items():
                    if isinstance(s_val, (int, float)):
                        sig_times[s_name].append(t_rel)
                        sig_vals[s_name].append(float(s_val))
                        if s_name not in sig_units:
                            sig_obj = spec.get_signal_by_name(s_name)
                            sig_units[s_name] = str(sig_obj.unit or "")
        finally:
            if hasattr(reader, "stop"):
                reader.stop()

        if not sig_vals:
            raise ImporterError(
                f"Nessun messaggio CAN decodificato da '{path.name}' usando '{dbc_path.name}'."
            )

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format=f"CAN Log ({path.suffix}) + {dbc_path.name}",
                venue=path.stem,
            )
        )
        for s_name, times in sig_times.items():
            session.add_channel(
                Channel(
                    name=s_name,
                    unit=sig_units.get(s_name, ""),
                    time=np.asarray(times, dtype=np.float64),
                    values=np.asarray(sig_vals[s_name], dtype=np.float64),
                )
            )

        detect_and_populate_laps(session)
        return session
