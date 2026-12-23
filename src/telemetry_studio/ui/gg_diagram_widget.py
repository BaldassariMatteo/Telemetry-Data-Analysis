from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from telemetry_studio.core.models import TelemetrySession


class GGDiagramWidget(QWidget):
    """Motorsport G-G Friction Circle (Lateral G vs Longitudinal G) with live cursor vector."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: TelemetrySession | None = None
        self._selected_laps: list[int] = []
        self._lap_colors: dict[int, str] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setAspectLocked(True)
        self.plot_widget.setMenuEnabled(False)
        self.plot_widget.showGrid(x=True, y=True, alpha=0.2)
        self.plot_widget.setLabel("bottom", "G Laterale (g)", color="#8b949e")
        self.plot_widget.setLabel("left", "G Longitudinale (g)", color="#8b949e")
        layout.addWidget(self.plot_widget)

        self._cursor_dots = pg.ScatterPlotItem(size=12, pen=pg.mkPen("#ffffff", width=1.8))

    def set_session_and_laps(
        self,
        session: TelemetrySession | None,
        selected_laps: list[int],
        lap_colors: dict[int, str],
    ) -> None:
        self._session = session
        self._selected_laps = list(selected_laps)
        self._lap_colors = dict(lap_colors)

        self.plot_widget.clear()
        self._cursor_dots = pg.ScatterPlotItem(size=12, pen=pg.mkPen("#ffffff", width=1.8))

        # Reference concentric grip circles (0.5g, 1.0g, 1.5g, 2.0g)
        theta = np.linspace(0.0, 2.0 * np.pi, 160)
        for radius in (0.5, 1.0, 1.5, 2.0):
            cx = radius * np.cos(theta)
            cy = radius * np.sin(theta)
            self.plot_widget.plot(
                cx,
                cy,
                pen=pg.mkPen("#30363d", width=1, style=Qt.PenStyle.DashLine),
            )
        self.plot_widget.addLine(x=0.0, pen=pg.mkPen("#30363d", width=1))
        self.plot_widget.addLine(y=0.0, pen=pg.mkPen("#30363d", width=1))

        if session is None:
            self.plot_widget.addItem(self._cursor_dots)
            return

        lat_ch = session.find_channel_by_canonical("lat_g")
        lon_ch = session.find_channel_by_canonical("lon_g")
        if lat_ch is None or lon_ch is None:
            self.plot_widget.addItem(self._cursor_dots)
            return

        for lap_num in selected_laps:
            lap = session.get_lap(lap_num)
            if lap is None:
                continue
            # Subsample to ~700 points per lap for crisp scatter rendering
            t_s = np.linspace(lap.start_time, lap.end_time, 700)
            gx = lat_ch.sample_at(t_s)
            gy = lon_ch.sample_at(t_s)
            col = pg.mkColor(lap_colors.get(lap_num, "#00E5FF"))
            col.setAlpha(110)
            scatter = pg.ScatterPlotItem(
                gx,
                gy,
                size=4.5,
                pen=None,
                brush=pg.mkBrush(col),
            )
            self.plot_widget.addItem(scatter)

        self.plot_widget.setXRange(-2.3, 2.3)
        self.plot_widget.setYRange(-2.3, 2.3)
        self.plot_widget.addItem(self._cursor_dots)

    def update_cursor_positions(self, lap_times_abs: dict[int, float]) -> None:
        if self._session is None:
            return
        lat_ch = self._session.find_channel_by_canonical("lat_g")
        lon_ch = self._session.find_channel_by_canonical("lon_g")
        if lat_ch is None or lon_ch is None:
            return

        spots = []
        for lap_num, t_abs in lap_times_abs.items():
            gx = float(lat_ch.sample_at(t_abs))
            gy = float(lon_ch.sample_at(t_abs))
            col = self._lap_colors.get(lap_num, "#00E5FF")
            spots.append({"pos": (gx, gy), "brush": pg.mkBrush(col)})
        self._cursor_dots.setData(spots)
