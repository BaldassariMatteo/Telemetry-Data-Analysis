from __future__ import annotations

from dataclasses import dataclass, field
import re
import numpy as np


# Mapping of canonical telemetry concepts -> (category, regex patterns)
CANONICAL_RULES: list[tuple[str, str, list[str]]] = [
    ("lat", "GPS", [r"^lat$", r"latitude", r"gps[_\s-]*lat"]),
    ("lon", "GPS", [r"^lon$", r"^long$", r"longitude", r"gps[_\s-]*lon", r"gps[_\s-]*long"]),
    ("speed", "Driver", [r"^speed$", r"veh.*speed", r"ground.*speed", r"gps.*speed", r"^velocity$", r"^v_car$"]),
    ("throttle", "Driver", [r"throttle", r"accel.*pos", r"^tps$", r"^aps$", r"pedal.*pos", r"^gas$"]),
    ("brake_temp", "Brakes", [r"brake.*temp", r"disc.*temp"]),
    ("brake", "Brakes", [r"brake.*press", r"^brake$", r"^p_brake", r"brk.*pos", r"brk.*press"]),
    ("steer", "Driver", [r"steer", r"str.*ang", r"handwheel"]),
    ("rpm", "Engine", [r"^rpm$", r"eng.*speed", r"engine.*rpm", r"^nmot$"]),
    ("gear", "Driver", [r"^gear$", r"gear.*pos"]),
    ("lat_g", "Chassis", [r"\blat[_\s-]*g\b", r"acc.*lat", r"^ay$", r"\bg[_\s-]*lat\b", r"lateral.*acc"]),
    ("lon_g", "Chassis", [r"\blon[_\s-]*g\b", r"\blong[_\s-]*g\b", r"acc.*lon", r"^ax$", r"\bg[_\s-]*lon\b", r"inline.*acc"]),
    ("vert_g", "Chassis", [r"\bvert[_\s-]*g\b", r"acc.*vert", r"^az$"]),
    ("yaw_rate", "Chassis", [r"yaw.*rate", r"gyro.*z", r"yaw.*vel"]),
    ("susp_fl", "Chassis", [r"susp.*fl", r"susp.*lf", r"damper.*fl", r"pot.*fl", r"ride.*fl"]),
    ("susp_fr", "Chassis", [r"susp.*fr", r"susp.*rf", r"damper.*fr", r"pot.*fr", r"ride.*fr"]),
    ("susp_rl", "Chassis", [r"susp.*rl", r"susp.*lr", r"damper.*rl", r"pot.*rl", r"ride.*rl"]),
    ("susp_rr", "Chassis", [r"susp.*rr", r"damper.*rr", r"pot.*rr", r"ride.*rr"]),
    ("coolant_temp", "Engine", [r"water.*temp", r"coolant.*temp", r"^ect$", r"t_water"]),
    ("oil_temp", "Engine", [r"oil.*temp", r"^eot$", r"t_oil"]),
    ("oil_press", "Engine", [r"oil.*press", r"^eop$", r"p_oil"]),
    ("battery_v", "Engine", [r"batt", r"volt", r"v_bat"]),
    ("lap", "Timing", [r"^lap$", r"lap.*num", r"lap.*count"]),
    ("beacon", "Timing", [r"beacon", r"lap.*trigger"]),
]


_AUXILIARY_ECU_RE = re.compile(
    r"\b(limit|target|aim|warning|diagnostic|error|fault|cut|trim|compensation|lamp|switch|enable|mode|cruise|launch|ratio|closest|ticks)\b"
)


def infer_channel_taxonomy(name: str, unit: str = "") -> tuple[str | None, str]:
    """Infer (canonical_id, category) from raw sensor channel name and unit."""
    cleaned = name.strip().lower()
    is_aux = bool(_AUXILIARY_ECU_RE.search(cleaned))
    for canonical_id, category, patterns in CANONICAL_RULES:
        for pat in patterns:
            if re.search(pat, cleaned):
                return (None if is_aux else canonical_id), category

    u = unit.strip().lower()
    if u in ("km/h", "kph", "mph", "knots"):
        return None, "Driver"
    if u in ("c", "°c", "degc", "f"):
        return None, "Engine"
    if u in ("bar", "psi", "kpa"):
        return None, "Brakes"
    if u in ("mm",):
        return None, "Chassis"
    return None, "General"


