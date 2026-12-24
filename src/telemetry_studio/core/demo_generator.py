from __future__ import annotations

from pathlib import Path
import struct
import numpy as np
from scipy.integrate import cumulative_trapezoid
from scipy.ndimage import gaussian_filter1d

from telemetry_studio.core.lap_analyzer import detect_and_populate_laps
from telemetry_studio.core.models import Channel, SessionMetadata, TelemetrySession


def _build_closed_circuit_profile(n_track: int = 2000) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build a realistic ~5.15 km closed motorsport circuit (s, x, y, curvature)."""
    theta = np.linspace(0.0, 2.0 * np.pi, n_track, endpoint=False)
    # Multi-harmonic closed loop giving main straight, chicane, hairpin, fast sweepers
    x_raw = (
        950.0 * np.cos(theta)
        + 280.0 * np.cos(2 * theta + 0.4)
        - 140.0 * np.sin(3 * theta - 0.7)
        + 75.0 * np.cos(5 * theta + 1.1)
    )
    y_raw = (
        540.0 * np.sin(theta)
        + 190.0 * np.sin(2 * theta - 0.3)
        + 115.0 * np.cos(4 * theta + 0.5)
        - 55.0 * np.sin(6 * theta)
    )

    x_s = gaussian_filter1d(x_raw, sigma=18.0, mode="wrap")
    y_s = gaussian_filter1d(y_raw, sigma=18.0, mode="wrap")

    dx = np.roll(x_s, -1) - x_s
    dy = np.roll(y_s, -1) - y_s
    ds = np.hypot(dx, dy)
    s = np.concatenate(([0.0], np.cumsum(ds[:-1])))
    total_len = float(s[-1] + ds[-1])

    # Scale to ~5120 m realistic GP circuit length
    scale = 5120.0 / total_len
    x_s *= scale
    y_s *= scale
    s *= scale
    track_len = 5120.0

    # Curvature kappa(s) = (x' y'' - y' x'') / (x'^2 + y'^2)^(3/2)
    xp = np.gradient(x_s, s)
    yp = np.gradient(y_s, s)
    xpp = np.gradient(xp, s)
    ypp = np.gradient(yp, s)
    denom = np.maximum((xp**2 + yp**2) ** 1.5, 1e-6)
    kappa = (xp * ypp - yp * xpp) / denom
    kappa = gaussian_filter1d(kappa, sigma=12.0, mode="wrap")

    # Append wrap point
    s_closed = np.append(s, track_len)
    x_closed = np.append(x_s, x_s[0])
    y_closed = np.append(y_s, y_s[0])
    k_closed = np.append(kappa, kappa[0])
    return s_closed, x_closed, y_closed, k_closed


def generate_demo_session(rate_hz: float = 100.0) -> TelemetrySession:
    """Generate a realistic 5-lap GT3 motorsport telemetry session at Mugello/Monza-like circuit."""
    rng = np.random.default_rng(42)
    s_ref, x_ref, y_ref, k_ref = _build_closed_circuit_profile()
    track_len = float(s_ref[-1])

    # Per-lap driver performance modifiers:
    # (grip_factor, braking_aggression, top_speed_kmh, mistake_s_center, mistake_penalty, brake_shift_steps)
    lap_specs = [
        (0.91, 0.85, 259.0, 1800.0, 0.09, 10),    # Lap 1: Warm-up lap (early braking)
        (0.972, 0.92, 274.8, 2480.0, 0.10, 6),    # Lap 2: Slipstream top-speed on straight, wide mid-sector
        (0.975, 0.98, 267.0, 920.0, 0.16, 3),     # Lap 3: Lock-up in Turn 2, strong final sector
        (1.025, 1.05, 273.2, 4150.0, 0.075, -3),  # Lap 4: BEST LAP overall, minor twitch in late corner
        (0.955, 0.90, 264.5, 3400.0, 0.10, 7),    # Lap 5: Slight traffic in Sector 3
    ]

    dt = 1.0 / rate_hz
    t_all: list[np.ndarray] = []
    v_all: list[np.ndarray] = []
    lat_g_all: list[np.ndarray] = []
    lon_g_all: list[np.ndarray] = []
    yaw_all: list[np.ndarray] = []
    thr_all: list[np.ndarray] = []
    brk_all: list[np.ndarray] = []
    str_all: list[np.ndarray] = []
    rpm_all: list[np.ndarray] = []
    gear_all: list[np.ndarray] = []
    x_all: list[np.ndarray] = []
    y_all: list[np.ndarray] = []
    lap_num_all: list[np.ndarray] = []
    beacons: list[float] = []

    t_cursor = 0.0
    gear_ratios = np.array([13.5, 10.1, 7.9, 6.4, 5.35, 4.6])  # speed->rpm multipliers

    for lap_idx, (grip, brk_aggr, vmax_kmh, err_s, err_pen, brk_shift) in enumerate(lap_specs, start=1):
        # Compute quasi-steady-state speed profile over s_ref with forward/backward passes
        k_lap = np.roll(k_ref, brk_shift)
        max_lat_acc = 1.85 * 9.80665 * grip
        v_corner = np.sqrt(max_lat_acc / np.maximum(np.abs(k_lap), 1e-4))
        v_max_mps = vmax_kmh / 3.6
        v_lim = np.minimum(v_corner, v_max_mps)

        if err_s > 0.0:
            penalty = 1.0 - err_pen * np.exp(-0.5 * ((s_ref - err_s) / 95.0) ** 2)
            v_lim = v_lim * penalty

        ds = np.diff(s_ref)
        v_prof = v_lim.copy()
        # Backward braking pass
        max_decel = 1.95 * 9.80665 * brk_aggr
        for i in range(v_prof.size - 2, -1, -1):
            v_allow = np.sqrt(v_prof[i + 1] ** 2 + 2.0 * max_decel * ds[i])
            if v_allow < v_prof[i]:
                v_prof[i] = v_allow

        # Forward acceleration pass (power-limited at high speed)
        for i in range(v_prof.size - 1):
            speed_ratio = v_prof[i] / v_max_mps
            accel = (1.05 * (1.0 - 0.72 * speed_ratio**2)) * 9.80665 * grip
            v_allow = np.sqrt(v_prof[i] ** 2 + 2.0 * max(0.3, accel) * ds[i])
            if v_allow < v_prof[i + 1]:
                v_prof[i + 1] = v_allow

        v_prof = gaussian_filter1d(v_prof, sigma=5.0, mode="wrap")
        v_prof = np.clip(v_prof, 18.0, v_max_mps)

        # Map spatial speed profile v(s) to uniform time samples at rate_hz
        v_mid = 0.5 * (v_prof[:-1] + v_prof[1:])
        t_lap_s = np.concatenate(([0.0], np.cumsum(ds / v_mid)))
        lap_duration = float(t_lap_s[-1])

        n_lap_samples = int(np.floor(lap_duration * rate_hz))
        t_rel = np.arange(n_lap_samples, dtype=np.float64) * dt
        s_t = np.interp(t_rel, t_lap_s, s_ref)

        v_mps = np.interp(s_t, s_ref, v_prof)
        kappa_t = np.interp(s_t, s_ref, k_ref)
        x_t = np.interp(s_t, s_ref, x_ref)
        y_t = np.interp(s_t, s_ref, y_ref)

        ax_mps2 = np.gradient(v_mps, dt)
        ay_mps2 = (v_mps**2) * kappa_t

        lon_g = ax_mps2 / 9.80665 + rng.normal(0.0, 0.025, size=n_lap_samples)
        lat_g = ay_mps2 / 9.80665 + rng.normal(0.0, 0.03, size=n_lap_samples)
        yaw_deg_s = np.rad2deg(v_mps * kappa_t) + rng.normal(0.0, 0.4, size=n_lap_samples)

        # Driver inputs derived cleanly from longitudinal & lateral dynamics
        throttle = np.clip((ax_mps2 + 1.2) / 6.5 * 100.0, 0.0, 100.0)
        throttle = np.where(ax_mps2 < -1.8, 0.0, throttle)
        throttle = gaussian_filter1d(throttle, sigma=2.0)

        brake_bar = np.clip((-ax_mps2 - 1.4) / 17.5 * 98.0, 0.0, 105.0)
        brake_bar = np.where(ax_mps2 > -1.2, 0.0, brake_bar)
        brake_bar = gaussian_filter1d(brake_bar, sigma=1.5)

        steer_deg = np.clip(np.rad2deg(np.arctan(2.75 * kappa_t)) * 14.5, -220.0, 220.0)
        steer_deg += rng.normal(0.0, 0.45, size=n_lap_samples)

        v_kmh = v_mps * 3.6
        # Gear selection (1..6) based on speed thresholds
        gear = np.digitize(v_kmh, bins=[78.0, 118.0, 158.0, 198.0, 236.0]) + 1
        gear = np.clip(gear, 1, 6)
        rpm = np.clip(v_kmh * gear_ratios[gear - 1] * 2.85 + 1400.0, 2400.0, 8450.0)
        rpm += rng.normal(0.0, 22.0, size=n_lap_samples)

        t_abs = t_cursor + t_rel
        t_all.append(t_abs)
        v_all.append(v_kmh)
        lat_g_all.append(lat_g)
        lon_g_all.append(lon_g)
        yaw_all.append(yaw_deg_s)
        thr_all.append(throttle)
        brk_all.append(brake_bar)
        str_all.append(steer_deg)
        rpm_all.append(rpm)
        gear_all.append(gear.astype(np.float64))
        x_all.append(x_t)
        y_all.append(y_t)
        lap_num_all.append(np.full(n_lap_samples, float(lap_idx)))

        t_cursor += lap_duration
        if lap_idx < len(lap_specs):
            beacons.append(t_cursor)

    t = np.concatenate(t_all)
    v_kmh = np.concatenate(v_all)
    lat_g = np.concatenate(lat_g_all)
    lon_g = np.concatenate(lon_g_all)
    yaw_rate = np.concatenate(yaw_all)
    throttle = np.concatenate(thr_all)
    brake = np.concatenate(brk_all)
    steer = np.concatenate(str_all)
    rpm = np.concatenate(rpm_all)
    gear = np.concatenate(gear_all)
    x_m = np.concatenate(x_all)
    y_m = np.concatenate(y_all)
    lap_num = np.concatenate(lap_num_all)

    # Suspension potentiometers (mm): aero compression + pitch (lon_g) + roll (lat_g) + road bumps
    aero_mm = 18.0 * (v_kmh / 270.0) ** 2
    pitch_mm = -7.5 * lon_g  # dive under braking (lon_g < 0 -> pitch_mm > 0 front compression)
    roll_mm = 6.8 * lat_g
    road_noise = lambda seed_scale: rng.normal(0.0, seed_scale, size=t.size)

    susp_fl = 25.0 + aero_mm + pitch_mm + roll_mm + road_noise(0.55)
    susp_fr = 25.0 + aero_mm + pitch_mm - roll_mm + road_noise(0.55)
    susp_rl = 28.0 + 1.15 * aero_mm - 0.8 * pitch_mm + 0.9 * roll_mm + road_noise(0.55)
    susp_rr = 28.0 + 1.15 * aero_mm - 0.8 * pitch_mm - 0.9 * roll_mm + road_noise(0.55)

    # Engine & brake temperatures
    progress = (t - t[0]) / max(1.0, t[-1] - t[0])
    water_temp = 84.0 + 7.5 * (1.0 - np.exp(-3.0 * progress)) + 1.4 * np.sin(0.06 * t)
    oil_temp = 96.0 + 14.0 * (1.0 - np.exp(-2.4 * progress)) + 1.1 * (rpm / 8500.0)
    oil_press = 2.2 + 4.1 * (rpm / 8500.0) + rng.normal(0.0, 0.04, size=t.size)
    brake_temp_fl = 320.0 + gaussian_filter1d(brake * 4.8, sigma=95.0) - 0.35 * v_kmh
    battery_v = 13.85 + rng.normal(0.0, 0.02, size=t.size)

    # Convert local ENU (x_m, y_m) around Mugello-like coordinates (43.9975 N, 11.3719 E)
    lat0, lon0 = 43.9975, 11.3719
    r_earth = 6371000.0
    gps_lat = lat0 + np.rad2deg(y_m / r_earth)
    gps_lon = lon0 + np.rad2deg(x_m / (r_earth * np.cos(np.deg2rad(lat0))))

    session = TelemetrySession(
        metadata=SessionMetadata(
            source_path="Demo://GT3_Autodromo_Test_5Laps",
            source_format="Built-in Motorsport Simulator",
            driver="M. Rossi",
            vehicle="GT3 Cup 4.0L",
            venue="Autodromo Test GP (5.12 km)",
            session_date="2026-12-23 15:30",
            comment="Sessione Demo 5 Giri - Qualifica & Assetto",
        )
    )

    channels = [
        Channel("Speed", "km/h", t, v_kmh, category="Driver", canonical_id="speed"),
        Channel("Throttle", "%", t, throttle, category="Driver", canonical_id="throttle"),
        Channel("Brake_Press", "bar", t, brake, category="Brakes", canonical_id="brake"),
        Channel("Steer_Angle", "deg", t, steer, category="Driver", canonical_id="steer"),
        Channel("RPM", "rpm", t, rpm, category="Engine", canonical_id="rpm"),
        Channel("Gear", "#", t, gear, category="Driver", canonical_id="gear"),
        Channel("Lat_G", "g", t, lat_g, category="Chassis", canonical_id="lat_g"),
        Channel("Lon_G", "g", t, lon_g, category="Chassis", canonical_id="lon_g"),
        Channel("Yaw_Rate", "deg/s", t, yaw_rate, category="Chassis", canonical_id="yaw_rate"),
        Channel("Susp_FL", "mm", t, susp_fl, category="Chassis", canonical_id="susp_fl"),
        Channel("Susp_FR", "mm", t, susp_fr, category="Chassis", canonical_id="susp_fr"),
        Channel("Susp_RL", "mm", t, susp_rl, category="Chassis", canonical_id="susp_rl"),
        Channel("Susp_RR", "mm", t, susp_rr, category="Chassis", canonical_id="susp_rr"),
        Channel("Water_Temp", "C", t, water_temp, category="Engine", canonical_id="coolant_temp"),
        Channel("Oil_Temp", "C", t, oil_temp, category="Engine", canonical_id="oil_temp"),
        Channel("Oil_Press", "bar", t, oil_press, category="Engine", canonical_id="oil_press"),
        Channel("Brake_Temp_FL", "C", t, brake_temp_fl, category="Brakes", canonical_id="brake_temp"),
        Channel("Battery_V", "V", t, battery_v, category="Engine", canonical_id="battery_v"),
        Channel("GPS_Lat", "deg", t, gps_lat, category="GPS", canonical_id="lat"),
        Channel("GPS_Lon", "deg", t, gps_lon, category="GPS", canonical_id="lon"),
        Channel("Lap_Number", "#", t, lap_num, category="Timing", canonical_id="lap"),
    ]
    for ch in channels:
        session.add_channel(ch)

    detect_and_populate_laps(session, explicit_beacons=beacons)
    return session


def export_sample_aim_csv(session: TelemetrySession, path: Path) -> None:
    """Export a session in AiM Race Studio style CSV format (with metadata & beacon markers)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ch_list = list(session.channels.values())
    t_master = ch_list[0].time
    beacon_str = ",".join(f"{lap.end_time:.3f}" for lap in session.laps[:-1])

    lines = [
        "Format,AiM CSV File",
        f"Venue,{session.metadata.venue}",
        f"Vehicle,{session.metadata.vehicle}",
        f"Racer,{session.metadata.driver}",
        f"Date,{session.metadata.session_date}",
        f"Sample Rate,{ch_list[0].sample_rate_hz:.0f}",
        f"Beacon Markers,{beacon_str}",
        "",
        "Time," + ",".join(c.name for c in ch_list),
        "s," + ",".join(c.unit for c in ch_list),
    ]
    cols = [t_master] + [c.sample_at(t_master) for c in ch_list]
    mat = np.column_stack(cols)
    body = "\n".join(",".join(f"{val:.6f}" for val in row) for row in mat)
    path.write_text("\n".join(lines) + "\n" + body + "\n", encoding="utf-8")


