from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from telemetry_studio.core.models import TelemetrySession
from telemetry_studio.ui.theme import BEST_LAP_HEX, LAP_COLORS


def _make_color_swatch_icon(color_hex: str, size: int = 14) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QColor("#0d1117"))
    painter.setBrush(QColor(color_hex))
    painter.drawRoundedRect(1, 1, size - 2, size - 2, 3, 3)
    painter.end()
    return QIcon(pix)


class LapChannelDock(QWidget):
    """Left dock containing Session Summary, Multi-Lap Selector Table, and Searchable Channel Tree."""

    selection_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session: TelemetrySession | None = None
        self._updating = False
        self._lap_colors: dict[int, str] = {}
        self._channel_items: dict[str, QTreeWidgetItem] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        self.summary_label = QLabel("Nessuna sessione caricata")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(
            "background-color: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 8px;"
        )
        layout.addWidget(self.summary_label)

        splitter = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(splitter, stretch=1)

        # --- Top half: Laps table ---
        laps_container = QWidget()
        laps_layout = QVBoxLayout(laps_container)
        laps_layout.setContentsMargins(0, 0, 0, 0)
        laps_title = QLabel("GIRI SESSIONE (Spunta = Grafico • Doppio click = Ref • Tasto DX = Colore)")
        laps_title.setStyleSheet("color: #8b949e; font-size: 10.5px; font-weight: 700;")
        laps_layout.addWidget(laps_title)

        self.lap_table = QTableWidget(0, 6)
        self.lap_table.setHorizontalHeaderLabels(["Vis", "Giro", "Tempo", "Δ Best", "Dist", "Ref"])
        self.lap_table.verticalHeader().setVisible(False)
        self.lap_table.setAlternatingRowColors(True)
        self.lap_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.lap_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.lap_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.lap_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.lap_table.customContextMenuRequested.connect(self._on_lap_context_menu)
        hh = self.lap_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.lap_table.itemChanged.connect(self._on_lap_item_changed)
        self.lap_table.cellDoubleClicked.connect(self._on_lap_double_clicked)
        laps_layout.addWidget(self.lap_table)
        splitter.addWidget(laps_container)

        # --- Bottom half: Channels tree ---
        ch_container = QWidget()
        ch_layout = QVBoxLayout(ch_container)
        ch_layout.setContentsMargins(0, 0, 0, 0)
        ch_title = QLabel("CANALI TELEMETRICI")
        ch_title.setStyleSheet("color: #8b949e; font-size: 11px; font-weight: 700;")
        ch_layout.addWidget(ch_title)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filtra canali (es. Speed, Susp, Temp, Math)...")
        self.search_box.textChanged.connect(self._filter_channels)
        ch_layout.addWidget(self.search_box)

        self.channel_tree = QTreeWidget()
        self.channel_tree.setHeaderLabels(["Canale", "Valore", "Unità", "Hz"])
        self.channel_tree.setIndentation(14)
        ch_hdr = self.channel_tree.header()
        ch_hdr.setMinimumSectionSize(38)
        ch_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        ch_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        ch_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        ch_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.channel_tree.itemChanged.connect(self._on_channel_item_changed)
        ch_layout.addWidget(self.channel_tree)
        splitter.addWidget(ch_container)
        splitter.setSizes([240, 420])

    def set_session(
        self,
        session: TelemetrySession,
        default_channels: list[str] | None = None,
    ) -> None:
        self._updating = True
        self._session = session
        self._lap_colors.clear()
        self._channel_items.clear()

        meta = session.metadata
        best = session.get_best_lap()
        best_str = f"Giro {best.number} ({best.format_lap_time()})" if best else "N/D"
        self.summary_label.setText(
            f"<b>{meta.venue}</b> — {meta.vehicle}<br>"
            f"<span style='color:#8b949e;'>Pilota:</span> {meta.driver} &nbsp;|&nbsp; "
            f"<span style='color:#8b949e;'>Formato:</span> {meta.source_format}<br>"
            f"<span style='color:{BEST_LAP_HEX}; font-weight:700;'>Best Lap: {best_str}</span>"
        )

        # Populate laps table
        self.lap_table.setRowCount(len(session.laps))
        best_num = best.number if best else -1
        valid_sorted = sorted(
            [l for l in session.laps if l.is_valid],
            key=lambda l: l.lap_time,
        )
        auto_checked = {l.number for l in valid_sorted[:2]} if valid_sorted else (
            {session.laps[0].number} if session.laps else set()
        )
        if session.reference_lap_number is None and best is not None:
            session.reference_lap_number = best.number

        bold_font = QFont()
        bold_font.setBold(True)

        for row, lap in enumerate(session.laps):
            color_hex = LAP_COLORS[row % len(LAP_COLORS)]
            self._lap_colors[lap.number] = color_hex

            vis_item = QTableWidgetItem("")
            vis_item.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            )
            vis_item.setCheckState(
                Qt.CheckState.Checked if lap.number in auto_checked else Qt.CheckState.Unchecked
            )
            vis_item.setData(Qt.ItemDataRole.UserRole, lap.number)
            vis_item.setBackground(QBrush(QColor(color_hex)))
            self.lap_table.setItem(row, 0, vis_item)

            lbl = lap.label or f"Lap {lap.number}"
            lap_item = QTableWidgetItem(_make_color_swatch_icon(color_hex), lbl)
            lap_item.setFont(bold_font)
            time_item = QTableWidgetItem(lap.format_lap_time())
            time_item.setFont(bold_font)

            # Always color Lap name and Lap time with the EXACT trace color plotted on charts!
            trace_brush = QBrush(QColor(color_hex))
            lap_item.setForeground(trace_brush)
            time_item.setForeground(trace_brush)

            if best is not None and lap.number == best_num:
                delta_str = "★ BEST"
            elif not lap.is_valid:
                delta_str = "Out/In"
            elif best is not None:
                diff = lap.lap_time - best.lap_time
                delta_str = f"{diff:+.3f}s"
            else:
                delta_str = "-"

            delta_item = QTableWidgetItem(delta_str)
            if best is not None and lap.number == best_num:
                delta_item.setForeground(QBrush(QColor(BEST_LAP_HEX)))
                delta_item.setFont(bold_font)

            dist_item = QTableWidgetItem(f"{lap.distance_m:.0f} m")
            is_ref = lap.number == session.reference_lap_number
            ref_item = QTableWidgetItem("REF" if is_ref else "")
            ref_item.setForeground(QBrush(QColor("#58a6ff")))
            ref_item.setFont(bold_font)

            self.lap_table.setItem(row, 1, lap_item)
            self.lap_table.setItem(row, 2, time_item)
            self.lap_table.setItem(row, 3, delta_item)
            self.lap_table.setItem(row, 4, dist_item)
            self.lap_table.setItem(row, 5, ref_item)

        self.rebuild_channel_tree(default_channels)
        self._updating = False

    def _apply_row_color(self, row: int, lap_num: int, color_hex: str) -> None:
        self._updating = True
        self._lap_colors[lap_num] = color_hex
        vis_item = self.lap_table.item(row, 0)
        lap_item = self.lap_table.item(row, 1)
        time_item = self.lap_table.item(row, 2)
        brush = QBrush(QColor(color_hex))
        if vis_item is not None:
            vis_item.setBackground(brush)
        if lap_item is not None:
            lap_item.setIcon(_make_color_swatch_icon(color_hex))
            lap_item.setForeground(brush)
        if time_item is not None:
            time_item.setForeground(brush)
        self._updating = False
        self.selection_changed.emit()

    def _on_lap_context_menu(self, pos: QPoint) -> None:
        row = self.lap_table.rowAt(pos.y())
        if row < 0 or self._session is None:
            return
        vis_item = self.lap_table.item(row, 0)
        if vis_item is None:
            return
        lap_num = int(vis_item.data(Qt.ItemDataRole.UserRole))

        menu = QMenu(self)
        act_color = QAction(f"Cambia colore Giro {lap_num}...", self)
        act_ref = QAction(f"Imposta Giro {lap_num} come Riferimento (REF)", self)
        menu.addAction(act_color)
        menu.addAction(act_ref)

        chosen = menu.exec(self.lap_table.viewport().mapToGlobal(pos))
        if chosen == act_color:
            cur_hex = self._lap_colors.get(lap_num, "#00E5FF")
            col = QColorDialog.getColor(QColor(cur_hex), self, f"Scegli colore per Giro {lap_num}")
            if col.isValid():
                self._apply_row_color(row, lap_num, col.name().upper())
        elif chosen == act_ref:
            self._on_lap_double_clicked(row, 1)

    def rebuild_channel_tree(self, checked_channels: list[str] | None = None) -> None:
        if self._session is None:
            return
        was_updating = self._updating
        self._updating = True

        if checked_channels is None:
            checked_channels = self._pick_initial_channels(self._session)
        checked_set = set(checked_channels)

        self.channel_tree.clear()
        self._channel_items.clear()

        cat_order = ["Driver", "Brakes", "Chassis", "Engine", "Math", "GPS", "Timing", "General"]
        cat_nodes: dict[str, QTreeWidgetItem] = {}

        for ch in self._session.channels.values():
            cat = ch.category if ch.category in cat_order else "General"
            if cat not in cat_nodes:
                c_item = QTreeWidgetItem([cat, "", "", ""])
                c_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                c_item.setForeground(0, QBrush(QColor("#58a6ff")))
                cat_nodes[cat] = c_item

            item = QTreeWidgetItem(
                [ch.name, "-", ch.unit, f"{ch.sample_rate_hz:.0f}" if ch.sample_rate_hz else ""]
            )
            item.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            )
            item.setCheckState(
                0, Qt.CheckState.Checked if ch.name in checked_set else Qt.CheckState.Unchecked
            )
            cat_nodes[cat].addChild(item)
            self._channel_items[ch.name] = item

        for cat in cat_order:
            if cat in cat_nodes:
                self.channel_tree.addTopLevelItem(cat_nodes[cat])
                cat_nodes[cat].setExpanded(True)

        self._updating = was_updating

    @staticmethod
    def _pick_initial_channels(session: TelemetrySession) -> list[str]:
        preferred_canonicals = ["speed", "throttle", "brake", "rpm", "gear", "steer"]
        picked: list[str] = []
        for cid in preferred_canonicals:
            ch = session.find_channel_by_canonical(cid)
            if ch is not None and ch.name not in picked:
                picked.append(ch.name)
        if not picked:
            picked = list(session.channels.keys())[:4]
        return picked[:5]

    def get_lap_colors(self) -> dict[int, str]:
        return dict(self._lap_colors)

    def get_selected_laps(self) -> list[int]:
        selected: list[int] = []
        for row in range(self.lap_table.rowCount()):
            item = self.lap_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                selected.append(int(item.data(Qt.ItemDataRole.UserRole)))
        return selected

    def get_reference_lap(self) -> int | None:
        if self._session is None:
            return None
        return self._session.reference_lap_number

    def get_selected_channels(self) -> list[str]:
        return [
            name
            for name, item in self._channel_items.items()
            if item.checkState(0) == Qt.CheckState.Checked
        ]

    def set_selected_channels(self, names: list[str]) -> None:
        self._updating = True
        target = set(names)
        for ch_name, item in self._channel_items.items():
            item.setCheckState(
                0, Qt.CheckState.Checked if ch_name in target else Qt.CheckState.Unchecked
            )
        self._updating = False
        self.selection_changed.emit()

    def update_cursor_readout(self, lap_times_abs: dict[int, float]) -> None:
        if self._session is None or not lap_times_abs:
            return
        ref_num = self._session.reference_lap_number
        target_t = lap_times_abs.get(ref_num) if ref_num in lap_times_abs else next(iter(lap_times_abs.values()))
        self._updating = True
        for ch_name, item in self._channel_items.items():
            ch = self._session.channels.get(ch_name)
            if ch is not None:
                val = float(ch.sample_at(target_t))
                item.setText(1, f"{val:.2f}")
        self._updating = False

    def _on_lap_item_changed(self, _item: QTableWidgetItem) -> None:
        if not self._updating:
            self.selection_changed.emit()

    def _on_channel_item_changed(self, _item: QTreeWidgetItem, _col: int) -> None:
        if not self._updating:
            self.selection_changed.emit()

    def _on_lap_double_clicked(self, row: int, _col: int) -> None:
        if self._session is None:
            return
        vis_item = self.lap_table.item(row, 0)
        if vis_item is None:
            return
        new_ref = int(vis_item.data(Qt.ItemDataRole.UserRole))
        self._session.reference_lap_number = new_ref
        self._updating = True
        for r in range(self.lap_table.rowCount()):
            r_num = int(self.lap_table.item(r, 0).data(Qt.ItemDataRole.UserRole))
            self.lap_table.item(r, 5).setText("REF" if r_num == new_ref else "")
        vis_item.setCheckState(Qt.CheckState.Checked)
        self._updating = False
        self.selection_changed.emit()

    def _filter_channels(self, query: str) -> None:
        q = query.strip().lower()
        for i in range(self.channel_tree.topLevelItemCount()):
            cat_item = self.channel_tree.topLevelItem(i)
            visible_children = 0
            for j in range(cat_item.childCount()):
                child = cat_item.child(j)
                match = (not q) or (q in child.text(0).lower()) or (q in cat_item.text(0).lower())
                child.setHidden(not match)
                if match:
                    visible_children += 1
            cat_item.setHidden(visible_children == 0)