def sanitize_identifier(name: str) -> str:
    """Turn a raw channel name into a valid Python variable identifier for formulas."""
    ident = re.sub(r"[^0-9a-zA-Z_]", "_", name.strip())
    if not ident or ident[0].isdigit():
        ident = f"ch_{ident}"
    return ident


@dataclass
class Channel:
    name: str
    unit: str
    time: np.ndarray
    values: np.ndarray
    sample_rate_hz: float = 0.0
    category: str = "General"
    canonical_id: str | None = None
    is_math: bool = False
    formula: str | None = None

    def __post_init__(self) -> None:
        self.time = np.asarray(self.time, dtype=np.float64)
        self.values = np.asarray(self.values, dtype=np.float64)
        if self.time.size > 1 and self.sample_rate_hz <= 0.0:
            dt = float(np.median(np.diff(self.time)))
            if dt > 1e-9:
                self.sample_rate_hz = round(1.0 / dt, 2)
        if self.canonical_id is None and self.category == "General" and not self.is_math:
            cid, cat = infer_channel_taxonomy(self.name, self.unit)
            self.canonical_id = cid
            self.category = cat

    def sample_at(self, t_query: np.ndarray | float) -> np.ndarray:
        """Linearly interpolate channel values onto t_query."""
        if self.time.size == 0:
            return np.zeros_like(np.asarray(t_query, dtype=np.float64))
        return np.interp(t_query, self.time, self.values)

    def values_as_mps(self) -> np.ndarray:
        """Convert speed values to meters per second based on unit."""
        u = self.unit.strip().lower()
        if u in ("km/h", "kph", "kmh", ""):
            return self.values / 3.6
        if u in ("mph",):
            return self.values * 0.44704
        if u in ("knots", "kt", "kts"):
            return self.values * 0.514444
        if u in ("m/s", "mps"):
            return self.values.copy()
        return self.values / 3.6


