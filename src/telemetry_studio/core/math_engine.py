from __future__ import annotations

import ast
import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.signal import butter, sosfiltfilt

from telemetry_studio.core.models import Channel, TelemetrySession, sanitize_identifier


PRESET_MATH_CHANNELS: list[tuple[str, str, str, str]] = [
    (
        "G_Combined",
        "g",
        "sqrt(Lat_G**2 + Lon_G**2)",
        "Accelerazione totale combinata nel piano orizzontale (Grip utilizzato)",
    ),
    (
        "Damper_Vel_FL",
        "mm/s",
        "derivative(lowpass(Susp_FL, 20))",
        "Velocità escursione ammortizzatore anteriore sinistro filtrata a 20 Hz",
    ),
    (
        "Damper_Vel_FR",
        "mm/s",
        "derivative(lowpass(Susp_FR, 20))",
        "Velocità escursione ammortizzatore anteriore destro filtrata a 20 Hz",
    ),
    (
        "Front_Roll_mm",
        "mm",
        "Susp_FL - Susp_FR",
        "Differenza compressione anteriore SX-DX (indicatore rollio anteriore)",
    ),
    (
        "Pitch_Rake_mm",
        "mm",
        "0.5 * (Susp_RL + Susp_RR) - 0.5 * (Susp_FL + Susp_FR)",
        "Variazione assetto longitudinale / rake dinamico (Posteriore - Anteriore)",
    ),
]


_ALLOWED_AST_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Call,
    ast.Name,
    ast.Constant,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.Mod,
    ast.USub,
    ast.UAdd,
    ast.Compare,
    ast.Gt,
    ast.GtE,
    ast.Lt,
    ast.LtE,
    ast.Eq,
    ast.NotEq,
    ast.Load,
)


def _validate_formula_ast(formula: str) -> ast.AST:
    tree = ast.parse(formula, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_AST_NODES):
            raise ValueError(f"Costrutto non consentito nella formula: {type(node).__name__}")
    return tree


def evaluate_math_channel(
    session: TelemetrySession,
    name: str,
    unit: str,
    formula: str,
    target_rate_hz: float | None = None,
) -> Channel:
    """Evaluate a vectorized math formula over session channels and return a new Channel."""
    if not session.channels:
        raise ValueError("Nessun canale presente nella sessione.")

    tree = _validate_formula_ast(formula)

    # Determine common master time grid
    t_min = min(float(c.time[0]) for c in session.channels.values() if c.time.size > 0)
    t_max = max(float(c.time[-1]) for c in session.channels.values() if c.time.size > 0)
    if target_rate_hz is None:
        max_rate = max((c.sample_rate_hz for c in session.channels.values()), default=100.0)
        target_rate_hz = float(np.clip(max_rate, 20.0, 500.0))

    n_samples = max(2, int(round((t_max - t_min) * target_rate_hz)) + 1)
    t_grid = np.linspace(t_min, t_max, n_samples, dtype=np.float64)
    fs = float(target_rate_hz)

    def _lowpass(sig: np.ndarray, cutoff_hz: float) -> np.ndarray:
        arr = np.asarray(sig, dtype=np.float64)
        nyq = 0.5 * fs
        wn = float(np.clip(cutoff_hz / max(nyq, 1e-3), 0.005, 0.98))
        if arr.size < 18:
            return arr
        sos = butter(4, wn, btype="low", output="sos")
        return sosfiltfilt(sos, arr)

    def _derivative(sig: np.ndarray) -> np.ndarray:
        arr = np.asarray(sig, dtype=np.float64)
        return np.gradient(arr, t_grid)

    def _integral(sig: np.ndarray) -> np.ndarray:
        arr = np.asarray(sig, dtype=np.float64)
        return cumulative_trapezoid(arr, t_grid, initial=0.0)

    def _moving_avg(sig: np.ndarray, window: int = 10) -> np.ndarray:
        arr = np.asarray(sig, dtype=np.float64)
        w = max(1, int(window))
        kernel = np.ones(w, dtype=np.float64) / w
        return np.convolve(arr, kernel, mode="same")

    def _ch_lookup(raw_name: str) -> np.ndarray:
        if raw_name not in session.channels:
            raise KeyError(f"Canale '{raw_name}' non trovato.")
        return session.channels[raw_name].sample_at(t_grid)

    env: dict[str, object] = {
        "sqrt": np.sqrt,
        "abs": np.abs,
        "sin": np.sin,
        "cos": np.cos,
        "tan": np.tan,
        "atan2": np.arctan2,
        "deg2rad": np.deg2rad,
        "rad2deg": np.rad2deg,
        "clip": np.clip,
        "minimum": np.minimum,
        "maximum": np.maximum,
        "where": np.where,
        "lowpass": _lowpass,
        "derivative": _derivative,
        "integral": _integral,
        "moving_avg": _moving_avg,
        "ch": _ch_lookup,
        "TIME": t_grid,
    }

    # Add sanitized identifiers + canonical aliases
    for ch_name, ch_obj in session.channels.items():
        sampled = ch_obj.sample_at(t_grid)
        env[sanitize_identifier(ch_name)] = sampled
        if ch_obj.canonical_id and ch_obj.canonical_id not in env:
            env[ch_obj.canonical_id] = sampled

    compiled = compile(tree, "<math_channel>", "eval")
    result = eval(compiled, {"__builtins__": {}}, env)  # noqa: S307 - AST restricted above
    values = np.asarray(result, dtype=np.float64)
    if values.ndim == 0:
        values = np.full_like(t_grid, float(values))
    values = np.nan_to_num(values, nan=0.0, posinf=0.0, neginf=0.0)

    return Channel(
        name=name.strip(),
        unit=unit.strip(),
        time=t_grid,
        values=values,
        sample_rate_hz=fs,
        category="Math",
        is_math=True,
        formula=formula.strip(),
    )


