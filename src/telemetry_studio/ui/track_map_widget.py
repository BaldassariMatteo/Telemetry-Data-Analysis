from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from scipy.ndimage import gaussian_filter1d
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from telemetry_studio.core.math_engine import reconstruct_track_xy
from telemetry_studio.core.models import TelemetrySession
from telemetry_studio.core.sector_analyzer import TrackSector


# 12-band Blue -> Cyan -> Green -> Yellow -> Red heatmap palette
_HEATMAP_HEX = [
    "#1e3a8a",
    "#1d4ed8",
    "#0284c7",
    "#06b6d4",
    "#10b981",
    "#22c55e",
    "#84cc16",
    "#eab308",
    "#f59e0b",
    "#f97316",
    "#ef4444",
    "#dc2626",
]


class TrackMapWidget(QWidget):
    """Interactive 2D Track Map supporting heatmap coloring, click-to-cursor, and drag-to-select track section."""

    # Emits (d_rel_m, t_rel_s) when user clicks/scrubs a point on the track map
    point_selected = Signal(float, float)
    # Emits (d_start_m, d_end_m, t_start_rel_s, t_end_rel_s, should_zoom) when user selects a section
    section_selected = Signal(float, float, float, float, bool)
    # Emits when the highlighted track section is cleared
    section_cleared = Signal()
    # Emits updated list[float] of custom split distances (m) placed/removed on the map
    custom_splits_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: TelemetrySession | None = None
        self._selected_laps: list[int] = []
        self._ref_lap: int | None = None
        self._lap_colors: dict[int, str] = {}
        self._lap_trajectories: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self._sectors: list[TrackSector] = []
        self._custom_splits_m: list[float] = []
        self._edit_splits_mode: bool = False

        # Base trajectory arrays for interactive snapping: (t_abs, d_rel_m, t_rel_s, x_m, y_m)
        self._base_t_abs: np.ndarray = np.array([])
        self._base_d_rel: np.ndarray = np.array([])
        self._base_t_rel: np.ndarray = np.array([])
        self._base_x: np.ndarray = np.array([])
        self._base_y: np.ndarray = np.array([])
        self._snap_threshold_m: float = 120.0

        # Mouse drag state for point / section selection
        self._drag_start_idx: int | None = None
        self._is_dragging_section: bool = False
        self._active_section_indices: tuple[int, int] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        lbl = QLabel("Colore:")
        lbl.setStyleSheet("color: #8b949e; font-weight: 600;")
        self.color_mode_combo = QComboBox()
        self.color_mode_combo.addItems(
            [
                "Velocità (Speed)",
                "Gas / Freno",
                "G Laterale",
                "Confronto Giri (Chi Guadagna)",
            ]
        )
        self.color_mode_combo.currentIndexChanged.connect(self._redraw_map)

        self.zoom_section_cb = QCheckBox("Zoom Tratto")
        self.zoom_section_cb.setChecked(True)
        self.zoom_section_cb.setToolTip(
            "Quando selezioni una curva/sezione trascinando sulla mappa, ingrandisce automaticamente i grafici su quel tratto"
        )

        self.clear_section_btn = QPushButton("✕ Reset")
        self.clear_section_btn.setToolTip("Cancella la sezione evidenziata sulla mappa")
        self.clear_section_btn.setEnabled(False)
        self.clear_section_btn.clicked.connect(lambda: self.clear_section(emit_signal=True))

        top_bar.addWidget(lbl)
        top_bar.addWidget(self.color_mode_combo, stretch=1)
        top_bar.addWidget(self.zoom_section_cb)
        top_bar.addWidget(self.clear_section_btn)
        layout.addLayout(top_bar)

        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setAspectLocked(True)
        self.plot_widget.hideAxis("left")
        self.plot_widget.hideAxis("bottom")
        self.plot_widget.setMenuEnabled(False)
        self.plot_widget.setCursor(Qt.CursorShape.CrossCursor)
        self.plot_widget.viewport().setMouseTracking(True)
        self.plot_widget.viewport().installEventFilter(self)
        layout.addWidget(self.plot_widget, stretch=1)

        self.section_info_label = QLabel(
            "Clicca sulla pista = sposta cursore • Trascina lungo la pista = seleziona sezione"
        )
        self.section_info_label.setWordWrap(True)
        self.section_info_label.setStyleSheet(
            "background-color: #161b22; color: #8b949e; border: 1px solid #21262d; "
            "border-radius: 4px; padding: 4px 6px; font-size: 11px;"
        )
        layout.addWidget(self.section_info_label)

        # Dynamic overlay items recreated on redraw
        self._section_glow_curve = pg.PlotCurveItem()
        self._section_core_curve = pg.PlotCurveItem()
        self._section_pins = pg.ScatterPlotItem()
        self._hover_ring = pg.ScatterPlotItem()
        self._car_markers = pg.ScatterPlotItem(size=13, pen=pg.mkPen("#ffffff", width=1.8))

    def set_session_and_laps(
        self,
        session: TelemetrySession | None,
        selected_laps: list[int],
        ref_lap: int | None,
        lap_colors: dict[int, str],
    ) -> None:
        session_changed = session is not self._session
        self._session = session
        self._selected_laps = list(selected_laps)
        self._ref_lap = ref_lap
        self._lap_colors = dict(lap_colors)
        self._lap_trajectories.clear()
        if session_changed:
            self._active_section_indices = None
            self._custom_splits_m.clear()
            self.clear_section_btn.setEnabled(False)

        if session is not None:
            for lap_num in selected_laps:
                t_g, x_m, y_m = reconstruct_track_xy(session, lap_num)
                if t_g.size > 2:
                    self._lap_trajectories[lap_num] = (t_g, x_m, y_m)

        self._rebuild_base_lookup()
        self._redraw_map()

    def _rebuild_base_lookup(self) -> None:
        if self._session is None or not self._lap_trajectories:
            self._base_t_abs = np.array([])
            self._base_d_rel = np.array([])
            self._base_t_rel = np.array([])
            self._base_x = np.array([])
            self._base_y = np.array([])
            return

        base_lap_num = (
            self._ref_lap
            if self._ref_lap in self._lap_trajectories
            else next(iter(self._lap_trajectories.keys()))
        )
        t_g, x_m, y_m = self._lap_trajectories[base_lap_num]
        lap_obj = self._session.get_lap(base_lap_num)
        t0 = lap_obj.start_time if lap_obj is not None else float(t_g[0])
        d0 = float(self._session.distance_at_time(t0))

        self._base_t_abs = t_g
        self._base_t_rel = t_g - t0
        self._base_d_rel = self._session.distance_at_time(t_g) - d0
        self._base_x = x_m
        self._base_y = y_m
        extent = max(float(np.ptp(x_m)), float(np.ptp(y_m)), 100.0)
        self._snap_threshold_m = 0.14 * extent

    def _redraw_map(self) -> None:
        self.plot_widget.clear()
        self._section_glow_curve = pg.PlotCurveItem(pen=pg.mkPen("#ffffff", width=10.5))
        self._section_core_curve = pg.PlotCurveItem(pen=pg.mkPen("#00E5FF", width=5.5))
        self._section_pins = pg.ScatterPlotItem(
            size=11,
            symbol="d",
            brush=pg.mkBrush("#00E5FF"),
            pen=pg.mkPen("#ffffff", width=1.6),
        )
        self._hover_ring = pg.ScatterPlotItem(
            size=15,
            brush=pg.mkBrush(255, 255, 255, 35),
            pen=pg.mkPen("#f0f6fc", width=1.4),
        )
        self._car_markers = pg.ScatterPlotItem(size=13, pen=pg.mkPen("#ffffff", width=1.8))

        if self._session is None or self._base_x.size == 0:
            self.plot_widget.addItem(self._car_markers)
            return

        t_g, x_m, y_m = self._base_t_abs, self._base_x, self._base_y

        # Dark track asphalt border underneath
        self.plot_widget.plot(x_m, y_m, pen=pg.mkPen("#21262d", width=7.5))

        # Render track segments according to selected color mode
        mode = self.color_mode_combo.currentIndex()
        n_seg = x_m.size - 1
        if mode == 3:
            self._draw_lap_dominance_segments(x_m, y_m)
        elif n_seg > 1:
            scalar = self._compute_color_scalar(t_g, mode)
            s_seg = 0.5 * (scalar[:-1] + scalar[1:])
            s_min, s_max = float(np.min(s_seg)), float(np.max(s_seg))
            span = max(1e-6, s_max - s_min)
            bins = np.clip(((s_seg - s_min) / span * len(_HEATMAP_HEX)).astype(int), 0, len(_HEATMAP_HEX) - 1)

            for b_idx, hex_col in enumerate(_HEATMAP_HEX):
                seg_indices = np.where(bins == b_idx)[0]
                if seg_indices.size == 0:
                    continue
                xs = np.empty(seg_indices.size * 2, dtype=np.float64)
                ys = np.empty(seg_indices.size * 2, dtype=np.float64)
                xs[0::2] = x_m[seg_indices]
                xs[1::2] = x_m[seg_indices + 1]
                ys[0::2] = y_m[seg_indices]
                ys[1::2] = y_m[seg_indices + 1]
                conn = np.zeros(seg_indices.size * 2, dtype=np.int32)
                conn[0::2] = 1
                self.plot_widget.plot(xs, ys, connect=conn, pen=pg.mkPen(hex_col, width=4.0))
            if self._active_section_indices is None and not self._edit_splits_mode:
                self.section_info_label.setText(
                    "Clicca sulla pista = sposta cursore • Trascina lungo la pista = seleziona sezione"
                )

        # Draw sector boundary tick gates & sector labels around the circuit
        self._draw_sector_overlays(x_m, y_m)

        # Highlighted section overlay curves (drawn above heatmap, below car markers)
        self.plot_widget.addItem(self._section_glow_curve)
        self.plot_widget.addItem(self._section_core_curve)
        self.plot_widget.addItem(self._section_pins)

        # Mark Start/Finish Line
        sf_marker = pg.ScatterPlotItem(
            [x_m[0]],
            [y_m[0]],
            symbol="s",
            size=11,
            brush=pg.mkBrush("#ffffff"),
            pen=pg.mkPen("#0d1117", width=1.5),
        )
        self.plot_widget.addItem(sf_marker)
        sf_txt = pg.TextItem("S/F", color="#f0f6fc", anchor=(0.0, 1.2))
        sf_txt.setPos(float(x_m[0]), float(y_m[0]))
        self.plot_widget.addItem(sf_txt)

        self.plot_widget.addItem(self._hover_ring)
        self.plot_widget.addItem(self._car_markers)

        if self._active_section_indices is not None:
            self._render_section_arc(*self._active_section_indices)

    def set_sectors(self, sectors: list[TrackSector]) -> None:
        self._sectors = list(sectors)
        self._redraw_map()

    def set_edit_splits_mode(self, enabled: bool) -> None:
        self._edit_splits_mode = enabled
        if enabled:
            self.section_info_label.setText(
                "<b style='color:#d2a8ff;'>Modalità Tagli Settore ATTIVA:</b> clicca sulla pista per inserire "
                "un intertempo, o clicca vicino a un taglio esistente per rimuoverlo."
            )
        else:
            self.section_info_label.setText(
                "Clicca sulla pista = sposta cursore • Trascina lungo la pista = seleziona sezione"
            )

    def get_custom_splits(self) -> list[float]:
        return list(self._custom_splits_m)

    def clear_custom_splits(self, emit_signal: bool = True) -> None:
        self._custom_splits_m.clear()
        if emit_signal:
            self.custom_splits_changed.emit([])

    def toggle_custom_split_at_distance(self, d_m: float) -> None:
        if self._base_d_rel.size == 0:
            return
        max_d = float(self._base_d_rel[-1])
        # Remove existing split if clicked within 50 m
        for i, existing in enumerate(self._custom_splits_m):
            if abs(existing - d_m) <= 50.0:
                removed = self._custom_splits_m.pop(i)
                self.section_info_label.setText(
                    f"Taglio settore rimosso a <b>{removed:.0f} m</b> ({len(self._custom_splits_m)} tagli attivi)."
                )
                self.custom_splits_changed.emit(list(self._custom_splits_m))
                return

        if 25.0 < d_m < (max_d - 25.0):
            self._custom_splits_m.append(float(d_m))
            self._custom_splits_m.sort()
            self.section_info_label.setText(
                f"Nuovo taglio settore aggiunto a <b style='color:#d2a8ff;'>{d_m:.0f} m</b> "
                f"({len(self._custom_splits_m) + 1} settori)."
            )
            self.custom_splits_changed.emit(list(self._custom_splits_m))

    def _draw_sector_overlays(self, x_m: np.ndarray, y_m: np.ndarray) -> None:
        if not self._sectors or self._base_d_rel.size < 4:
            return
        extent = max(float(np.ptp(x_m)), float(np.ptp(y_m)), 100.0)
        tick_half = 0.022 * extent
        label_offset = 0.042 * extent

        gate_xs: list[float] = []
        gate_ys: list[float] = []

        for sec in self._sectors:
            # 1. Draw boundary tick gate at sector start (skipping S/F at index 1)
            if sec.index > 1:
                b_idx = int(np.argmin(np.abs(self._base_d_rel - sec.start_dist_m)))
                i_prev = max(0, b_idx - 2)
                i_next = min(x_m.size - 1, b_idx + 2)
                tx = float(x_m[i_next] - x_m[i_prev])
                ty = float(y_m[i_next] - y_m[i_prev])
                norm = max(1e-6, float(np.hypot(tx, ty)))
                nx, ny = -ty / norm, tx / norm
                bx, by = float(x_m[b_idx]), float(y_m[b_idx])
                gate_xs.extend([bx - nx * tick_half, bx + nx * tick_half])
                gate_ys.extend([by - ny * tick_half, by + ny * tick_half])

            # 2. Place compact sector name label near sector midpoint
            d_mid = 0.5 * (sec.start_dist_m + sec.end_dist_m)
            m_idx = int(np.argmin(np.abs(self._base_d_rel - d_mid)))
            i_prev = max(0, m_idx - 2)
            i_next = min(x_m.size - 1, m_idx + 2)
            tx = float(x_m[i_next] - x_m[i_prev])
            ty = float(y_m[i_next] - y_m[i_prev])
            norm = max(1e-6, float(np.hypot(tx, ty)))
            nx, ny = -ty / norm, tx / norm

            col = "#ffa657" if sec.kind == "corner" else ("#58a6ff" if sec.kind == "straight" else "#d2a8ff")
            txt = pg.TextItem(sec.name, color=col, anchor=(0.5, 0.5))
            txt.setPos(float(x_m[m_idx]) + nx * label_offset, float(y_m[m_idx]) + ny * label_offset)
            self.plot_widget.addItem(txt)

        if gate_xs:
            conn = np.zeros(len(gate_xs), dtype=np.int32)
            conn[0::2] = 1
            is_custom = any(s.kind == "custom" for s in self._sectors)
            gate_col = "#d2a8ff" if is_custom else "#e6edf3"
            gate_w = 2.4 if is_custom else 1.7
            self.plot_widget.plot(
                np.asarray(gate_xs),
                np.asarray(gate_ys),
                connect=conn,
                pen=pg.mkPen(gate_col, width=gate_w),
            )

    def _draw_lap_dominance_segments(self, x_m: np.ndarray, y_m: np.ndarray) -> None:
        """Color each track segment by whichever selected lap gains time (minimum segment dt) there."""
        if self._session is None or x_m.size < 3:
            return

        d_grid = self._base_d_rel
        n_seg = x_m.size - 1
        candidates = []
        for ln in self._selected_laps:
            lap_obj = self._session.get_lap(ln)
            if lap_obj is not None and lap_obj.distance_m > 20.0:
                candidates.append(lap_obj)

        if len(candidates) <= 1:
            col_hex = (
                self._lap_colors.get(candidates[0].number, "#00E5FF") if candidates else "#00E5FF"
            )
            self.plot_widget.plot(x_m, y_m, pen=pg.mkPen(col_hex, width=4.5))
            if self._active_section_indices is None and not self._edit_splits_mode:
                self.section_info_label.setText(
                    "Confronto Giri: spunta <b>almeno 2 giri</b> a sinistra per vedere dove guadagna ciascun giro."
                )
            return

        d_mid = 0.5 * (d_grid[:-1] + d_grid[1:])
        max_ref_d = max(float(d_grid[-1]), 1.0)
        dt_rows: list[np.ndarray] = []

        for lap_obj in candidates:
            t_abs = self._session.time_at_lap_distance(lap_obj, d_grid)
            dt_seg = np.diff(t_abs)
            dt_smooth = gaussian_filter1d(dt_seg, sigma=7.0, mode="nearest")
            # Exclude uncovered track portions for partial Out/In laps
            if not lap_obj.is_valid and lap_obj.distance_m < 0.85 * max_ref_d:
                dt_smooth = np.where(d_mid <= lap_obj.distance_m, dt_smooth, np.inf)
            dt_rows.append(dt_smooth)

        dt_mat = np.vstack(dt_rows)
        winner_idx = np.argmin(dt_mat, axis=0)

        seg_lengths = np.maximum(np.diff(d_grid), 0.0)
        total_len = max(float(np.sum(seg_lengths)), 1.0)
        summary_badges: list[str] = []

        for k, lap_obj in enumerate(candidates):
            col_hex = self._lap_colors.get(lap_obj.number, "#00E5FF")
            seg_indices = np.where(winner_idx == k)[0]
            pct = 100.0 * float(np.sum(seg_lengths[seg_indices])) / total_len if seg_indices.size > 0 else 0.0
            summary_badges.append(
                f"<span style='color:{col_hex}; font-weight:700;'>● L{lap_obj.number}: {pct:.1f}%</span>"
            )
            if seg_indices.size == 0:
                continue
            xs = np.empty(seg_indices.size * 2, dtype=np.float64)
            ys = np.empty(seg_indices.size * 2, dtype=np.float64)
            xs[0::2] = x_m[seg_indices]
            xs[1::2] = x_m[seg_indices + 1]
            ys[0::2] = y_m[seg_indices]
            ys[1::2] = y_m[seg_indices + 1]
            conn = np.zeros(seg_indices.size * 2, dtype=np.int32)
            conn[0::2] = 1
            self.plot_widget.plot(xs, ys, connect=conn, pen=pg.mkPen(col_hex, width=4.8))

        if self._active_section_indices is None and not self._edit_splits_mode:
            self.section_info_label.setText(
                "<b>Dominanza Pista (dove guadagna):</b> &nbsp;" + " &nbsp;|&nbsp; ".join(summary_badges)
            )

    def _compute_color_scalar(self, t_g: np.ndarray, mode: int) -> np.ndarray:
        assert self._session is not None
        if mode == 1:  # Gas / Freno
            thr = self._session.find_channel_by_canonical("throttle")
            brk = self._session.find_channel_by_canonical("brake")
            t_val = thr.sample_at(t_g) if thr is not None else np.zeros_like(t_g)
            b_val = brk.sample_at(t_g) if brk is not None else np.zeros_like(t_g)
            return b_val * 1.5 - t_val
        if mode == 2:  # G Laterale
            lg = self._session.find_channel_by_canonical("lat_g")
            return np.abs(lg.sample_at(t_g)) if lg is not None else np.zeros_like(t_g)

        spd = self._session.find_channel_by_canonical("speed")
        return spd.sample_at(t_g) if spd is not None else np.zeros_like(t_g)

    def _snap_viewport_pos_to_track(self, vp_x: float, vp_y: float) -> int | None:
        if self._base_x.size == 0:
            return None
        scene_pt = self.plot_widget.mapToScene(int(vp_x), int(vp_y))
        view_pt = self.plot_widget.plotItem.vb.mapSceneToView(scene_pt)
        mx, my = float(view_pt.x()), float(view_pt.y())
        dists_sq = (self._base_x - mx) ** 2 + (self._base_y - my) ** 2
        idx = int(np.argmin(dists_sq))
        if float(np.sqrt(dists_sq[idx])) > self._snap_threshold_m:
            return None
        return idx

    def _render_section_arc(self, i0: int, i1: int) -> None:
        lo, hi = min(i0, i1), max(i0, i1)
        if hi <= lo or self._base_x.size == 0:
            return
        xs = self._base_x[lo : hi + 1]
        ys = self._base_y[lo : hi + 1]
        self._section_glow_curve.setData(xs, ys)
        self._section_core_curve.setData(xs, ys)
        self._section_pins.setData([xs[0], xs[-1]], [ys[0], ys[-1]])
        self.clear_section_btn.setEnabled(True)

        # Compute live section telemetry stats
        d_start = float(self._base_d_rel[lo])
        d_end = float(self._base_d_rel[hi])
        length_m = d_end - d_start
        stats_parts = [f"<b style='color:#00E5FF;'>Tratto: {d_start:.0f}–{d_end:.0f} m ({length_m:.0f} m)</b>"]

        if self._session is not None:
            spd_ch = self._session.find_channel_by_canonical("speed")
            t_slice = self._base_t_abs[lo : hi + 1]
            if spd_ch is not None and t_slice.size > 0:
                v_sec = spd_ch.sample_at(t_slice)
                stats_parts.append(f"Vmin: <b>{float(np.min(v_sec)):.1f}</b> • Vmax: <b>{float(np.max(v_sec)):.1f}</b> {spd_ch.unit}")

            # Time delta across this specific section for compared laps
            if self._ref_lap is not None and len(self._selected_laps) >= 2:
                ref_lap_obj = self._session.get_lap(self._ref_lap)
                if ref_lap_obj is not None:
                    dt_ref = float(
                        self._session.time_at_lap_distance(ref_lap_obj, d_end)
                        - self._session.time_at_lap_distance(ref_lap_obj, d_start)
                    )
                    deltas_html: list[str] = []
                    for ln in self._selected_laps:
                        if ln == self._ref_lap:
                            continue
                        comp_obj = self._session.get_lap(ln)
                        if comp_obj is None:
                            continue
                        dt_comp = float(
                            self._session.time_at_lap_distance(comp_obj, d_end)
                            - self._session.time_at_lap_distance(comp_obj, d_start)
                        )
                        diff = dt_comp - dt_ref
                        col = self._lap_colors.get(ln, "#FFB300")
                        deltas_html.append(f"<span style='color:{col}; font-weight:700;'>ΔL{ln}: {diff:+.3f}s</span>")
                    if deltas_html:
                        stats_parts.append(" ".join(deltas_html))

        self.section_info_label.setText(" &nbsp;|&nbsp; ".join(stats_parts))

    def select_point_at_distance(self, d_rel_m: float) -> None:
        """Programmatically select a single point along the track map by distance (m)."""
        if self._base_d_rel.size == 0:
            return
        idx = int(np.argmin(np.abs(self._base_d_rel - d_rel_m)))
        self.point_selected.emit(float(self._base_d_rel[idx]), float(self._base_t_rel[idx]))

    def preview_section_on_map_only(self, d_start_m: float, d_end_m: float) -> None:
        """Highlight an arc [d_start_m, d_end_m] on the Track Map without re-emitting chart zoom signals."""
        if self._base_d_rel.size == 0:
            return
        i0 = int(np.argmin(np.abs(self._base_d_rel - min(d_start_m, d_end_m))))
        i1 = int(np.argmin(np.abs(self._base_d_rel - max(d_start_m, d_end_m))))
        if i1 <= i0:
            return
        self._active_section_indices = (i0, i1)
        self._render_section_arc(i0, i1)

    def select_section_by_distance(
        self,
        d_start_m: float,
        d_end_m: float,
        should_zoom: bool | None = None,
    ) -> None:
        """Programmatically select and highlight a track section [d_start_m, d_end_m]."""
        if self._base_d_rel.size == 0:
            return
        i0 = int(np.argmin(np.abs(self._base_d_rel - min(d_start_m, d_end_m))))
        i1 = int(np.argmin(np.abs(self._base_d_rel - max(d_start_m, d_end_m))))
        if i1 <= i0:
            return
        self._active_section_indices = (i0, i1)
        self._render_section_arc(i0, i1)
        zoom = self.zoom_section_cb.isChecked() if should_zoom is None else should_zoom
        self.section_selected.emit(
            float(self._base_d_rel[i0]),
            float(self._base_d_rel[i1]),
            float(self._base_t_rel[i0]),
            float(self._base_t_rel[i1]),
            zoom,
        )

    def clear_section(self, emit_signal: bool = True) -> None:
        self._active_section_indices = None
        self._section_glow_curve.setData([], [])
        self._section_core_curve.setData([], [])
        self._section_pins.setData([], [])
        self.clear_section_btn.setEnabled(False)
        self.section_info_label.setText(
            "Clicca sulla pista = sposta cursore • Trascina lungo la pista = seleziona sezione"
        )
        if emit_signal:
            self.section_cleared.emit()

    def reemit_active_section(self) -> None:
        """Re-emit section bounds (e.g. when X-axis switches between Distance and Time)."""
        if self._active_section_indices is None or self._base_d_rel.size == 0:
            return
        i0, i1 = self._active_section_indices
        self.section_selected.emit(
            float(self._base_d_rel[i0]),
            float(self._base_d_rel[i1]),
            float(self._base_t_rel[i0]),
            float(self._base_t_rel[i1]),
            self.zoom_section_cb.isChecked(),
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.plot_widget.viewport() and self._base_x.size > 0:
            etype = event.type()

            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:  # type: ignore[attr-defined]
                pos = event.position()  # type: ignore[attr-defined]
                idx = self._snap_viewport_pos_to_track(pos.x(), pos.y())
                if idx is not None:
                    d_m = float(self._base_d_rel[idx])
                    t_s = float(self._base_t_rel[idx])
                    if self._edit_splits_mode:
                        self.toggle_custom_split_at_distance(d_m)
                        return True
                    self._drag_start_idx = idx
                    self._is_dragging_section = False
                    if self._active_section_indices is None:
                        self.section_info_label.setText(
                            f"Punto selezionato sulla mappa: <b style='color:#f0f6fc;'>{d_m:.1f} m</b> ({t_s:.2f} s)"
                        )
                    self.point_selected.emit(d_m, t_s)
                    return True
                if not self._edit_splits_mode and self._active_section_indices is not None:
                    self.clear_section(emit_signal=True)
                    return True

            elif etype == QEvent.Type.MouseMove:
                pos = event.position()  # type: ignore[attr-defined]
                idx = self._snap_viewport_pos_to_track(pos.x(), pos.y())
                if idx is not None:
                    self._hover_ring.setData([self._base_x[idx]], [self._base_y[idx]])
                else:
                    self._hover_ring.setData([], [])

                if self._drag_start_idx is not None and idx is not None:
                    d_cur = float(self._base_d_rel[idx])
                    t_cur = float(self._base_t_rel[idx])
                    self.point_selected.emit(d_cur, t_cur)

                    d_Anchor = float(self._base_d_rel[self._drag_start_idx])
                    if abs(d_cur - d_Anchor) >= 35.0 or self._is_dragging_section:
                        self._is_dragging_section = True
                        i0, i1 = min(self._drag_start_idx, idx), max(self._drag_start_idx, idx)
                        if i1 > i0:
                            self._active_section_indices = (i0, i1)
                            self._render_section_arc(i0, i1)
                            self.section_selected.emit(
                                float(self._base_d_rel[i0]),
                                float(self._base_d_rel[i1]),
                                float(self._base_t_rel[i0]),
                                float(self._base_t_rel[i1]),
                                False,
                            )
                    return True

            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:  # type: ignore[attr-defined]
                if self._drag_start_idx is not None:
                    if self._is_dragging_section and self._active_section_indices is not None:
                        i0, i1 = self._active_section_indices
                        self.section_selected.emit(
                            float(self._base_d_rel[i0]),
                            float(self._base_d_rel[i1]),
                            float(self._base_t_rel[i0]),
                            float(self._base_t_rel[i1]),
                            self.zoom_section_cb.isChecked(),
                        )
                    self._drag_start_idx = None
                    self._is_dragging_section = False
                    return True

            elif etype == QEvent.Type.Leave:
                self._hover_ring.setData([], [])

        return super().eventFilter(watched, event)

    def update_cursor_positions(self, lap_times_abs: dict[int, float]) -> None:
        spots = []
        for lap_num, t_abs in lap_times_abs.items():
            traj = self._lap_trajectories.get(lap_num)
            if traj is None:
                continue
            t_g, x_m, y_m = traj
            px = float(np.interp(t_abs, t_g, x_m))
            py = float(np.interp(t_abs, t_g, y_m))
            col = self._lap_colors.get(lap_num, "#00E5FF")
            spots.append({"pos": (px, py), "brush": pg.mkBrush(col)})
        self._car_markers.setData(spots)
