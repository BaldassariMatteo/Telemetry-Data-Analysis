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


def _parse_ldx_companion(ldx_path: Path) -> tuple[list[float], dict[str, str]]:
    """Read companion MoTeC .ldx XML file and extract (beacon_timestamps_s, details_dict)."""
    if not ldx_path.is_file():
        return [], {}
    beacons: list[float] = []
    details: dict[str, str] = {}
    try:
        tree = ET.parse(ldx_path)
        root = tree.getroot()
        for marker in root.iter("Marker"):
            cls_name = marker.attrib.get("ClassName", "")
            t_str = marker.attrib.get("Time")
            if t_str is not None and (not cls_name or cls_name == "BCN"):
                beacons.append(float(t_str) * 1e-6)
        for s_node in root.iter("String"):
            sid = s_node.attrib.get("Id")
            sval = s_node.attrib.get("Value")
            if sid and sval is not None:
                details[sid] = sval
    except Exception:
        pass
    return sorted(set(beacons)), details


def _extract_beacons_from_running_lap_time(session: TelemetrySession) -> list[float]:
    """Extract sub-millisecond beacon crossings from MoTeC 'Lap Time Running' sawtooth resets."""
    ltr = session.channels.get("Lap Time Running")
    if ltr is None or ltr.time.size < 4:
        return []

    t = ltr.time
    v = ltr.values
    # Detect sawtooth drops where running lap timer resets across Start/Finish
    drops = np.where(np.diff(v) < -2.0)[0]
    beacons: list[float] = []
    for idx in drops:
        # At sample idx+1 after crossing, elapsed time since beacon is v[idx+1]
        t_cross = float(t[idx + 1] - v[idx + 1])
        if 0.0 <= t_cross <= float(t[-1]):
            if not beacons or (t_cross - beacons[-1]) >= 5.0:
                beacons.append(t_cross)
    return beacons


class MotecLdImporter(BaseImporter):
    """Pure-Python binary importer for MoTeC i2 / M1 ECU (.ld) telemetry logs + (.ldx) metadata."""

    name = "MoTeC i2 / M1 Binary (.ld)"
    extensions = (".ld",)

    def load(self, path: Path, **options: Any) -> TelemetrySession:
        data = path.read_bytes()
        if len(data) < 256:
            raise ImporterError(f"Il file MoTeC '{path.name}' è troppo piccolo o corrotto.")

        (ld_marker,) = struct.unpack_from("<I", data, 0)
        (ch_meta_ptr,) = struct.unpack_from("<I", data, 8)
        if ch_meta_ptr == 0 or ch_meta_ptr >= len(data):
            raise ImporterError(f"Puntatore canali non valido nel file MoTeC '{path.name}'.")

        date_str = _decode_cstr(data[94:110]) if len(data) >= 420 else ""
        time_str = _decode_cstr(data[126:142]) if len(data) >= 420 else ""
        driver = _decode_cstr(data[158:222]) if len(data) >= 420 else ""
        vehicle = _decode_cstr(data[222:286]) if len(data) >= 420 else ""
        venue = _decode_cstr(data[350:414]) if len(data) >= 420 else ""
        comment = _decode_cstr(data[1572:1636]) if len(data) >= 1640 else ""

        beacons, ldx_details = _parse_ldx_companion(path.with_suffix(".ldx"))

        session = TelemetrySession(
            metadata=SessionMetadata(
                source_path=str(path),
                source_format=f"MoTeC Binary (.ld)",
                driver=driver or "Driver",
                vehicle=vehicle or "MoTeC Vehicle",
                venue=venue or path.stem,
                session_date=f"{date_str} {time_str}".strip(),
                comment=comment,
                extra=ldx_details,
            )
        )

        visited: set[int] = set()
        ptr = ch_meta_ptr
        while ptr != 0 and ptr + 84 <= len(data) and ptr not in visited:
            visited.add(ptr)
            # Standard MoTeC .ld channel header (32 bytes before name):
            # 0..16: prev_ptr, next_ptr, data_ptr, n_data (<IIII)
            # 16..24: unk_counter, dtype, datasize, freq_hz (<HHHH)
            # 24..32: shift, mul, scale, dec_places (<hhhh)
            (
                _prev_ptr,
                next_ptr,
                data_ptr,
                n_data,
                _unk_counter,
                dtype,
                datasize,
                freq_hz,
                shift,
                mul,
                scale,
                dec_places,
            ) = struct.unpack_from("<IIIIHHHHhhhh", data, ptr)

            ch_name = _decode_cstr(data[ptr + 32 : ptr + 64]) or f"Channel_{len(visited)}"
            # In MoTeC M1/i2 .ld files, unit (12B) is at offset 64..76 (fallback 72..84 for legacy layouts)
            unit = _decode_cstr(data[ptr + 64 : ptr + 76])
            if not unit:
                unit = _decode_cstr(data[ptr + 72 : ptr + 84])

            byte_len = n_data * datasize
            if n_data > 0 and datasize in (1, 2, 4, 8) and data_ptr + byte_len <= len(data):
                buf = memoryview(data)[data_ptr : data_ptr + byte_len]
                vals: np.ndarray | None = None

                if dtype in (0x0007, 0x0008):  # IEEE Floating-point (float16, float32, float64)
                    float_map = {2: "<f2", 4: "<f4", 8: "<f8"}
                    np_dt = float_map.get(datasize)
                    if np_dt is not None:
                        vals = np.frombuffer(buf, dtype=np_dt).astype(np.float64)
                elif dtype in (0x0004, 0x0006):  # Unsigned integers
                    uint_map = {1: "<u1", 2: "<u2", 4: "<u4", 8: "<u8"}
                    np_dt = uint_map.get(datasize)
                    if np_dt is not None:
                        raw_u = np.frombuffer(buf, dtype=np_dt).astype(np.float64)
                        sc = float(scale) if scale != 0 else 1.0
                        ml = float(mul) if mul != 0 else 1.0
                        vals = (raw_u / sc * (10.0 ** (-dec_places)) + float(shift)) * ml
                else:  # Signed integers (0x0001, 0x0002, 0x0003, 0x0005, etc.)
                    int_map = {1: "<i1", 2: "<i2", 4: "<i4", 8: "<i8"}
                    np_dt = int_map.get(datasize)
                    if np_dt is not None:
                        raw_i = np.frombuffer(buf, dtype=np_dt).astype(np.float64)
                        sc = float(scale) if scale != 0 else 1.0
                        ml = float(mul) if mul != 0 else 1.0
                        vals = (raw_i / sc * (10.0 ** (-dec_places)) + float(shift)) * ml

                if vals is not None:
                    vals = np.nan_to_num(vals, nan=0.0, posinf=0.0, neginf=0.0)
                    hz = float(freq_hz) if freq_hz > 0 else 10.0
                    t_vec = np.arange(vals.size, dtype=np.float64) / hz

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

        if not beacons:
            beacons = _extract_beacons_from_running_lap_time(session)

        detect_and_populate_laps(session, explicit_beacons=beacons if beacons else None)
        return session