def reconstruct_track_xy(
    session: TelemetrySession,
    lap_number: int | None = None,
    num_points: int = 900,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (t_grid, x_meters, y_meters) for track visualization.

    Uses GPS ENU projection when available; falls back to inertial dead-reckoning
    (Speed + Yaw Rate / Lateral G) with linear loop-closure drift removal.
    """
    lap = session.get_lap(lap_number) if lap_number is not None else session.get_best_lap()
    if lap is None and session.laps:
        lap = session.laps[0]
    if lap is None:
        return np.array([]), np.array([]), np.array([])

    t_grid = np.linspace(lap.start_time, lap.end_time, num_points, dtype=np.float64)

    lat_ch = session.find_channel_by_canonical("lat")
    lon_ch = session.find_channel_by_canonical("lon")
    if lat_ch is not None and lon_ch is not None and lat_ch.time.size >= 10:
        lat = lat_ch.sample_at(t_grid)
        lon = lon_ch.sample_at(t_grid)
        if np.ptp(lat) > 1e-5 and np.ptp(lon) > 1e-5:
            lat0 = float(np.mean(lat))
            lon0 = float(np.mean(lon))
            r_earth = 6371000.0
            x = np.deg2rad(lon - lon0) * r_earth * np.cos(np.deg2rad(lat0))
            y = np.deg2rad(lat - lat0) * r_earth
            return t_grid, x, y

    # Inertial dead-reckoning fallback
    speed_ch = session.find_channel_by_canonical("speed")
    yaw_ch = session.find_channel_by_canonical("yaw_rate")
    lat_g_ch = session.find_channel_by_canonical("lat_g")
    if speed_ch is None:
        return np.array([]), np.array([]), np.array([])

    v_raw = speed_ch.sample_at(t_grid)
    u = speed_ch.unit.strip().lower()
    v_mps = v_raw if u in ("m/s", "mps") else v_raw / 3.6

    if yaw_ch is not None:
        yaw_vals = yaw_ch.sample_at(t_grid)
        yu = yaw_ch.unit.strip().lower()
        omega = yaw_vals if "rad" in yu else np.deg2rad(yaw_vals)
    elif lat_g_ch is not None:
        ay = lat_g_ch.sample_at(t_grid) * 9.80665
        omega = ay / np.maximum(v_mps, 3.0)
    else:
        return np.array([]), np.array([]), np.array([])

    heading = cumulative_trapezoid(omega, t_grid, initial=0.0)
    # Close angular loop if flying lap
    if lap.is_valid:
        alpha = (t_grid - t_grid[0]) / max(1e-6, t_grid[-1] - t_grid[0])
        heading_err = (heading[-1] - heading[0]) - 2.0 * np.pi * np.round((heading[-1] - heading[0]) / (2.0 * np.pi))
        heading = heading - alpha * heading_err

    x = cumulative_trapezoid(v_mps * np.cos(heading), t_grid, initial=0.0)
    y = cumulative_trapezoid(v_mps * np.sin(heading), t_grid, initial=0.0)
    if lap.is_valid:
        alpha = (t_grid - t_grid[0]) / max(1e-6, t_grid[-1] - t_grid[0])
        x = x - alpha * (x[-1] - x[0])
        y = y - alpha * (y[-1] - y[0])

    return t_grid, x, y