@dataclass
class Lap:
    number: int
    start_time: float
    end_time: float
    distance_m: float = 0.0
    max_speed: float = 0.0
    is_valid: bool = True
    label: str = ""

    @property
    def lap_time(self) -> float:
        return max(0.0, self.end_time - self.start_time)

    def format_lap_time(self) -> str:
        total = self.lap_time
        minutes = int(total // 60)
        seconds = total - minutes * 60
        return f"{minutes}:{seconds:06.3f}"


@dataclass
class SessionMetadata:
    source_path: str = ""
    source_format: str = "Memory"
    driver: str = "Driver"
    vehicle: str = "Race Car"
    venue: str = "Circuit"
    session_date: str = ""
    comment: str = ""
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class TelemetrySession:
    metadata: SessionMetadata = field(default_factory=SessionMetadata)
    channels: dict[str, Channel] = field(default_factory=dict)
    laps: list[Lap] = field(default_factory=list)
    reference_lap_number: int | None = None
    cumulative_distance_time: np.ndarray = field(default_factory=lambda: np.array([], dtype=np.float64))
    cumulative_distance_m: np.ndarray = field(default_factory=lambda: np.array([], dtype=np.float64))

    def add_channel(self, channel: Channel) -> None:
        self.channels[channel.name] = channel

    def find_channel_by_canonical(self, canonical_id: str) -> Channel | None:
        matches = [ch for ch in self.channels.values() if ch.canonical_id == canonical_id]
        if not matches:
            return None
        if len(matches) == 1:
            return matches[0]
        # Prefer channels with dynamic signal variation and shorter/primary names
        non_const = [ch for ch in matches if ch.values.size > 1 and float(np.ptp(ch.values)) > 1e-6]
        pool = non_const if non_const else matches
        return min(pool, key=lambda c: (len(c.name), -c.sample_rate_hz))

    @property
    def duration_s(self) -> float:
        if not self.channels:
            return 0.0
        t_min = min(float(ch.time[0]) for ch in self.channels.values() if ch.time.size > 0)
        t_max = max(float(ch.time[-1]) for ch in self.channels.values() if ch.time.size > 0)
        return max(0.0, t_max - t_min)

    def distance_at_time(self, t_query: np.ndarray | float) -> np.ndarray:
        if self.cumulative_distance_time.size == 0:
            return np.asarray(t_query, dtype=np.float64) * 0.0
        return np.interp(t_query, self.cumulative_distance_time, self.cumulative_distance_m)

    def time_at_lap_distance(self, lap: Lap, d_rel_m: np.ndarray | float) -> np.ndarray:
        """Convert relative distance inside a lap (0..lap.distance_m) to session timestamp."""
        if self.cumulative_distance_time.size == 0:
            return np.full_like(np.asarray(d_rel_m, dtype=np.float64), lap.start_time)
        d0 = float(self.distance_at_time(lap.start_time))
        d_target = d0 + np.asarray(d_rel_m, dtype=np.float64)
        mask = (self.cumulative_distance_time >= lap.start_time) & (self.cumulative_distance_time <= lap.end_time)
        if np.count_nonzero(mask) < 2:
            return np.interp(d_target, self.cumulative_distance_m, self.cumulative_distance_time)
        return np.interp(
            d_target,
            self.cumulative_distance_m[mask],
            self.cumulative_distance_time[mask],
        )

    def get_lap(self, lap_number: int) -> Lap | None:
        for lap in self.laps:
            if lap.number == lap_number:
                return lap
        return None

    def get_best_lap(self) -> Lap | None:
        valid_laps = [lap for lap in self.laps if lap.is_valid and lap.lap_time > 1.0]
        candidates = valid_laps if valid_laps else [lap for lap in self.laps if lap.lap_time > 0.1]
        if not candidates:
            return None
        return min(candidates, key=lambda l: l.lap_time)

    def get_lap_channel_series(
        self,
        lap_number: int,
        channel_name: str,
        x_mode: str = "distance",
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return (x_values, y_values) for a specific lap and channel.

        x_mode: 'distance' (meters from lap start) or 'time' (seconds from lap start).
        """
        lap = self.get_lap(lap_number)
        ch = self.channels.get(channel_name)
        if lap is None or ch is None or ch.time.size == 0:
            return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

        i0 = int(np.searchsorted(ch.time, lap.start_time, side="left"))
        i1 = int(np.searchsorted(ch.time, lap.end_time, side="right"))
        t_slice = ch.time[i0:i1]
        v_slice = ch.values[i0:i1]

        # Prepend/append exact boundary values for clean lap alignment
        t_parts = []
        v_parts = []
        if t_slice.size == 0 or t_slice[0] > lap.start_time + 1e-6:
            t_parts.append(np.array([lap.start_time], dtype=np.float64))
            v_parts.append(np.array([float(ch.sample_at(lap.start_time))], dtype=np.float64))
        if t_slice.size > 0:
            t_parts.append(t_slice)
            v_parts.append(v_slice)
        if t_slice.size == 0 or t_slice[-1] < lap.end_time - 1e-6:
            t_parts.append(np.array([lap.end_time], dtype=np.float64))
            v_parts.append(np.array([float(ch.sample_at(lap.end_time))], dtype=np.float64))

        t_lap = np.concatenate(t_parts)
        y_lap = np.concatenate(v_parts)

        if x_mode == "distance" and self.cumulative_distance_time.size > 1:
            d0 = float(self.distance_at_time(lap.start_time))
            x_lap = self.distance_at_time(t_lap) - d0
        else:
            x_lap = t_lap - lap.start_time

        return x_lap, y_lap