def export_sample_vbo(session: TelemetrySession, path: Path) -> None:
    """Export a session in Racelogic VBOX (.vbo) motorsport format."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lat_ch = session.find_channel_by_canonical("lat")
    lon_ch = session.find_channel_by_canonical("lon")
    spd_ch = session.find_channel_by_canonical("speed")
    if lat_ch is None or lon_ch is None or spd_ch is None:
        raise ValueError("Servono canali GPS_Lat, GPS_Lon e Speed per esportare .vbo")

    t = spd_ch.time
    # VBOX stores latitude in minutes (+N), longitude in minutes (-E / +W inverted sign!)
    lat_min = lat_ch.sample_at(t) * 60.0
    lon_min = -lon_ch.sample_at(t) * 60.0
    extra_chs = [
        c for c in session.channels.values() if c.name not in (lat_ch.name, lon_ch.name, spd_ch.name)
    ]

    col_names = ["sats", "time", "lat", "long", "velocity"] + [c.name.replace(" ", "_") for c in extra_chs]
    units = ["#", "s", "min", "min", "km/h"] + [c.unit for c in extra_chs]

    header_lines = [
        "File created by Telemetry Studio",
        "",
        "[header]",
        "satellites",
        "time",
        "latitude",
        "longitude",
        "velocity kmh",
    ] + [c.name for c in extra_chs]

    sections = (
        "\n".join(header_lines)
        + "\n\n[comments]\n"
        + f"Driver: {session.metadata.driver}\n"
        + f"Vehicle: {session.metadata.vehicle}\n"
        + f"Venue: {session.metadata.venue}\n"
        + "\n[channel units]\n"
        + "\n".join(units)
        + "\n\n[column names]\n"
        + " ".join(col_names)
        + "\n\n[data]\n"
    )

    # Convert elapsed time seconds to HHMMSS.sss UTC style token
    rows = []
    extra_arrays = [c.sample_at(t) for c in extra_chs]
    for i in range(t.size):
        tot = float(t[i]) + 14 * 3600.0
        hh = int(tot // 3600)
        mm = int((tot % 3600) // 60)
        ss = tot % 60.0
        t_tok = f"{hh:02d}{mm:02d}{ss:06.3f}"
        base = f"12 {t_tok} {lat_min[i]:+012.6f} {lon_min[i]:+012.6f} {spd_ch.values[i]:.3f}"
        ext = " ".join(f"{arr[i]:.4f}" for arr in extra_arrays)
        rows.append(f"{base} {ext}".strip())

    path.write_text(sections + "\n".join(rows) + "\n", encoding="utf-8")


def export_sample_motec_ld(session: TelemetrySession, ld_path: Path) -> None:
    """Export a valid binary MoTeC .ld file + companion .ldx lap beacons XML."""
    ld_path.parent.mkdir(parents=True, exist_ok=True)
    chs = list(session.channels.values())

    # MoTeC .ld layout:
    # File header (1762 bytes) with first_ch_meta_ptr at offset 8
    # Linked list of channel headers (124 bytes each)
    # Contiguous float32 data blocks for each channel
    header_size = 1762
    ch_meta_size = 124
    first_meta_ptr = header_size
    data_start_ptr = header_size + len(chs) * ch_meta_size

    buf = bytearray(header_size)
    struct.pack_into("<I", buf, 0, 0x0040)  # ld marker
    struct.pack_into("<I", buf, 8, first_meta_ptr)
    # Store driver, vehicle, venue strings at standard MoTeC header offsets
    def _put_str(target: bytearray, offset: int, max_len: int, text: str) -> None:
        raw = text.encode("utf-8", errors="ignore")[: max_len - 1]
        target[offset : offset + len(raw)] = raw

    _put_str(buf, 94, 16, session.metadata.session_date[:10] or "2026-12-23")
    _put_str(buf, 126, 16, "15:30:00")
    _put_str(buf, 158, 64, session.metadata.driver)
    _put_str(buf, 222, 64, session.metadata.vehicle)
    _put_str(buf, 350, 64, session.metadata.venue)
    _put_str(buf, 1572, 64, session.metadata.comment)

    meta_blocks = bytearray()
    data_blocks = bytearray()
    cur_data_ptr = data_start_ptr

    for idx, ch in enumerate(chs):
        prev_ptr = 0 if idx == 0 else (first_meta_ptr + (idx - 1) * ch_meta_size)
        next_ptr = 0 if idx == len(chs) - 1 else (first_meta_ptr + (idx + 1) * ch_meta_size)
        arr_f32 = ch.values.astype("<f4")
        n_count = arr_f32.size
        freq_hz = max(1, int(round(ch.sample_rate_hz or 100.0)))

        m = bytearray(ch_meta_size)
        # <IIIIHHHHhhhh standard MoTeC M1/i2 channel descriptor (unk_counter at offset 16, unit at 64..76)
        struct.pack_into(
            "<IIIIHHHHhhhh",
            m,
            0,
            prev_ptr,
            next_ptr,
            cur_data_ptr,
            n_count,
            idx + 1,  # unk_counter
            0x0007,   # dtype 7 = float32 (4 bytes)
            4,        # datasize = 4 bytes
            freq_hz,
            0,        # shift
            1,        # mul
            1,        # scale
            0,        # dec_places
        )
        _put_str(m, 32, 32, ch.name)
        _put_str(m, 64, 12, ch.unit[:11])
        _put_str(m, 76, 8, ch.name[:7])

        meta_blocks.extend(m)
        raw_bytes = arr_f32.tobytes()
        data_blocks.extend(raw_bytes)
        cur_data_ptr += len(raw_bytes)

    ld_path.write_bytes(bytes(buf + meta_blocks + data_blocks))

    # Write companion .ldx XML with Beacon markers (in microseconds)
    ldx_path = ld_path.with_suffix(".ldx")
    beacon_tags = "\n".join(
        f'      <Marker Version="100" ClassName="BCN" Name="Manual.{i+1}" Flags="77" Time="{lap.end_time * 1e6:.0f}"/>'
        for i, lap in enumerate(session.laps[:-1])
    )
    ldx_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<LDXFile Locale="English_United States.1252" DefaultLocale="C" Version="1.6">\n'
        "  <Layers>\n"
        "    <Layer>\n"
        "      <MarkerBlock>\n"
        '        <MarkerGroup Name="Beacons" Index="0">\n'
        f"{beacon_tags}\n"
        "        </MarkerGroup>\n"
        "      </MarkerBlock>\n"
        "    </Layer>\n"
        "  </Layers>\n"
        "</LDXFile>\n"
    )
    ldx_path.write_text(ldx_xml, encoding="utf-8")
