from __future__ import annotations

from dataclasses import dataclass
import re
import numpy as np

from telemetry_studio.core.models import Channel, TelemetrySession


_ESSENTIAL_NAME_RE = re.compile(
    r"(temp|oil|water|coolant|press|volt|batt|fuel|boost|manifold|lambda|"
    r"engine speed|^rpm$|vehicle speed|gps speed|^speed$|throttle|pedal|"
    r"brake|gear|steer|lateral acc|longitudinal acc|lat_g|lon_g|yaw|"
    r"susp|damper|ride|torque)",
    re.IGNORECASE,
)

_NON_ESSENTIAL_NOISE_RE = re.compile(
    r"\b(limit|target|aim|state|warning|diagnostic|error|fault|enable|mode|switch|lamp|closest|ticks|count)\b",
    re.IGNORECASE,
)


@dataclass
class ChannelStatRow:
    name: str
    unit: str
    category: str
    canonical_id: str | None
    is_essential: bool
    min_val: float
    mean_val: float
    max_val: float
    time_at_min: float
    time_at_max: float
    lap_at_max: int | None
    dist_at_max_m: float

    @property
    def span_val(self) -> float:
        return self.max_val - self.min_val


def is_essential_channel(ch: Channel) -> bool:
    """Return True if channel is a primary performance, chassis, or engine-health parameter."""
    if ch.is_math:
        return True
    if ch.canonical_id in {"lap", "beacon", "lat", "lon"}:
        return False
    if _NON_ESSENTIAL_NOISE_RE.search(ch.name):
        return False
    if ch.canonical_id is not None:
        return True
    return bool(_ESSENTIAL_NAME_RE.search(ch.name))


def compute_channel_statistics(
    session: TelemetrySession,
    lap_numbers: list[int] | None = None,
    only_essential: bool = False,
) -> list[ChannelStatRow]:
    """Compute Min, Mean, Max, and peak location for session channels over chosen lap(s)."""
    if not session.channels:
        return []

    # Build list of (t_start, t_end) intervals
    intervals: list[tuple[float, float]] = []
    if lap_numbers is not None:
        for ln in lap_numbers:
            lap = session.get_lap(ln)
            if lap is not None and lap.end_time > lap.start_time:
                intervals.append((lap.start_time, lap.end_time))
        if not intervals:
            return []

    all_rows: list[ChannelStatRow] = []
    for ch in session.channels.values():
        if ch.time.size == 0 or ch.values.size == 0:
            continue

        ess = is_essential_channel(ch)

        if not intervals:
            t_sub = ch.time
            v_sub = ch.values
        else:
            t_parts: list[np.ndarray] = []
            v_parts: list[np.ndarray] = []
            for t0, t1 in intervals:
                i0 = int(np.searchsorted(ch.time, t0, side="left"))
                i1 = int(np.searchsorted(ch.time, t1, side="right"))
                if i1 > i0:
                    t_parts.append(ch.time[i0:i1])
                    v_parts.append(ch.values[i0:i1])
                else:
                    t_mid = 0.5 * (t0 + t1)
                    t_parts.append(np.array([t_mid], dtype=np.float64))
                    v_parts.append(np.array([float(ch.sample_at(t_mid))], dtype=np.float64))
            t_sub = np.concatenate(t_parts)
            v_sub = np.concatenate(v_parts)

        if v_sub.size == 0:
            continue

        idx_min = int(np.argmin(v_sub))
        idx_max = int(np.argmax(v_sub))
        vmin = float(v_sub[idx_min])
        vmax = float(v_sub[idx_max])
        vmean = float(np.mean(v_sub))
        t_min = float(t_sub[idx_min])
        t_max = float(t_sub[idx_max])

        # Identify which lap and relative lap distance (m) correspond to t_max
        lap_max_num: int | None = None
        dist_max_m = 0.0
        for lap in session.laps:
            if lap.start_time - 1e-6 <= t_max <= lap.end_time + 1e-6:
                lap_max_num = lap.number
                d0 = float(session.distance_at_time(lap.start_time))
                dist_max_m = max(0.0, float(session.distance_at_time(t_max)) - d0)
                break

        all_rows.append(
            ChannelStatRow(
                name=ch.name,
                unit=ch.unit,
                category=ch.category,
                canonical_id=ch.canonical_id,
                is_essential=ess,
                min_val=vmin,
                mean_val=vmean,
                max_val=vmax,
                time_at_min=t_min,
                time_at_max=t_max,
                lap_at_max=lap_max_num,
                dist_at_max_m=dist_max_m,
            )
        )

    if only_essential:
        essential_rows = [r for r in all_rows if r.is_essential]
        # Fallback to all channels if a custom minimalistic file has very few channels
        return essential_rows if len(essential_rows) >= 3 else all_rows

    return all_rows
