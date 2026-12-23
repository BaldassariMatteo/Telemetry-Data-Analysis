from __future__ import annotations

from pathlib import Path
import struct
from typing import Any
import xml.etree.ElementTree as ET
import numpy as np

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession
from telemetry_studio.importers.base import BaseImporter, ImporterError


def _decode_cstr(raw: bytes) -> str:
    nul = raw.find(b"\x00")
    if nul >= 0:
        raw = raw[:nul]
    return raw.decode("utf-8", errors="replace").strip()


def _parse_ldx_beacons(ldx_path: Path) -> list[float]:
    """Read companion MoTeC .ldx XML file and extract beacon timestamps in seconds."""
    if not ldx_path.is_file():
        return []
    try:
        tree = ET.parse(ldx_path)
        root = tree.getroot()
        beacons: list[float] = []
        for marker in root.iter("Marker"):
            cls_name = marker.attrib.get("ClassName", "")
            t_str = marker.attrib.get("Time")
            if t_str is not None and (not cls_name or cls_name == "BCN"):
                # MoTeC LDX stores marker Time in microseconds
                t_val = float(t_str) * 1e-6
                beacons.append(t_val)
        return sorted(set(beacons))
    except Exception:
        return []


class MotecLdImporter(BaseImporter):
    """Pure-Python binary importer for MoTeC i2 (.ld) telemetry logs + (.ldx) beacons."""

    name = "MoTeC i2 Binary (.ld)"
    extensions = (".ld",)

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        data = path.read_bytes()
        if len(data) < 256:
            raise ImporterError(f"Il file MoTeC '{path.name}' è troppo piccolo o corrotto.")

        (ld_marker,) = struct.unpack_from("<I", data, 0)
        (ch_meta_ptr,) = struct.unpack_from("<I", data, 8)
        if ch_meta_ptr == 0 or ch_meta_ptr >= len(data):
            raise ImporterError(f"Puntatore canali non valido nel file MoTeC '{path.name}'.")

        # Extract standard header strings safely if file header is large enough
        date_str = _decode_cstr(data[94:110]) if len(data) >= 420 else ""
        time_str = _decode_cstr(data[126:142]) if len(data) >= 420 else ""
        driver = _decode_cstr(data[158:222]) if len(data) >= 420 else "Driver"
        vehicle = _decode_cstr(data[222:286]) if len(data) >= 420 else "MoTeC Car"
        venue = _decode_cstr(data[350:414]) if len(data) >= 420 else path.stem
        comment = _decode_cstr(data[1572:1636]) if len(data) >= 1640 else ""

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format=f"MoTeC Binary (.ld, marker 0x{ld_marker:04x})",
                driver=driver or "Driver",
                vehicle=vehicle or "Race Car",
                venue=venue or path.stem,
                session_date=f"{date_str} {time_str}".strip(),
                comment=comment,
            )
        )

        visited: set[int] = set()
        ptr = ch_meta_ptr
        while ptr != 0 and ptr + 84 <= len(data) and ptr not in visited:
            visited.add(ptr)
            (
                _prev_ptr,
                next_ptr,
                data_ptr,
                n_data,
                dtype,
                datasize,
                freq_hz,
                shift,
                mul,
                scale,
                dec_places,
                _pad,
            ) = struct.unpack_from("<IIIIHHHHhhhh", data, ptr)

            ch_name = _decode_cstr(data[ptr + 32 : ptr + 64]) or f"Channel_{len(visited)}"
            unit = _decode_cstr(data[ptr + 72 : ptr + 84])

            byte_len = n_data * datasize
            if n_data > 0 and datasize in (2, 4) and data_ptr + byte_len <= len(data):
                buf = memoryview(data)[data_ptr : data_ptr + byte_len]
                if dtype == 0x0007:  # Floating point
                    np_dt = "<f4" if datasize == 4 else "<f2"
                    vals = np.frombuffer(buf, dtype=np_dt).astype(np.float64)
                else:  # Scaled signed integer (dtype 0x0003 / 0x0005 / etc.)
                    np_dt = "<i2" if datasize == 2 else "<i4"
                    raw_int = np.frombuffer(buf, dtype=np_dt).astype(np.float64)
                    sc = float(scale) if scale != 0 else 1.0
                    ml = float(mul) if mul != 0 else 1.0
                    vals = (raw_int / sc * (10.0 ** (-dec_places)) + float(shift)) * ml

                hz = float(freq_hz) if freq_hz > 0 else 10.0
                t_vec = np.arange(vals.size, dtype=np.float64) / hz

                # Ensure unique channel names if duplicates exist in MoTeC logger
                final_name = ch_name
                dup = 2
                while final_name in session.channels:
                    final_name = f"{ch_name}_{dup}"
                    dup += 1

                session.add_channel(
                    Channel(name=final_name, unit=unit, time=t_vec, values=vals, sample_rate_hz=hz)
                )

            ptr = next_ptr

        if not session.channels:
            raise ImporterError(f"Nessun canale decodificato dal file MoTeC '{path.name}'.")

        beacons = _parse_ldx_beacons(path.with_suffix(".ldx"))
        detect_and_populate_laps(session, explicit_beacons=beacons if beacons else None)
        return session
