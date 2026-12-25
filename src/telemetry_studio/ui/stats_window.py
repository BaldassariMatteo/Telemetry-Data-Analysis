from __future__ import annotations

from pathlib import Path
import re
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from telemetry_studio.core.models import TelemetrySession
from telemetry_studio.core.stats_analyzer import ChannelStatRow, compute_channel_statistics


def _fmt_num(val: float) -> str:
    av = abs(val)
    if av >= 1000.0:
        return f"{val:.1f}"
    if av >= 10.0:
        return f"{val:.2f}"
    return f"{val:.3f}"


class _KpiCard(QFrame):
    """Compact motorsport KPI summary card showing Min / Mean / Max for a vital parameter."""

    def __init__(self, title: str, accent_hex: str = "#58a6ff", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._accent = accent_hex
        self.setStyleSheet(
            "QFrame { background-color: #161b22; border: 1px solid #30363d; border-radius: 6px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(3)

        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet(
            f"color: {accent_hex}; font-size: 11px; font-weight: 700; border: none;"
        )
        self.main_lbl = QLabel("—")
        self.main_lbl.setStyleSheet(
            "color: #f0f6fc; font-size: 15px; font-weight: 700; border: none;"
        )
        self.sub_lbl = QLabel("Min: —  |  Media: —  |  Max: —")
        self.sub_lbl.setStyleSheet("color: #8b949e; font-size: 11px; border: none;")

        lay.addWidget(self.title_lbl)
        lay.addWidget(self.main_lbl)
        lay.addWidget(self.sub_lbl)

    def set_stat(self, row: ChannelStatRow | None, highlight: str = "max") -> None:
        if row is None:
            self.main_lbl.setText("N/D")
            self.sub_lbl.setText("Canale non presente nella sessione")
            return
        u = f" {row.unit}" if row.unit else ""
        if highlight == "min":
            primary = f"Min: {_fmt_num(row.min_val)}{u}"
        elif highlight == "mean":
            primary = f"Media: {_fmt_num(row.mean_val)}{u}"
        else:
            primary = f"Max: {_fmt_num(row.max_val)}{u}"
        self.main_lbl.setText(f"{primary}  <span style='color:#8b949e; font-size:11px;'>({row.name})</span>")
        self.sub_lbl.setText(
            f"<span style='color:#58a6ff;'>Min: {_fmt_num(row.min_val)}</span> &nbsp;•&nbsp; "
            f"<span style='color:#e6edf3;'>Media: {_fmt_num(row.mean_val)}</span> &nbsp;•&nbsp; "
            f"<span style='color:#ffa657;'>Max: {_fmt_num(row.max_val)}{u}</span>"
        )


class ChannelStatsWindow(QWidget):
    """Independent top-level window displaying Min, Mean, Max, and Peak Location for telemetry channels."""

    # Emits (lap_number_or_0, distance_m) when user double-clicks a row to jump to peak location
    jump_to_peak_requested = Signal(int, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Telemetry Studio — Report Dati Principali & Statistiche (Min / Media / Max)")
        self.resize(1040, 720)

        self._session: TelemetrySession | None = None
        self._selected_laps_from_main: list[int] = []
        self._current_rows: list[ChannelStatRow] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(10)

        # --- Top Header & Filter Controls ---
        ctrl_bar = QHBoxLayout()
        ctrl_bar.setSpacing(8)

        self.session_lbl = QLabel("Nessuna sessione")
        self.session_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #f0f6fc;")
        ctrl_bar.addWidget(self.session_lbl)
        ctrl_bar.addStretch(1)

        ctrl_bar.addWidget(QLabel("Ambito:"))
        self.scope_combo = QComboBox()
        self.scope_combo.currentIndexChanged.connect(self._recompute_and_populate)
        ctrl_bar.addWidget(self.scope_combo)

        ctrl_bar.addWidget(QLabel("Mostra:"))
        self.filter_mode_combo = QComboBox()
        self.filter_mode_combo.addItem("⭐ Dati Principali (Motore, Temp, Prestazioni)", True)
        self.filter_mode_combo.addItem("📋 Tutti i Canali della Sessione", False)
        self.filter_mode_combo.currentIndexChanged.connect(self._recompute_and_populate)
        ctrl_bar.addWidget(self.filter_mode_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Cerca canale (es. Oil, Water, RPM, Susp)...")
        self.search_edit.setMinimumWidth(210)
        self.search_edit.textChanged.connect(self._apply_text_search)
        ctrl_bar.addWidget(self.search_edit)

        csv_btn = QPushButton("📄 Esporta Report CSV")
        csv_btn.clicked.connect(self.export_csv_report)
        ctrl_bar.addWidget(csv_btn)

        png_btn = QPushButton("📷 Salva PNG")
        png_btn.clicked.connect(self.export_window_png)
        ctrl_bar.addWidget(png_btn)

        root.addLayout(ctrl_bar)

        # --- Vital Motorsport KPI Cards (2x3 Grid) ---
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(8)
        self.card_speed = _KpiCard("🏎 VELOCITÀ", "#00E5FF")
        self.card_rpm = _KpiCard("⚙ REGIME MOTORE (RPM)", "#FFB300")
        self.card_water = _KpiCard("🌡 TEMPERATURA RAFFREDDAMENTO", "#388BFD")
        self.card_oil_t = _KpiCard("🔥 TEMPERATURA OLIO", "#FF7B72")
        self.card_oil_p = _KpiCard("💧 PRESSIONE OLIO (Min critica)", "#79C0FF")
        self.card_batt_g = _KpiCard("⚡ BATTERIA / G LATERALE", "#D2A8FF")

        kpi_grid.addWidget(self.card_speed, 0, 0)
        kpi_grid.addWidget(self.card_rpm, 0, 1)
        kpi_grid.addWidget(self.card_water, 0, 2)
        kpi_grid.addWidget(self.card_oil_t, 1, 0)
        kpi_grid.addWidget(self.card_oil_p, 1, 1)
        kpi_grid.addWidget(self.card_batt_g, 1, 2)
        root.addLayout(kpi_grid)

        # --- Detailed Categorized Min / Mean / Max Tree Table ---
        hint_lbl = QLabel(
            "Statistiche divise per categoria • <b>Doppio click su una riga</b> per posizionare il cursore dei grafici e della mappa sul punto di Massimo."
        )
        hint_lbl.setStyleSheet("color: #8b949e; font-size: 11px;")
        root.addWidget(hint_lbl)

        self.tree = QTreeWidget()
        self.tree.setAlternatingRowColors(True)
        self.tree.setHeaderLabels(
            [
                "Canale",
                "Unità",
                "Minimo",
                "Media",
                "Massimo",
                "Escursione (Δ)",
                "Posizione Picco Max",
            ]
        )
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col_i in range(1, 7):
            hdr.setSectionResizeMode(col_i, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        root.addWidget(self.tree, stretch=1)

    def set_session_context(
        self,
        session: TelemetrySession | None,
        selected_laps: list[int],
    ) -> None:
        self._session = session
        self._selected_laps_from_main = list(selected_laps)

        prev_data = self.scope_combo.currentData()
        self.scope_combo.blockSignals(True)
        self.scope_combo.clear()

        if session is not None:
            meta = session.metadata
            self.session_lbl.setText(f"{meta.venue} — {meta.vehicle} ({len(session.channels)} canali)")
            self.scope_combo.addItem("Intera Sessione", ("all", None))
            if selected_laps:
                laps_str = ", ".join(f"L{n}" for n in selected_laps)
                self.scope_combo.addItem(f"Giri Selezionati ({laps_str})", ("selected", list(selected_laps)))
            best = session.get_best_lap()
            if best is not None:
                self.scope_combo.addItem(
                    f"★ Best Lap — Giro {best.number} ({best.format_lap_time()})",
                    ("best", [best.number]),
                )
            for lap in session.laps:
                lbl = lap.label or f"Lap {lap.number}"
                self.scope_combo.addItem(f"{lbl} ({lap.format_lap_time()})", (f"lap_{lap.number}", [lap.number]))

            # Restore comparable selection if possible
            restored = False
            if isinstance(prev_data, tuple) and len(prev_data) == 2:
                for idx in range(self.scope_combo.count()):
                    cur_d = self.scope_combo.itemData(idx)
                    if isinstance(cur_d, tuple) and cur_d[0] == prev_data[0]:
                        self.scope_combo.setCurrentIndex(idx)
                        restored = True
                        break
            if not restored and best is not None and len(session.laps) > 1:
                # Default to "Intera Sessione" so peak temperatures across the whole run are immediately visible
                self.scope_combo.setCurrentIndex(0)
        else:
            self.session_lbl.setText("Nessuna sessione caricata")

        self.scope_combo.blockSignals(False)
        self._recompute_and_populate()

    def _recompute_and_populate(self) -> None:
        self.tree.clear()
        self._current_rows = []
        if self._session is None:
            return

        scope_data = self.scope_combo.currentData()
        lap_nums: list[int] | None = None
        if isinstance(scope_data, tuple) and len(scope_data) == 2:
            lap_nums = scope_data[1]

        only_ess = bool(self.filter_mode_combo.currentData())
        all_stats = compute_channel_statistics(self._session, lap_numbers=lap_nums, only_essential=False)
        by_canonical: dict[str, ChannelStatRow] = {}
        for r in all_stats:
            if r.canonical_id and r.canonical_id not in by_canonical:
                by_canonical[r.canonical_id] = r

        # Update top 6 KPI cards from full stats lookup
        self.card_speed.set_stat(by_canonical.get("speed"), highlight="max")
        self.card_rpm.set_stat(by_canonical.get("rpm"), highlight="max")
        self.card_water.set_stat(by_canonical.get("coolant_temp"), highlight="max")
        self.card_oil_t.set_stat(by_canonical.get("oil_temp"), highlight="max")
        self.card_oil_p.set_stat(by_canonical.get("oil_press"), highlight="min")
        batt_or_g = by_canonical.get("battery_v") or by_canonical.get("lat_g")
        self.card_batt_g.set_stat(
            batt_or_g,
            highlight="min" if (batt_or_g and batt_or_g.canonical_id == "battery_v") else "max",
        )

        rows = [r for r in all_stats if r.is_essential] if only_ess else all_stats
        if only_ess and len(rows) < 3:
            rows = all_stats
        self._current_rows = rows

        cat_order = ["Engine", "Driver", "Brakes", "Chassis", "Math", "GPS", "Timing", "General"]
        cat_labels = {
            "Engine": "🌡 Motore, Temperature & Pressioni",
            "Driver": "🏎 Pilota & Prestazioni",
            "Brakes": "🛑 Impianto Frenante",
            "Chassis": "🔧 Telaio, G-Force & Sospensioni",
            "Math": "🧮 Canali Matematici",
            "GPS": "🛰 GPS",
            "Timing": "⏱ Cronometraggio",
            "General": "📋 Altri Canali",
        }
        cat_nodes: dict[str, QTreeWidgetItem] = {}

        bold_font = QFont()
        bold_font.setBold(True)
        min_brush = QBrush(QColor("#58a6ff"))
        mean_brush = QBrush(QColor("#e6edf3"))
        max_brush = QBrush(QColor("#ffa657"))
        muted_brush = QBrush(QColor("#8b949e"))

        for r in rows:
            cat = r.category if r.category in cat_order else "General"
            if cat not in cat_nodes:
                c_node = QTreeWidgetItem([cat_labels.get(cat, cat), "", "", "", "", "", ""])
                c_node.setForeground(0, QBrush(QColor("#58a6ff")))
                c_node.setFont(0, bold_font)
                cat_nodes[cat] = c_node

            loc_str = (
                f"Giro {r.lap_at_max} @ {r.dist_at_max_m:.0f} m"
                if r.lap_at_max is not None
                else f"t = {r.time_at_max:.1f} s"
            )
            item = QTreeWidgetItem(
                [
                    r.name,
                    r.unit,
                    _fmt_num(r.min_val),
                    _fmt_num(r.mean_val),
                    _fmt_num(r.max_val),
                    _fmt_num(r.span_val),
                    loc_str,
                ]
            )
            item.setForeground(1, muted_brush)
            item.setForeground(2, min_brush)
            item.setForeground(3, mean_brush)
            item.setForeground(4, max_brush)
            item.setForeground(5, muted_brush)
            item.setForeground(6, muted_brush)
            item.setFont(2, bold_font)
            item.setFont(3, bold_font)
            item.setFont(4, bold_font)
            for c_i in (2, 3, 4, 5):
                item.setTextAlignment(c_i, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setData(0, Qt.ItemDataRole.UserRole, (r.lap_at_max or 0, r.dist_at_max_m))
            cat_nodes[cat].addChild(item)

        for cat in cat_order:
            if cat in cat_nodes:
                self.tree.addTopLevelItem(cat_nodes[cat])
                cat_nodes[cat].setExpanded(True)

        self._apply_text_search(self.search_edit.text())

    def _apply_text_search(self, query: str) -> None:
        q = query.strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            cat_item = self.tree.topLevelItem(i)
            vis = 0
            for j in range(cat_item.childCount()):
                ch_item = cat_item.child(j)
                match = (
                    (not q)
                    or (q in ch_item.text(0).lower())
                    or (q in ch_item.text(1).lower())
                    or (q in cat_item.text(0).lower())
                )
                ch_item.setHidden(not match)
                if match:
                    vis += 1
            cat_item.setHidden(vis == 0)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(payload, tuple) and len(payload) == 2:
            lap_num, dist_m = payload
            self.jump_to_peak_requested.emit(int(lap_num), float(dist_m))

    def export_csv_report(self, file_path: Path | None = None) -> Path | None:
        if not self._current_rows:
            return None
        if file_path is None:
            proj_root = Path(__file__).resolve().parents[3]
            venue = self._session.metadata.venue if self._session else "Session"
            slug = re.sub(r"[^0-9a-zA-Z_-]+", "_", venue).strip("_") or "Session"
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                "Esporta Statistiche Canali in CSV",
                str(proj_root / f"Report_Statistiche_{slug}.csv"),
                "CSV Report (*.csv)",
            )
            if not chosen:
                return None
            out_path = Path(chosen)
        else:
            out_path = Path(file_path)

        lines = ["Category,Channel,Unit,Min,Mean,Max,Span,Peak_Lap,Peak_Distance_m"]
        for r in self._current_rows:
            lap_tag = str(r.lap_at_max) if r.lap_at_max is not None else ""
            lines.append(
                f'"{r.category}","{r.name}","{r.unit}",{r.min_val:.6f},{r.mean_val:.6f},'
                f"{r.max_val:.6f},{r.span_val:.6f},{lap_tag},{r.dist_at_max_m:.2f}"
            )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return out_path

    def export_window_png(self, file_path: Path | None = None) -> Path | None:
        if file_path is None:
            proj_root = Path(__file__).resolve().parents[3]
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                "Salva Finestra Statistiche in PNG",
                str(proj_root / "TelemetryStudio_Statistiche.png"),
                "Immagine PNG (*.png)",
            )
            if not chosen:
                return None
            out_path = Path(chosen)
        else:
            out_path = Path(file_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.grab().save(str(out_path), "PNG"):
            if file_path is None:
                QMessageBox.critical(self, "Errore PNG", f"Impossibile salvare {out_path}")
            return None
        return out_path
