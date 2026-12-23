from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Any
import numpy as np

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError


class AimXrkImporter(BaseImporter):
    """SDK DLL Bridge importer for proprietary AiM Race Studio (.xrk / .drk) binary files."""

    name = "AiM Race Studio Binary (.xrk, .drk)"
    extensions = (".xrk", ".drk")

    @staticmethod
    def _find_aim_dll() -> Path | None:
        env_dll = os.environ.get("AIM_XRK_DLL_PATH")
        if env_dll and Path(env_dll).is_file():
            return Path(env_dll)

        # Search project plugins/dlls folder
        proj_root = Path(__file__).resolve().parents[3]
        dll_dir = proj_root / "plugins" / "dlls"
        if dll_dir.is_dir():
            for candidate in dll_dir.glob("*.dll"):
                if "xrk" in candidate.name.lower():
                    return candidate
        return None

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        dll_path = self._find_aim_dll()
        if dll_path is None:
            proj_root = Path(__file__).resolve().parents[3]
            dll_dir = proj_root / "plugins" / "dlls"
            raise ImporterError(
                "Formato binario proprietario AiM (.xrk/.drk) rilevato.\n\n"
                "Per decodificare direttamente i file .xrk nativi:\n"
                f"1. Copia la libreria ufficiale 64-bit AiM ('MatLabXRK-2017-64-ReleaseU.dll') nella cartella:\n"
                f"   {dll_dir}\n"
                "2. In alternativa, esporta in formato AiM CSV da Race Studio 3: Telemetry Studio "
                "legge automaticamente tutti i metadati e i Beacon Markers dei CSV AiM."
            )

        dll = ctypes.CDLL(str(dll_path))
        dll.open_file.argtypes = [ctypes.c_char_p]
        dll.open_file.restype = ctypes.c_int
        dll.close_file_i.argtypes = [ctypes.c_int]
        dll.get_channels_count.argtypes = [ctypes.c_int]
        dll.get_channels_count.restype = ctypes.c_int
        dll.get_channel_name.argtypes = [ctypes.c_int, ctypes.c_int]
        dll.get_channel_name.restype = ctypes.c_char_p
        dll.get_channel_units.argtypes = [ctypes.c_int, ctypes.c_int]
        dll.get_channel_units.restype = ctypes.c_char_p
        dll.get_channel_samples_count.argtypes = [ctypes.c_int, ctypes.c_int]
        dll.get_channel_samples_count.restype = ctypes.c_int
        dll.get_channel_samples.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.c_int,
        ]
        dll.get_channel_samples.restype = ctypes.c_int

        idx = dll.open_file(str(path).encode("utf-8"))
        if idx <= 0:
            raise ImporterError(f"La DLL AiM non è riuscita ad aprire '{path.name}'.")

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format="AiM Binary (.xrk)",
                venue=path.stem,
            )
        )
        try:
            n_ch = dll.get_channels_count(idx)
            for c_idx in range(n_ch):
                n_samp = dll.get_channel_samples_count(idx, c_idx)
                if n_samp <= 0:
                    continue
                raw_name = dll.get_channel_name(idx, c_idx)
                raw_unit = dll.get_channel_units(idx, c_idx)
                name = raw_name.decode("utf-8", errors="replace") if raw_name else f"CH_{c_idx}"
                unit = raw_unit.decode("utf-8", errors="replace") if raw_unit else ""

                t_arr = np.zeros(n_samp, dtype=np.float64)
                v_arr = np.zeros(n_samp, dtype=np.float64)
                dll.get_channel_samples(
                    idx,
                    c_idx,
                    t_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                    v_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                    n_samp,
                )
                # AiM DLL returns timestamps in milliseconds
                session.add_channel(Channel(name=name, unit=unit, time=t_arr / 1000.0, values=v_arr))
        finally:
            dll.close_file_i(idx)

        detect_and_populate_laps(session)
        return session
