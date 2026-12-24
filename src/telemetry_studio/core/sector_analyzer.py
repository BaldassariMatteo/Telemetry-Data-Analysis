from __future__ import annotations

from dataclasses import dataclass, field
import numpy as np
from scipy.ndimage import gaussian_filter1d

from telemetry_studio.core.math_engine import reconstruct_track_xy
from telemetry_studio.core.models import Lap, TelemetrySession


def format_time_mmss(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    minutes = int(sec // 60)
    rem = sec - minutes * 60.0
    if minutes > 0:
        return f"{minutes}:{rem:06.3f}"
    return f"{rem:.3f}s"


@dataclass
class TrackSector:
    index: int
    name: str
    kind: str  # "corner" | "straight" | "custom"
    start_dist_m: float
    end_dist_m: float

    @property
    def length_m(self) -> float:
        return max(0.0, self.end_dist_m - self.start_dist_m)


@dataclass
class SectorAnalysisResult:
    mode: str  # "corners_straights" | "custom"
    reference_distance_m: float
    sectors: list[TrackSector] = field(default_factory=list)
    lap_sector_times: dict[int, list[float]] = field(default_factory=dict)
    best_sector_times: list[float] = field(default_factory=list)
    best_sector_laps: list[int] = field(default_factory=list)
    theoretical_best_time: float = 0.0
    actual_best_time: float | None = None
    actual_best_lap_number: int | None = None

    @property
    def potential_gain_s(self) -> float:
        if self.actual_best_time is None or self.theoretical_best_time <= 0.0:
            return 0.0
        return max(0.0, self.actual_best_time - self.theoretical_best_time)


def _fill_short_runs(mask: np.ndarray, target_val: bool, min_len_samples: int) -> np.ndarray:
    """Flip contiguous runs of `target_val` shorter than `min_len_samples`."""
    out = mask.copy()
    n = out.size
    if n == 0 or min_len_samples <= 1:
        return out
    i = 0
    while i < n:
        if bool(out[i]) == target_val:
            j = i + 1
            while j < n and bool(out[j]) == target_val:
                j += 1
            # Do not flip boundary segments touching start/finish unless interior
            if (j - i) < min_len_samples and not (i == 0 and j == n):
                out[i:j] = not target_val
            i = j
        else:
            i += 1
    return out


def detect_corners_and_straights(
    session: TelemetrySession,
    ref_lap_number: int | None = None,
    step_m: float = 2.0,
) -> list[TrackSector]:
    """Automatically segment the circuit into Braking+Corner (C1, C2...) and Straight (R1, R2...) sectors."""
    ref_lap: Lap | None = (
        session.get_lap(ref_lap_number) if ref_lap_number is not None else session.get_best_lap()
    )
    if ref_lap is None and session.laps:
        ref_lap = session.laps[0]
    if ref_lap is None or ref_lap.distance_m <= 20.0:
        dist = ref_lap.distance_m if ref_lap is not None else 100.0
        return [TrackSector(1, "R1", "straight", 0.0, max(1.0, dist))]

    total_dist = float(ref_lap.distance_m)
    n_pts = max(50, int(round(total_dist / step_m)) + 1)
    d_grid = np.linspace(0.0, total_dist, n_pts, dtype=np.float64)
    ds = float(d_grid[1] - d_grid[0])
    t_grid = session.time_at_lap_distance(ref_lap, d_grid)

    # 1. Lateral acceleration magnitude |ay_g|
    lat_g_ch = session.find_channel_by_canonical("lat_g")
    speed_ch = session.find_channel_by_canonical("speed")
    yaw_ch = session.find_channel_by_canonical("yaw_rate")

    if speed_ch is not None:
        v_raw = speed_ch.sample_at(t_grid)
        v_mps = v_raw if speed_ch.unit.strip().lower() in ("m/s", "mps") else v_raw / 3.6
    else:
        v_mps = np.full_like(d_grid, 35.0)

    if lat_g_ch is not None:
        ay_g = np.abs(lat_g_ch.sample_at(t_grid))
    elif yaw_ch is not None:
        yr = yaw_ch.sample_at(t_grid)
        omega = yr if "rad" in yaw_ch.unit.lower() else np.deg2rad(yr)
        ay_g = np.abs(omega * v_mps) / 9.80665
    else:
        # Derive curvature from reconstructed XY map
        t_xy, x_m, y_m = reconstruct_track_xy(session, ref_lap.number, num_points=min(1200, n_pts))
        if t_xy.size > 10:
            x_d = np.interp(t_grid, t_xy, x_m)
            y_d = np.interp(t_grid, t_xy, y_m)
            xp = np.gradient(x_d, ds)
            yp = np.gradient(y_d, ds)
            xpp = np.gradient(xp, ds)
            ypp = np.gradient(yp, ds)
            kappa = np.abs(xp * ypp - yp * xpp) / np.maximum((xp**2 + yp**2) ** 1.5, 1e-6)
            ay_g = (v_mps**2) * kappa / 9.80665
        else:
            ay_g = np.zeros_like(d_grid)

    sigma_samples = max(2.0, 10.0 / ds)
    ay_smooth = gaussian_filter1d(ay_g, sigma=sigma_samples)

    # Adaptive lateral G threshold so both street/cup cars and high-downforce cars segment cleanly
    p95_lat = float(np.percentile(ay_smooth, 95)) if ay_smooth.size > 0 else 1.0
    lat_thresh = float(np.clip(0.28 * p95_lat, 0.30, 0.58))
    lateral_mask = ay_smooth >= lat_thresh

    # 2. Braking entry mask (captures the heavy braking zone leading directly into a corner)
    brake_ch = session.find_channel_by_canonical("brake")
    lon_g_ch = session.find_channel_by_canonical("lon_g")
    if brake_ch is not None:
        brk_vals = gaussian_filter1d(brake_ch.sample_at(t_grid), sigma=max(1.5, 5.0 / ds))
        b_max = max(float(np.percentile(brk_vals, 98)), 1.0)
        braking_mask = brk_vals >= (0.14 * b_max)
    elif lon_g_ch is not None:
        lg_vals = gaussian_filter1d(lon_g_ch.sample_at(t_grid), sigma=max(1.5, 5.0 / ds))
        braking_mask = lg_vals <= -0.28
    else:
        dv_dt = np.gradient(v_mps, np.maximum(t_grid, 1e-6))
        braking_mask = gaussian_filter1d(dv_dt, sigma=max(1.5, 5.0 / ds)) <= -2.5

    # Combine braking + cornering
    corner_mask = lateral_mask | braking_mask

    # Morphological cleanup:
    # 1) Bridge short gaps (< 65 m) inside chicanes / double-apex complexes
    corner_mask = _fill_short_runs(corner_mask, target_val=False, min_len_samples=int(round(65.0 / ds)))
    # 2) Remove short corner blips / flat-out kinks (< 55 m)
    corner_mask = _fill_short_runs(corner_mask, target_val=True, min_len_samples=int(round(55.0 / ds)))
    # 3) Re-clean any remaining tiny straight slivers (< 60 m)
    corner_mask = _fill_short_runs(corner_mask, target_val=False, min_len_samples=int(round(60.0 / ds)))

    # Extract contiguous runs into TrackSector objects
    sectors: list[TrackSector] = []
    n_c = 0
    n_r = 0
    i = 0
    while i < n_pts:
        is_c = bool(corner_mask[i])
        j = i + 1
        while j < n_pts and bool(corner_mask[j]) == is_c:
            j += 1
        d0 = float(d_grid[i])
        d1 = float(d_grid[j]) if j < n_pts else total_dist
        if d1 - d0 >= 5.0:
            if is_c:
                n_c += 1
                name = f"C{n_c}"
                kind = "corner"
            else:
                n_r += 1
                name = f"R{n_r}"
                kind = "straight"
            sectors.append(
                TrackSector(
                    index=len(sectors) + 1,
                    name=name,
                    kind=kind,
                    start_dist_m=d0,
                    end_dist_m=d1,
                )
            )
        i = j

    if not sectors:
        return [TrackSector(1, "R1", "straight", 0.0, total_dist)]

    # Ensure exact [0.0 .. total_dist] coverage
    sectors[0].start_dist_m = 0.0
    sectors[-1].end_dist_m = total_dist
    return sectors


def build_custom_sectors(track_length_m: float, split_distances_m: list[float], min_gap_m: float = 20.0) -> list[TrackSector]:
    """Build custom track sectors (S1, S2...) from user-placed split distances along the circuit."""
    total_dist = max(1.0, float(track_length_m))
    valid_splits: list[float] = []
    for raw_d in sorted(split_distances_m):
        d = float(raw_d)
        if d < min_gap_m or d > (total_dist - min_gap_m):
            continue
        if not valid_splits or (d - valid_splits[-1]) >= min_gap_m:
            valid_splits.append(d)

    boundaries = [0.0] + valid_splits + [total_dist]
    sectors: list[TrackSector] = []
    for idx in range(len(boundaries) - 1):
        sectors.append(
            TrackSector(
                index=idx + 1,
                name=f"S{idx + 1}",
                kind="custom",
                start_dist_m=boundaries[idx],
                end_dist_m=boundaries[idx + 1],
            )
        )
    return sectors


def compute_sector_analysis(
    session: TelemetrySession,
    sectors: list[TrackSector],
    mode: str = "corners_straights",
) -> SectorAnalysisResult:
    """Compute per-lap sector split times, best sector records, and Theoretical Best Lap."""
    ref_lap = (
        session.get_lap(session.reference_lap_number)
        if session.reference_lap_number is not None
        else session.get_best_lap()
    )
    if ref_lap is None and session.laps:
        ref_lap = session.laps[0]

    ref_dist = float(ref_lap.distance_m) if ref_lap is not None and ref_lap.distance_m > 0 else 1.0
    res = SectorAnalysisResult(mode=mode, reference_distance_m=ref_dist, sectors=list(sectors))

    if not sectors or not session.laps:
        return res

    # Fractional boundaries [0.0 .. 1.0] ensure exact lap-time additivity across all valid laps
    frac_bounds = [0.0] + [min(1.0, max(0.0, s.end_dist_m / ref_dist)) for s in sectors]
    frac_bounds[-1] = 1.0

    for lap in session.laps:
        if lap.distance_m <= 1.0 or session.cumulative_distance_time.size < 2:
            splits = [lap.lap_time * (frac_bounds[k + 1] - frac_bounds[k]) for k in range(len(sectors))]
        elif not lap.is_valid and lap.distance_m < 0.75 * ref_dist:
            # Partial out/in lap: measure only sectors actually traversed in absolute meters
            splits = []
            for s in sectors:
                if lap.distance_m >= s.end_dist_m:
                    t0_s = float(session.time_at_lap_distance(lap, s.start_dist_m))
                    t1_s = float(session.time_at_lap_distance(lap, s.end_dist_m))
                    splits.append(max(0.0, t1_s - t0_s))
                else:
                    splits.append(-1.0)
        else:
            d_targets = np.asarray(frac_bounds, dtype=np.float64) * lap.distance_m
            t_bounds = session.time_at_lap_distance(lap, d_targets)
            t_bounds[0] = lap.start_time
            t_bounds[-1] = lap.end_time
            splits = [max(0.0, float(t_bounds[k + 1] - t_bounds[k])) for k in range(len(sectors))]
        res.lap_sector_times[lap.number] = splits

    valid_laps = [l for l in session.laps if l.is_valid and l.number in res.lap_sector_times]
    candidate_laps = valid_laps if valid_laps else [l for l in session.laps if l.number in res.lap_sector_times]

    if not candidate_laps:
        return res

    best_times: list[float] = []
    best_laps: list[int] = []
    for s_idx in range(len(sectors)):
        best_lap_obj = min(
            candidate_laps,
            key=lambda l: res.lap_sector_times[l.number][s_idx],
        )
        best_times.append(res.lap_sector_times[best_lap_obj.number][s_idx])
        best_laps.append(best_lap_obj.number)

    res.best_sector_times = best_times
    res.best_sector_laps = best_laps
    res.theoretical_best_time = float(sum(best_times))

    best_overall = session.get_best_lap()
    if best_overall is not None:
        res.actual_best_time = best_overall.lap_time
        res.actual_best_lap_number = best_overall.number

    return res
