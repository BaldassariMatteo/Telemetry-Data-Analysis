from __future__ import annotations

from pathlib import Path
import numpy as np
import polars as pl
import pytest

from telemetry_studio.core.demo_generator import (
    export_sample_aim_csv,
    export_sample_motec_ld,
    export_sample_vbo,
    generate_demo_session,
)
from telemetry_studio.core.lap_analyzer import compute_delta_t_series
from telemetry_studio.core.math_engine import evaluate_math_channel, reconstruct_track_xy
from telemetry_studio.core.sector_analyzer import (
    build_custom_sectors,
    compute_sector_analysis,
    detect_corners_and_straights,
)
from telemetry_studio.core.stats_analyzer import compute_channel_statistics
from telemetry_studio.importers.registry import create_default_registry
from telemetry_studio.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def demo_session():
    return generate_demo_session(rate_hz=50.0)


def test_demo_session_laps_and_delta_t(demo_session) -> None:
    assert len(demo_session.laps) == 5
    best = demo_session.get_best_lap()
    assert best is not None
    # Lap 4 is configured as the qualifying fastest lap in demo_generator
    assert best.number == 4
    assert 4900.0 < best.distance_m < 5350.0

    # Comparing slower Lap 1 against Best Lap 4 must yield positive final Delta-T
    d_grid, dt = compute_delta_t_series(demo_session, ref_lap_number=4, comp_lap_number=1)
    assert d_grid.size == 800
    assert dt[-1] > 1.5


def test_math_channels_and_dead_reckoning(demo_session) -> None:
    g_comb = evaluate_math_channel(
        demo_session,
        name="G_Combined",
        unit="g",
        formula="sqrt(Lat_G**2 + Lon_G**2)",
    )
    assert g_comb.values.size > 100
    assert float(np.max(g_comb.values)) > 1.2
    assert g_comb.is_math is True

    damper_v = evaluate_math_channel(
        demo_session,
        name="Damper_Vel_FL",
        unit="mm/s",
        formula="derivative(lowpass(Susp_FL, 15))",
    )
    assert damper_v.values.size == g_comb.values.size

    # Reject unsafe AST constructs
    with pytest.raises(ValueError):
        evaluate_math_channel(demo_session, "Bad", "", "[x for x in Speed]")

    # Test GPS track reconstruction AND inertial fallback when GPS is absent
    t_gps, x_gps, y_gps = reconstruct_track_xy(demo_session, lap_number=4)
    assert x_gps.size == 900 and np.ptp(x_gps) > 500.0

    # Clone without GPS to verify inertial dead-reckoning fallback
    saved_lat = demo_session.channels.pop("GPS_Lat")
    saved_lon = demo_session.channels.pop("GPS_Lon")
    try:
        t_dr, x_dr, y_dr = reconstruct_track_xy(demo_session, lap_number=4)
        assert x_dr.size == 900 and np.ptp(x_dr) > 400.0
    finally:
        demo_session.add_channel(saved_lat)
        demo_session.add_channel(saved_lon)


