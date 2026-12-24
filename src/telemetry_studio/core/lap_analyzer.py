from __future__ import annotations

import numpy as np
from scipy.integrate import cumulative_trapezoid

from telemetry_studio.core.models import Lap, TelemetrySession


def compute_cumulative_distance(session: TelemetrySession) -> None:
    """Integrate vehicle speed (or GPS segments) to build session-wide cumulative distance (m)."""
    speed_ch = session.find_channel_by_canonical("speed")
    if speed_ch is not None and speed_ch.time.size >= 2:
        t = speed_ch.time
        v_mps = np.clip(speed_ch.values_as_mps(), 0.0, 200.0)
        dist = cumulative_trapezoid(v_mps, t, initial=0.0)
        session.cumulative_distance_time = t.copy()
        session.cumulative_distance_m = dist.astype(np.float64)
        return

    lat_ch = session.find_channel_by_canonical("lat")
    lon_ch = session.find_channel_by_canonical("lon")
    if lat_ch is not None and lon_ch is not None and lat_ch.time.size >= 2:
        t = lat_ch.time
        lat_rad = np.deg2rad(lat_ch.values)
        lon_rad = np.deg2rad(lon_ch.sample_at(t))
        r_earth = 6371000.0
        dlat = np.diff(lat_rad)
        dlon = np.diff(lon_rad) * np.cos(0.5 * (lat_rad[:-1] + lat_rad[1:]))
        seg = r_earth * np.hypot(dlat, dlon)
        dist = np.concatenate(([0.0], np.cumsum(seg)))
        session.cumulative_distance_time = t.copy()
        session.cumulative_distance_m = dist.astype(np.float64)
        return

    # Fallback: synthetic 1 m/s time proxy if neither speed nor GPS exists
    any_ch = next((c for c in session.channels.values() if c.time.size >= 2), None)
    if any_ch is not None:
        session.cumulative_distance_time = any_ch.time.copy()
        session.cumulative_distance_m = (any_ch.time - any_ch.time[0]).astype(np.float64)


def _detect_gps_gate_beacons(session: TelemetrySession, min_lap_time_s: float = 20.0) -> list[float]:
    """Detect virtual Start/Finish line crossings from GPS trajectory."""
    lat_ch = session.find_channel_by_canonical("lat")
    lon_ch = session.find_channel_by_canonical("lon")
    if lat_ch is None or lon_ch is None or lat_ch.time.size < 100:
        return []

    t = lat_ch.time
    lat = lat_ch.values
    lon = lon_ch.sample_at(t)

    # Project to local ENU meters relative to first valid coordinate
    lat0 = float(np.nanmedian(lat))
    lon0 = float(np.nanmedian(lon))
    r_earth = 6371000.0
    x = np.deg2rad(lon - lon0) * r_earth * np.cos(np.deg2rad(lat0))
    y = np.deg2rad(lat - lat0) * r_earth

    # Pick a moving point near the start as virtual start/finish gate
    dx = np.gradient(x, t)
    dy = np.gradient(y, t)
    speed = np.hypot(dx, dy)
    moving_indices = np.where(speed > 8.0)[0]
    if moving_indices.size < 20:
        return []

    gate_idx = int(moving_indices[min(15, moving_indices.size - 1)])
    gx, gy = x[gate_idx], y[gate_idx]
    heading_norm = max(1e-6, float(np.hypot(dx[gate_idx], dy[gate_idx])))
    tx, ty = dx[gate_idx] / heading_norm, dy[gate_idx] / heading_norm  # Track tangent
    nx, ny = -ty, tx  # Track normal (gate line direction)

    # Signed longitudinal offset from gate plane & lateral distance from gate center
    s_along = (x - gx) * tx + (y - gy) * ty
    s_lat = (x - gx) * nx + (y - gy) * ny

    gate_half_width_m = 35.0
    crossings: list[float] = []
    last_cross_t = -1e9

    # Detect transitions of s_along from < 0 to >= 0 while within gate width and moving forward
    cross_idx = np.where((s_along[:-1] < 0.0) & (s_along[1:] >= 0.0))[0]
    for i in cross_idx:
        if abs(s_lat[i]) > gate_half_width_m:
            continue
        seg_dot = (x[i + 1] - x[i]) * tx + (y[i + 1] - y[i]) * ty
        if seg_dot <= 0.0:
            continue
        denom = s_along[i + 1] - s_along[i]
        alpha = float(-s_along[i] / denom) if abs(denom) > 1e-12 else 0.0
        t_cross = float(t[i] + alpha * (t[i + 1] - t[i]))
        if t_cross - last_cross_t >= min_lap_time_s:
            crossings.append(t_cross)
            last_cross_t = t_cross

    return crossings


