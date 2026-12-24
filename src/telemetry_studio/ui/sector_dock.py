from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from telemetry_studio.core.models import TelemetrySession
from telemetry_studio.core.sector_analyzer import (
    SectorAnalysisResult,
    TrackSector,
    format_time_mmss,
)
from telemetry_studio.ui.lap_channel_dock import _make_color_swatch_icon
from telemetry_studio.ui.theme import BEST_LAP_HEX


class SectorAnalysisDock(QWidget):
    """Bottom dock showing Automatic Corner/Straight or Custom Map Sectors and Theoretical Best Lap."""

    mode_changed = Signal(str)  # "corners_straights" | "custom"
    edit_splits_toggled = Signal(bool)
    clear_custom_splits_requested = Signal()
    sector_clicked = Signal(float, float)  # (start_dist_m, end_dist_m)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sectors: list[TrackSector] = []
        self._updating = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 6)
        layout.setSpacing(5)

        # Top control & Theoretical Best summary bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        mode_lbl = QLabel("Modalità Settori:")
        mode_lbl.setStyleSheet("color: #8b949e; font-weight: 600;")
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Automatico: Curve & Rettilinei (C / R)", "corners_straights")
        self.mode_combo.addItem("Personalizzato: Tagli su Mappa", "custom")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)

        self.place_splits_btn = QPushButton("📍 Piazza/Rimuovi Tagli su Mappa")
        self.place_splits_btn.setCheckable(True)
        self.place_splits_btn.setToolTip(
            "Attiva per cliccare direttamente sulla Mappa del Circuito e inserire o rimuovere linee di intertempo"
        )
        self.place_splits_btn.toggled.connect(self._on_place_splits_toggled)

        self.clear_splits_btn = QPushButton("🗑 Azzera Tagli")
        self.clear_splits_btn.setEnabled(False)
        self.clear_splits_btn.clicked.connect(self.clear_custom_splits_requested.emit)

        self.summary_banner = QLabel("Theoretical Best: —")
        self.summary_banner.setStyleSheet(
            "background-color: #161b22; border: 1px solid #30363d; border-radius: 5px; padding: 4px 10px;"
        )

        top_bar.addWidget(mode_lbl)
        top_bar.addWidget(self.mode_combo)
        top_bar.addWidget(self.place_splits_btn)
        top_bar.addWidget(self.clear_splits_btn)
        top_bar.addStretch(1)
        top_bar.addWidget(self.summary_banner)
        layout.addLayout(top_bar)

        # Sector split matrix table
        self.table = QTableWidget(0, 3)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self.table.cellClicked.connect(self._on_cell_clicked)
        layout.addWidget(self.table, stretch=1)

    @property
    def current_mode(self) -> str:
        return str(self.mode_combo.currentData())

    def set_edit_splits_checked(self, checked: bool) -> None:
        self.place_splits_btn.blockSignals(True)
        self.place_splits_btn.setChecked(checked)
        self._update_place_btn_style(checked)
        self.place_splits_btn.blockSignals(False)

    def _update_place_btn_style(self, active: bool) -> None:
        if active:
            self.place_splits_btn.setStyleSheet(
                "background-color: #6e40c9; border: 1px solid #b388ff; color: #ffffff; font-weight: 700;"
            )
        else:
            self.place_splits_btn.setStyleSheet("")

    def _on_mode_combo_changed(self, _idx: int) -> None:
        if self._updating:
            return
        mode = self.current_mode
        if mode != "custom" and self.place_splits_btn.isChecked():
            self.set_edit_splits_checked(False)
            self.edit_splits_toggled.emit(False)
        self.clear_splits_btn.setEnabled(mode == "custom")
        self.mode_changed.emit(mode)

    def _on_place_splits_toggled(self, checked: bool) -> None:
        self._update_place_btn_style(checked)
        if checked and self.current_mode != "custom":
            self._updating = True
            self.mode_combo.setCurrentIndex(1)
            self._updating = False
            self.clear_splits_btn.setEnabled(True)
            self.mode_changed.emit("custom")
        self.edit_splits_toggled.emit(checked)

    def update_analysis(
        self,
        session: TelemetrySession | None,
        analysis: SectorAnalysisResult | None,
        lap_colors: dict[int, str],
        has_custom_splits: bool = False,
    ) -> None:
        self.clear_splits_btn.setEnabled(self.current_mode == "custom" and has_custom_splits)
        if session is None or analysis is None or not analysis.sectors:
            self._sectors = []
            self.table.setRowCount(0)
            self.summary_banner.setText("Nessun dato settori disponibile")
            return

        self._sectors = list(analysis.sectors)
        sectors = self._sectors

        # Update Theoretical Best summary banner
        theo_str = format_time_mmss(analysis.theoretical_best_time)
        if analysis.actual_best_time is not None and analysis.actual_best_lap_number is not None:
            real_str = format_time_mmss(analysis.actual_best_time)
            gain = analysis.potential_gain_s
            n_corners = sum(1 for s in sectors if s.kind == "corner")
            n_straights = sum(1 for s in sectors if s.kind == "straight")
            seg_tag = (
                f"<span style='color:#8b949e;'>({n_corners} Curve • {n_straights} Rettilinei)</span> &nbsp;|&nbsp; "
                if analysis.mode == "corners_straights"
                else f"<span style='color:#8b949e;'>({len(sectors)} Settori Mappa)</span> &nbsp;|&nbsp; "
            )
            self.summary_banner.setText(
                f"{seg_tag}"
                f"Best Reale: <b>{real_str}</b> (L{analysis.actual_best_lap_number}) &nbsp;|&nbsp; "
                f"<span style='color:{BEST_LAP_HEX}; font-weight:700;'>★ Theoretical Best: {theo_str}</span> &nbsp;|&nbsp; "
                f"<span style='color:#3fb950; font-weight:700;'>Margine Potenziale: -{gain:.3f}s</span>"
            )
        else:
            self.summary_banner.setText(
                f"<span style='color:{BEST_LAP_HEX}; font-weight:700;'>★ Theoretical Best: {theo_str}</span>"
            )

        # Build columns: [Giro, Totale, Δ Ideale, Sector_1, Sector_2, ...]
        n_cols = 3 + len(sectors)
        n_rows = 1 + len(session.laps)  # Row 0 = THEORETICAL BEST, Rows 1..N = Laps
        self.table.clear()
        self.table.setColumnCount(n_cols)
        self.table.setRowCount(n_rows)

        headers = ["Giro", "Tempo Giro", "Δ Ideale"]
        for s in sectors:
            headers.append(s.name)
        self.table.setHorizontalHeaderLabels(headers)

        bold_font = QFont()
        bold_font.setBold(True)
        purple_fg = QBrush(QColor("#d2a8ff"))
        purple_bg = QBrush(QColor("#2b194d"))

        # Style sector headers with tooltips and color hints (Orange=Corner, Cyan=Straight, Violet=Custom)
        for s_idx, s in enumerate(sectors):
            col_i = 3 + s_idx
            h_item = self.table.horizontalHeaderItem(col_i)
            if h_item is not None:
                kind_it = {"corner": "Curva", "straight": "Rettilineo", "custom": "Settore Personalizzato"}.get(
                    s.kind, "Settore"
                )
                h_item.setToolTip(
                    f"{kind_it} {s.name}: {s.start_dist_m:.0f} – {s.end_dist_m:.0f} m ({s.length_m:.0f} m)\n"
                    "Clicca per evidenziare e ingrandire questo settore su Mappa e Grafici"
                )
                if s.kind == "corner":
                    h_item.setForeground(QBrush(QColor("#ffa657")))
                elif s.kind == "straight":
                    h_item.setForeground(QBrush(QColor("#58a6ff")))
                else:
                    h_item.setForeground(QBrush(QColor(BEST_LAP_HEX)))

        # --- Row 0: THEORETICAL BEST LAP ---
        ideal_name = QTableWidgetItem("★ GIRO IDEALE")
        ideal_name.setForeground(purple_fg)
        ideal_name.setBackground(purple_bg)
        ideal_name.setFont(bold_font)

        ideal_tot = QTableWidgetItem(theo_str)
        ideal_tot.setForeground(purple_fg)
        ideal_tot.setBackground(purple_bg)
        ideal_tot.setFont(bold_font)

        ideal_delta = QTableWidgetItem("OPTIMAL")
        ideal_delta.setForeground(purple_fg)
        ideal_delta.setBackground(purple_bg)
        ideal_delta.setFont(bold_font)

        self.table.setItem(0, 0, ideal_name)
        self.table.setItem(0, 1, ideal_tot)
        self.table.setItem(0, 2, ideal_delta)

        for s_idx, best_t in enumerate(analysis.best_sector_times):
            src_lap = analysis.best_sector_laps[s_idx]
            cell = QTableWidgetItem(f"{best_t:.3f} (L{src_lap})")
            cell.setForeground(purple_fg)
            cell.setBackground(purple_bg)
            cell.setFont(bold_font)
            cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(0, 3 + s_idx, cell)

        # --- Rows 1..N: Individual Laps ---
        for r_offset, lap in enumerate(session.laps, start=1):
            col_hex = lap_colors.get(lap.number, "#e6edf3")
            lap_brush = QBrush(QColor(col_hex))

            lbl = lap.label or f"Lap {lap.number}"
            lap_item = QTableWidgetItem(_make_color_swatch_icon(col_hex), lbl)
            lap_item.setForeground(lap_brush)
            lap_item.setFont(bold_font)

            tot_item = QTableWidgetItem(lap.format_lap_time())
            tot_item.setForeground(lap_brush)
            tot_item.setFont(bold_font)

            diff_ideal = max(0.0, lap.lap_time - analysis.theoretical_best_time)
            d_item = QTableWidgetItem(f"+{diff_ideal:.3f}s" if lap.is_valid else "Out/In")
            d_item.setForeground(QBrush(QColor("#8b949e" if not lap.is_valid else "#c9d1d9")))

            self.table.setItem(r_offset, 0, lap_item)
            self.table.setItem(r_offset, 1, tot_item)
            self.table.setItem(r_offset, 2, d_item)

            splits = analysis.lap_sector_times.get(lap.number, [])
            for s_idx, stime in enumerate(splits):
                if stime < 0.0:
                    s_item = QTableWidgetItem("—")
                    s_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    s_item.setForeground(QBrush(QColor("#484f58")))
                    self.table.setItem(r_offset, 3 + s_idx, s_item)
                    continue
                is_record = (
                    lap.is_valid
                    and s_idx < len(analysis.best_sector_times)
                    and abs(stime - analysis.best_sector_times[s_idx]) <= 1e-6
                )
                s_item = QTableWidgetItem(f"{stime:.3f}")
                s_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if is_record:
                    s_item.setForeground(purple_fg)
                    s_item.setBackground(purple_bg)
                    s_item.setFont(bold_font)
                elif s_idx < len(analysis.best_sector_times):
                    loss = stime - analysis.best_sector_times[s_idx]
                    s_item.setToolTip(f"Distacco dal miglior {sectors[s_idx].name}: +{loss:.3f} s")
                self.table.setItem(r_offset, 3 + s_idx, s_item)

        hh = self.table.horizontalHeader()
        for c in range(n_cols):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.resizeRowsToContents()

    def _on_header_clicked(self, logical_index: int) -> None:
        sec_idx = logical_index - 3
        if 0 <= sec_idx < len(self._sectors):
            sec = self._sectors[sec_idx]
            self.sector_clicked.emit(sec.start_dist_m, sec.end_dist_m)

    def _on_cell_clicked(self, _row: int, col: int) -> None:
        sec_idx = col - 3
        if 0 <= sec_idx < len(self._sectors):
            sec = self._sectors[sec_idx]
            self.sector_clicked.emit(sec.start_dist_m, sec.end_dist_m)
