from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from telemetry_studio.core.lap_analyzer import compute_delta_t_series
from telemetry_studio.core.models import TelemetrySession


pg.setConfigOptions(antialias=True, background="#0b0e14", foreground="#c9d1d9")


@dataclass
class _PlotRowBinding:
    title_base: str
    unit: str
    plot_item: pg.PlotItem
    vline: pg.InfiniteLine
    region_item: pg.LinearRegionItem
    lap_series: dict[int, tuple[np.ndarray, np.ndarray, str]]  # lap_num -> (x, y, color)


class TelemetryPlotWorkspace(QWidget):
    """Multi-row synchronized PyQtGraph strip-chart workspace with shared crosshair & section highlight."""

    # Emits (x_cursor, {lap_number: absolute_session_timestamp_s})
    cursor_moved = Signal(float, object)
    # Emits (x_start, x_end) when user double-clicks a chart to zoom into a portion
    zoom_range_changed = Signal(float, float)
    # Emits when user right-double-clicks a chart to reset full-lap zoom
    zoom_reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: TelemetrySession | None = None
        self._selected_laps: list[int] = []
        self._ref_lap: int | None = None
        self._lap_colors: dict[int, str] = {}
        self._x_mode: str = "distance"
        self._rows: list[_PlotRowBinding] = []
        self._highlighted_range: tuple[float, float] | None = None
        self._last_cursor_x: float | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.graphics_widget = pg.GraphicsLayoutWidget()
        self.graphics_widget.viewport().installEventFilter(self)
        layout.addWidget(self.graphics_widget)

        self._proxy = pg.SignalProxy(
            self.graphics_widget.scene().sigMouseMoved,
            rateLimit=60,
            slot=self._on_scene_mouse_moved,
        )

    def _build_default_legend_html(self) -> str:
        badges: list[str] = []
        for lap_num in self._selected_laps:
            col = self._lap_colors.get(lap_num, "#00E5FF")
            ref_sfx = " (REF)" if lap_num == self._ref_lap else ""
            badges.append(f"<span style='color:{col}; font-weight:700;'>● L{lap_num}{ref_sfx}</span>")
        return " &nbsp;&nbsp; ".join(badges)

    def refresh_plots(
        self,
        session: TelemetrySession | None,
        selected_laps: list[int],
        ref_lap: int | None,
        selected_channels: list[str],
        lap_colors: dict[int, str],
        x_mode: str = "distance",
        show_delta_t: bool = True,
    ) -> None:
        self.graphics_widget.clear()
        self._rows.clear()
        self._session = session
        self._selected_laps = list(selected_laps)
        self._ref_lap = ref_lap
        self._lap_colors = dict(lap_colors)
        self._x_mode = x_mode

        if session is None or not selected_laps:
            p = self.graphics_widget.addPlot(row=0, col=0)
            p.setTitle("Seleziona almeno un giro o carica una sessione telemetrica", color="#8b949e")
            return

        x_label = "Distanza Giro (m)" if x_mode == "distance" else "Tempo Giro (s)"
        legend_html = self._build_default_legend_html()
        first_plot: pg.PlotItem | None = None
        row_idx = 0

        # Draw reference lap first so comparison laps render cleanly on top without hiding
        ordered_for_draw = sorted(selected_laps, key=lambda ln: 0 if ln == ref_lap else 1)

        # 1. Dedicated Delta-T strip chart when comparing 2+ laps against Reference
        if show_delta_t and len(selected_laps) >= 2 and ref_lap is not None:
            dt_plot = self.graphics_widget.addPlot(row=row_idx, col=0)
            self._style_plot(dt_plot, "Delta-T vs Ref", "s", legend_html)
            dt_plot.addLine(y=0.0, pen=pg.mkPen("#484f58", width=1, style=Qt.PenStyle.DashLine))

            lap_series: dict[int, tuple[np.ndarray, np.ndarray, str]] = {}
            for lap_num in ordered_for_draw:
                color = lap_colors.get(lap_num, "#00E5FF")
                x_arr, dt_arr = compute_delta_t_series(
                    session, ref_lap, lap_num, x_mode=x_mode
                )
                if x_arr.size > 0:
                    width = 2.0 if lap_num != ref_lap else 1.6
                    dt_plot.plot(x_arr, dt_arr, pen=pg.mkPen(color, width=width))
                    lap_series[lap_num] = (x_arr, dt_arr, color)

            # Re-order lap_series dictionary to match table order for consistent readout badges
            lap_series = {ln: lap_series[ln] for ln in selected_laps if ln in lap_series}

            region = self._make_region_item()
            dt_plot.addItem(region, ignoreBounds=True)
            vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#f0f6fc", width=1.1))
            dt_plot.addItem(vline, ignoreBounds=True)
            self._rows.append(_PlotRowBinding("Delta-T", "s", dt_plot, vline, region, lap_series))
            first_plot = dt_plot
            row_idx += 1

        # 2. Stacked synchronized channel strip charts
        for ch_name in selected_channels:
            ch = session.channels.get(ch_name)
            if ch is None:
                continue

            p = self.graphics_widget.addPlot(row=row_idx, col=0)
            self._style_plot(p, ch.name, ch.unit, legend_html)
            if first_plot is not None:
                p.setXLink(first_plot)
            else:
                first_plot = p

            lap_series = {}
            for lap_num in ordered_for_draw:
                color = lap_colors.get(lap_num, "#00E5FF")
                x_arr, y_arr = session.get_lap_channel_series(lap_num, ch_name, x_mode=x_mode)
                if x_arr.size > 0:
                    p.plot(x_arr, y_arr, pen=pg.mkPen(color, width=1.85))
                    lap_series[lap_num] = (x_arr, y_arr, color)

            lap_series = {ln: lap_series[ln] for ln in selected_laps if ln in lap_series}

            region = self._make_region_item()
            p.addItem(region, ignoreBounds=True)
            vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#f0f6fc", width=1.1))
            p.addItem(vline, ignoreBounds=True)
            self._rows.append(_PlotRowBinding(ch.name, ch.unit, p, vline, region, lap_series))
            row_idx += 1

        # Show X axis ticks & label only on bottom-most plot to maximize vertical space
        for i, row_bind in enumerate(self._rows):
            is_last = i == len(self._rows) - 1
            row_bind.plot_item.getAxis("bottom").setStyle(showValues=is_last)
            if is_last:
                row_bind.plot_item.setLabel("bottom", x_label, color="#8b949e")

        if self._highlighted_range is not None:
            self.set_highlighted_section(self._highlighted_range, auto_zoom=False)
        if self._last_cursor_x is not None:
            self.set_cursor_x(self._last_cursor_x, emit_signal=False)

    @staticmethod
    def _make_region_item() -> pg.LinearRegionItem:
        reg = pg.LinearRegionItem(
            values=(0.0, 0.0),
            movable=False,
            brush=pg.mkBrush(0, 229, 255, 34),
            pen=pg.mkPen("#00E5FF", width=1.3),
        )
        reg.setVisible(False)
        return reg

    @staticmethod
    def _style_plot(p: pg.PlotItem, title: str, unit: str, legend_html: str) -> None:
        p.showGrid(x=True, y=True, alpha=0.22)
        p.setMenuEnabled(False)
        p.getAxis("left").setWidth(64)
        short_title = title if len(title) <= 16 else f"{title[:15]}…"
        axis_lbl = f"{short_title} [{unit}]" if unit else short_title
        full_lbl = f"{title} [{unit}]" if unit else title
        p.setLabel("left", axis_lbl, color="#c9d1d9")
        p.setTitle(
            f"<span style='color:#c9d1d9; font-size:9.5pt; font-weight:600;'>{full_lbl}</span>"
            f" &nbsp;&nbsp; {legend_html}",
            justify="left",
        )

    def reset_zoom(self) -> None:
        self.set_highlighted_section(None, auto_zoom=False)
        for r in self._rows:
            r.plot_item.enableAutoRange()

    def _max_data_x(self) -> float:
        max_x = 0.0
        for r in self._rows:
            for x_arr, _y, _c in r.lap_series.values():
                if x_arr.size > 0:
                    max_x = max(max_x, float(x_arr[-1]))
        return max(max_x, 1.0)

    def zoom_at_x(self, x_center: float, factor: float = 0.30) -> tuple[float, float] | None:
        """Zoom all linked strip charts in around `x_center` by `factor` (e.g. 0.30 = ~3.3x zoom)."""
        if not self._rows:
            return None

        data_max = self._max_data_x()
        x_center = float(np.clip(x_center, 0.0, data_max))

        vb = self._rows[0].plot_item.vb
        vb.updateAutoRange()
        cur_min, cur_max = vb.viewRange()[0]
        if cur_max <= 1.01 and data_max > 10.0:
            cur_min, cur_max = 0.0, data_max
        cur_min = max(0.0, float(cur_min))
        cur_max = min(data_max, float(cur_max)) if cur_max > cur_min else data_max
        cur_span = max(1e-3, cur_max - cur_min)

        min_span = 30.0 if self._x_mode == "distance" else 0.8
        new_span = max(min_span, min(data_max, cur_span * factor))

        half = 0.5 * new_span
        new_x0 = x_center - half
        new_x1 = x_center + half
        if new_x0 < 0.0:
            new_x1 = min(data_max, new_x1 - new_x0)
            new_x0 = 0.0
        if new_x1 > data_max:
            shift = new_x1 - data_max
            new_x0 = max(0.0, new_x0 - shift)
            new_x1 = data_max

        self._rows[0].plot_item.setXRange(new_x0, new_x1, padding=0.0)
        self.set_cursor_x(x_center, emit_signal=True)
        self.zoom_range_changed.emit(new_x0, new_x1)
        return (new_x0, new_x1)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.graphics_widget.viewport() and self._rows and self._session is not None:
            if event.type() == QEvent.Type.MouseButtonDblClick:
                btn = event.button()  # type: ignore[attr-defined]
                pos = event.position()  # type: ignore[attr-defined]
                scene_pos = self.graphics_widget.mapToScene(int(pos.x()), int(pos.y()))
                target_plot: pg.PlotItem | None = None
                for r in self._rows:
                    if r.plot_item.sceneBoundingRect().contains(scene_pos):
                        target_plot = r.plot_item
                        break
                if target_plot is not None:
                    if btn == Qt.MouseButton.LeftButton:
                        view_pt = target_plot.vb.mapSceneToView(scene_pos)
                        self.zoom_at_x(float(view_pt.x()), factor=0.30)
                        return True
                    if btn == Qt.MouseButton.RightButton:
                        self.reset_zoom()
                        self.zoom_reset_requested.emit()
                        return True
        return super().eventFilter(watched, event)

    def set_highlighted_section(
        self,
        x_range: tuple[float, float] | None,
        auto_zoom: bool = False,
    ) -> None:
        """Highlight a track section [x_start, x_end] across all strip charts."""
        self._highlighted_range = x_range
        if not self._rows:
            return

        if x_range is None:
            for r in self._rows:
                r.region_item.setVisible(False)
            return

        x0, x1 = min(x_range[0], x_range[1]), max(x_range[0], x_range[1])
        for r in self._rows:
            r.region_item.setRegion((x0, x1))
            r.region_item.setVisible(True)

        if auto_zoom and x1 > x0:
            span = x1 - x0
            pad = max(15.0 if self._x_mode == "distance" else 0.5, 0.12 * span)
            self._rows[0].plot_item.setXRange(max(0.0, x0 - pad), x1 + pad, padding=0.0)

    def set_cursor_x(self, x_val: float, emit_signal: bool = False) -> dict[int, float]:
        """Position the shared vertical crosshair at x_val, update live readouts, and return lap timestamps."""
        x_clamped = max(0.0, float(x_val))
        self._last_cursor_x = x_clamped
        if not self._rows or self._session is None:
            return {}

        for r in self._rows:
            r.vline.setPos(x_clamped)
            readouts: list[str] = []
            for lap_num, (x_arr, y_arr, color) in r.lap_series.items():
                val = float(np.interp(x_clamped, x_arr, y_arr))
                unit_sfx = f" {r.unit}" if r.unit else ""
                fmt = f"{val:+.3f}" if r.title_base == "Delta-T" else f"{val:.2f}"
                readouts.append(
                    f"<span style='color:{color}; font-weight:700;'>● L{lap_num}: {fmt}{unit_sfx}</span>"
                )
            joined = " &nbsp;|&nbsp; ".join(readouts)
            x_tag = f"{x_clamped:.1f} m" if self._x_mode == "distance" else f"{x_clamped:.2f} s"
            r.plot_item.setTitle(
                f"<span style='color:#c9d1d9; font-weight:600;'>{r.title_base}</span> "
                f"<span style='color:#8b949e;'>@{x_tag}</span> &nbsp; {joined}"
            )

        lap_times_abs: dict[int, float] = {}
        for lap_num in self._selected_laps:
            lap = self._session.get_lap(lap_num)
            if lap is None:
                continue
            if self._x_mode == "distance":
                t_abs = float(self._session.time_at_lap_distance(lap, x_clamped))
            else:
                t_abs = min(lap.end_time, lap.start_time + x_clamped)
            lap_times_abs[lap_num] = t_abs

        if emit_signal:
            self.cursor_moved.emit(x_clamped, lap_times_abs)
        return lap_times_abs

    def _on_scene_mouse_moved(self, evt: tuple) -> None:
        if not self._rows or self._session is None:
            return
        pos = evt[0]
        target_plot: pg.PlotItem | None = None
        for r in self._rows:
            if r.plot_item.sceneBoundingRect().contains(pos):
                target_plot = r.plot_item
                break
        if target_plot is None:
            return

        mouse_point = target_plot.vb.mapSceneToView(pos)
        self.set_cursor_x(float(mouse_point.x()), emit_signal=True)