def detect_and_populate_laps(
    session: TelemetrySession,
    explicit_beacons: list[float] | None = None,
    min_lap_time_s: float = 12.0,
) -> None:
    """Populate session.laps and compute distance, max speed, validity, and reference lap."""
    compute_cumulative_distance(session)
    if not session.channels:
        session.laps = []
        return

    t_start_all = min(float(c.time[0]) for c in session.channels.values() if c.time.size > 0)
    t_end_all = max(float(c.time[-1]) for c in session.channels.values() if c.time.size > 0)
    if t_end_all <= t_start_all:
        session.laps = []
        return

    beacons: list[float] = []
    if explicit_beacons:
        beacons = sorted(t for t in explicit_beacons if t_start_all <= t <= t_end_all)

    # Try lap counter channel if no explicit beacons
    if not beacons:
        lap_ch = session.find_channel_by_canonical("lap")
        if lap_ch is not None and lap_ch.time.size >= 2:
            rounded = np.round(lap_ch.values).astype(int)
            changes = np.where(np.diff(rounded) != 0)[0]
            beacons = [float(lap_ch.time[i + 1]) for i in changes]

    # Try beacon pulse channel
    if not beacons:
        b_ch = session.find_channel_by_canonical("beacon")
        if b_ch is not None and b_ch.time.size >= 2:
            thresh = 0.5 * (float(np.nanmax(b_ch.values)) + float(np.nanmin(b_ch.values)))
            rising = np.where((b_ch.values[:-1] <= thresh) & (b_ch.values[1:] > thresh))[0]
            for i in rising:
                tc = float(b_ch.time[i + 1])
                if not beacons or tc - beacons[-1] >= min_lap_time_s:
                    beacons.append(tc)

    # Try GPS virtual gate
    if not beacons:
        beacons = _detect_gps_gate_beacons(session, min_lap_time_s=min_lap_time_s)

    # Build boundary timestamps (allowing beacons close to session start/end in single-lap exports)
    boundaries = [t_start_all]
    for b in sorted(beacons):
        if b <= t_start_all + 1e-4 or b >= t_end_all - 1e-4:
            continue
        if len(boundaries) == 1 or (b - boundaries[-1]) >= 3.0:
            boundaries.append(b)
    if t_end_all - boundaries[-1] > 1e-4:
        boundaries.append(t_end_all)

    speed_ch = session.find_channel_by_canonical("speed")
    laps: list[Lap] = []
    for idx in range(len(boundaries) - 1):
        t0, t1 = boundaries[idx], boundaries[idx + 1]
        if t1 - t0 < 1.0:
            continue
        d_m = float(session.distance_at_time(t1) - session.distance_at_time(t0))
        vmax = 0.0
        if speed_ch is not None and speed_ch.time.size > 0:
            s0 = int(np.searchsorted(speed_ch.time, t0, side="left"))
            s1 = int(np.searchsorted(speed_ch.time, t1, side="right"))
            if s1 > s0:
                vmax = float(np.nanmax(speed_ch.values[s0:s1]))
        laps.append(
            Lap(
                number=len(laps) + 1,
                start_time=t0,
                end_time=t1,
                distance_m=max(0.0, d_m),
                max_speed=vmax,
                is_valid=True,
                label=f"Lap {len(laps) + 1}",
            )
        )

    # Mark short incomplete out-laps / in-laps / lead-out stubs as invalid so Best Lap selects a full flying lap
    if len(laps) >= 2:
        ref_dist = (
            float(np.median([l.distance_m for l in laps]))
            if len(laps) >= 3
            else float(max(l.distance_m for l in laps))
        )
        if ref_dist > 100.0:
            for i, lap in enumerate(laps):
                if lap.distance_m < 0.75 * ref_dist or lap.distance_m > 1.30 * ref_dist:
                    lap.is_valid = False
                    if i == 0:
                        lap.label = "Out Lap"
                    elif i == len(laps) - 1:
                        lap.label = "In Lap"

    session.laps = laps
    best = session.get_best_lap()
    session.reference_lap_number = best.number if best is not None else (laps[0].number if laps else None)


def compute_delta_t_series(
    session: TelemetrySession,
    ref_lap_number: int,
    comp_lap_number: int,
    x_mode: str = "distance",
    num_points: int = 800,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute continuous Delta-T = t_comp(d) - t_ref(d) (seconds).

    Negative Delta-T means comp_lap is FASTER than ref_lap; positive means SLOWER.
    """
    ref_lap = session.get_lap(ref_lap_number)
    comp_lap = session.get_lap(comp_lap_number)
    if ref_lap is None or comp_lap is None:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    max_dist = min(ref_lap.distance_m, comp_lap.distance_m)
    if max_dist <= 1.0 or session.cumulative_distance_time.size < 2:
        t_grid = np.linspace(0.0, min(ref_lap.lap_time, comp_lap.lap_time), num_points)
        return t_grid, np.zeros_like(t_grid)

    d_grid = np.linspace(0.0, max_dist, num_points)
    t_ref_abs = session.time_at_lap_distance(ref_lap, d_grid)
    t_comp_abs = session.time_at_lap_distance(comp_lap, d_grid)

    t_ref_rel = t_ref_abs - ref_lap.start_time
    t_comp_rel = t_comp_abs - comp_lap.start_time
    delta_t = t_comp_rel - t_ref_rel

    if x_mode == "time":
        return t_comp_rel, delta_t
    return d_grid, delta_t