def test_multiformat_importers_roundtrip(demo_session, tmp_path: Path) -> None:
    reg = create_default_registry()

    # 1. AiM-style CSV
    csv_path = tmp_path / "test_aim.csv"
    export_sample_aim_csv(demo_session, csv_path)
    s_csv = reg.load_file(csv_path)
    assert len(s_csv.laps) == 5
    assert s_csv.find_channel_by_canonical("speed") is not None

    # 2. Racelogic VBOX (.vbo)
    vbo_path = tmp_path / "test_vbox.vbo"
    export_sample_vbo(demo_session, vbo_path)
    s_vbo = reg.load_file(vbo_path)
    assert s_vbo.find_channel_by_canonical("speed") is not None
    assert s_vbo.find_channel_by_canonical("lat") is not None
    assert len(s_vbo.laps) >= 4

    # 3. MoTeC Binary (.ld + .ldx)
    ld_path = tmp_path / "test_motec.ld"
    export_sample_motec_ld(demo_session, ld_path)
    s_ld = reg.load_file(ld_path)
    assert len(s_ld.laps) == 5
    assert s_ld.metadata.driver == demo_session.metadata.driver
    assert s_ld.find_channel_by_canonical("rpm") is not None

    # 4. Apache Parquet (.parquet)
    pq_path = tmp_path / "test_data.parquet"
    t0 = demo_session.channels["Speed"].time
    pl.DataFrame(
        {
            "Time": t0,
            "Speed": demo_session.channels["Speed"].values,
            "RPM": demo_session.channels["RPM"].values,
            "Lap_Number": demo_session.channels["Lap_Number"].values,
        }
    ).write_parquet(pq_path)
    s_pq = reg.load_file(pq_path)
    assert len(s_pq.laps) == 5
    assert "Speed" in s_pq.channels

    # 5. Automotive ASAM MDF4 (.mf4)
    from asammdf import MDF, Signal

    mf4_path = tmp_path / "test_ecu.mf4"
    mdf = MDF()
    mdf.append(
        [
            Signal(
                samples=demo_session.channels["Speed"].values.astype(np.float32),
                timestamps=t0,
                name="VehSpeed",
                unit="km/h",
            ),
            Signal(
                samples=demo_session.channels["Lap_Number"].values.astype(np.int16),
                timestamps=t0,
                name="Lap",
                unit="#",
            ),
        ]
    )
    mdf.save(mf4_path, overwrite=True)
    mdf.close()

    s_mf4 = reg.load_file(mf4_path)
    assert len(s_mf4.laps) == 5
    assert s_mf4.find_channel_by_canonical("speed") is not None


def test_main_window_ui_workflow(qtbot, tmp_path: Path) -> None:
    win = MainWindow(auto_load_demo=True)
    qtbot.addWidget(win)

    assert win.session is not None
    selected_laps = win.lap_channel_dock.get_selected_laps()
    assert len(selected_laps) >= 2

    # 1. Verify exact lap color consistency between left table rows and chart curves
    lap_colors = win.lap_channel_dock.get_lap_colors()
    for row in range(win.lap_channel_dock.lap_table.rowCount()):
        vis_item = win.lap_channel_dock.lap_table.item(row, 0)
        lap_item = win.lap_channel_dock.lap_table.item(row, 1)
        time_item = win.lap_channel_dock.lap_table.item(row, 2)
        lap_num = int(vis_item.data(256))
        expected_hex = lap_colors[lap_num].lower()
        assert lap_item.foreground().color().name().lower() == expected_hex
        assert time_item.foreground().color().name().lower() == expected_hex

    for row_bind in win.plot_workspace._rows:
        for lap_num, (_x, _y, plot_color) in row_bind.lap_series.items():
            assert plot_color.lower() == lap_colors[lap_num].lower()

    # 2. Verify selecting a point on the Track Map moves chart cursor & updates channel readouts
    win.track_map.select_point_at_distance(1850.0)
    assert win.plot_workspace._last_cursor_x is not None
    assert abs(win.plot_workspace._last_cursor_x - 1850.0) < 15.0

    # 3. Verify selecting a track section on the Track Map highlights & zooms charts
    win.track_map.select_section_by_distance(1950.0, 2650.0, should_zoom=True)
    assert win.plot_workspace._highlighted_range is not None
    h0, h1 = win.plot_workspace._highlighted_range
    assert 1930.0 <= h0 <= 1970.0
    assert 2630.0 <= h1 <= 2670.0
    assert win.plot_workspace._rows[0].region_item.isVisible() is True

    # Clearing section removes region highlight
    win.track_map.clear_section(emit_signal=True)
    assert win.plot_workspace._highlighted_range is None
    assert win.plot_workspace._rows[0].region_item.isVisible() is False

    # Switch workspace preset & X-axis mode
    win.workspace_combo.setCurrentIndex(1)  # Chassis & Suspensions
    assert "Susp_FL" in win.lap_channel_dock.get_selected_channels()

    win.axis_combo.setCurrentIndex(1)  # Time (s)
    assert win.x_mode == "time"
    win.axis_combo.setCurrentIndex(0)  # Distance (m)
    assert win.x_mode == "distance"

    # Simulate cursor movement across charts -> updates docks, map, and G-G diagram
    win._on_cursor_moved(1250.0, {4: 330.0, 2: 120.0})

    # 4. Verify double-click zoom-in on charts (progressive zoom + map sync)
    full_span = win.plot_workspace._max_data_x()
    z_range1 = win.plot_workspace.zoom_at_x(2400.0, factor=0.30)
    assert z_range1 is not None
    span1 = z_range1[1] - z_range1[0]
    assert 0.25 * full_span <= span1 <= 0.35 * full_span
    assert z_range1[0] < 2400.0 < z_range1[1]
    assert win.track_map._active_section_indices is not None

    # Second double-click zooms even tighter around 2400 m
    z_range2 = win.plot_workspace.zoom_at_x(2400.0, factor=0.30)
    assert z_range2 is not None
    assert (z_range2[1] - z_range2[0]) < 0.40 * span1

    # 5. Verify multi-lap Track Dominance map coloring ("Confronto Giri (Chi Guadagna)")
    win._on_reset_zoom_clicked()
    win.track_map.color_mode_combo.setCurrentIndex(3)
    assert "Dominanza Pista" in win.track_map.section_info_label.text()

    # 6. Verify PNG export for workspace, charts, and track map
    for target in ("workspace", "charts", "map"):
        png_out = tmp_path / f"export_{target}.png"
        saved = win.export_png(target=target, file_path=png_out)
        assert saved == png_out
        assert png_out.is_file() and png_out.stat().st_size > 1000

    # 7. Verify separate Channel Statistics Window (Min / Mean / Max)
    stats_all = compute_channel_statistics(win.session, only_essential=True)
    by_name = {r.name: r for r in stats_all}
    assert "Oil_Temp" in by_name and "Water_Temp" in by_name and "Speed" in by_name
    oil = by_name["Oil_Temp"]
    assert oil.min_val < oil.mean_val < oil.max_val

    win.open_stats_window()
    assert win.stats_window is not None
    assert win.stats_window.isVisible()
    assert win.stats_window.tree.topLevelItemCount() >= 3

    csv_rep = win.stats_window.export_csv_report(tmp_path / "stats.csv")
    png_rep = win.stats_window.export_window_png(tmp_path / "stats.png")
    assert csv_rep is not None and csv_rep.is_file()
    assert png_rep is not None and png_rep.is_file()
    win.stats_window.close()


def test_automatic_and_custom_sectors_and_theoretical_best(demo_session, qtbot) -> None:
    # 1. Automatic Corners & Straights detection
    sectors = detect_corners_and_straights(demo_session, ref_lap_number=4)
    assert len(sectors) >= 6
    assert any(s.kind == "corner" for s in sectors)
    assert any(s.kind == "straight" for s in sectors)
    assert sectors[0].start_dist_m == 0.0

    analysis = compute_sector_analysis(demo_session, sectors, mode="corners_straights")
    assert analysis.actual_best_time is not None
    # Each lap's sector times must sum exactly to its official lap time
    for lap in demo_session.laps:
        lap_sum = sum(analysis.lap_sector_times[lap.number])
        assert abs(lap_sum - lap.lap_time) < 1e-5

    # Theoretical best lap combines fastest sectors across laps (strictly <= actual best lap)
    assert 0.0 < analysis.theoretical_best_time <= analysis.actual_best_time
    assert analysis.potential_gain_s > 0.02
    assert len(set(analysis.best_sector_laps)) >= 2  # Multiple laps contribute best sectors

    # 2. Custom map split sectors + UI table interaction
    custom_secs = build_custom_sectors(5120.0, [1450.0, 3280.0])
    assert [s.name for s in custom_secs] == ["S1", "S2", "S3"]

    win = MainWindow(auto_load_demo=True)
    qtbot.addWidget(win)
    assert win.sector_widget.table.rowCount() == 1 + len(win.session.laps)

    # Clicking sector column 4 in sector table highlights that sector on charts & map
    win.sector_widget._on_header_clicked(4)
    assert win.plot_workspace._highlighted_range is not None

    # Toggling custom split placement on map creates S1, S2, S3
    win.sector_widget.place_splits_btn.setChecked(True)
    win.track_map.toggle_custom_split_at_distance(1500.0)
    win.track_map.toggle_custom_split_at_distance(3300.0)
    assert win.sector_widget.current_mode == "custom"
    assert win.sector_widget.table.columnCount() == 3 + 3

    # Clicking near existing split removes it
    win.track_map.toggle_custom_split_at_distance(1515.0)
    assert win.sector_widget.table.columnCount() == 3 + 2
