from __future__ import annotations

from pathlib import Path
import re
import polars as pl
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolBar,
    QToolButton,
    QWidget,
)

from telemetry_studio.core.demo_generator import (
    export_sample_aim_csv,
    export_sample_motec_ld,
    export_sample_vbo,
    generate_demo_session,
)
from telemetry_studio.core.models import TelemetrySession
from telemetry_studio.core.sector_analyzer import (
    build_custom_sectors,
    compute_sector_analysis,
    detect_corners_and_straights,
)
from telemetry_studio.importers.base import ImporterError, MissingCompanionFileError
from telemetry_studio.importers.registry import create_default_registry
from telemetry_studio.ui.gg_diagram_widget import GGDiagramWidget
from telemetry_studio.ui.lap_channel_dock import LapChannelDock
from telemetry_studio.ui.math_dialog import MathChannelDialog
from telemetry_studio.ui.plot_workspace import TelemetryPlotWorkspace
from telemetry_studio.ui.sector_dock import SectorAnalysisDock
from telemetry_studio.ui.stats_window import ChannelStatsWindow
from telemetry_studio.ui.track_map_widget import TrackMapWidget


class MainWindow(QMainWindow):
    """All-in-One Motorsport Telemetry Desktop Main Window (Dockable Workspace)."""

    def __init__(self, auto_load_demo: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("Telemetry Studio — Motorsport Analysis Suite v0.2")
        self.resize(1560, 960)
        self.setAcceptDrops(True)

        self.registry = create_default_registry()
        self.session: TelemetrySession | None = None
        self.x_mode: str = "distance"
        self._initial_layout_applied = False
        self.stats_window: ChannelStatsWindow | None = None

        # Keep left and right docks full-height while bottom sector dock sits beneath central charts
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)

        # Central Multi-Row Plot Workspace
        self.plot_workspace = TelemetryPlotWorkspace(self)
        self.plot_workspace.setMinimumWidth(580)
        self.setCentralWidget(self.plot_workspace)

        # Left Dock: Laps & Channels Browser
        self.lap_channel_dock = LapChannelDock(self)
        self.left_dock = QDockWidget("Sessione, Giri && Canali", self)
        self.left_dock.setWidget(self.lap_channel_dock)
        self.left_dock.setMinimumWidth(290)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.left_dock)

        # Right Top Dock: Interactive Track Map
        self.track_map = TrackMapWidget(self)
        self.map_dock = QDockWidget("Mappa Circuito (GPS / Inerziale)", self)
        self.map_dock.setWidget(self.track_map)
        self.map_dock.setMinimumWidth(300)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.map_dock)

        # Right Bottom Dock: G-G Diagram
        self.gg_widget = GGDiagramWidget(self)
        self.gg_dock = QDockWidget("Cerchio di Aderenza (G-G Diagram)", self)
        self.gg_dock.setWidget(self.gg_widget)
        self.gg_dock.setMinimumWidth(300)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.gg_dock)

        # Bottom Center Dock: Automatic Sectors (Corners/Straights), Custom Map Splits & Theoretical Best Lap
        self.sector_widget = SectorAnalysisDock(self)
        self.sector_dock = QDockWidget("Settori (Curve / Rettilinei + Tagli Mappa) — Theoretical Best Lap", self)
        self.sector_dock.setWidget(self.sector_widget)
        self.sector_dock.setMinimumHeight(180)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.sector_dock)

        self._build_menus_and_toolbar()

        # Wire signals
        self.lap_channel_dock.selection_changed.connect(self._sync_all_views)
        self.plot_workspace.cursor_moved.connect(self._on_cursor_moved)
        self.plot_workspace.zoom_range_changed.connect(self._on_plot_zoom_range_changed)
        self.plot_workspace.zoom_reset_requested.connect(lambda: self.track_map.clear_section(emit_signal=False))
        self.track_map.point_selected.connect(self._on_map_point_selected)
        self.track_map.section_selected.connect(self._on_map_section_selected)
        self.track_map.section_cleared.connect(self._on_map_section_cleared)
        self.track_map.custom_splits_changed.connect(self._on_custom_splits_changed)
        self.sector_widget.mode_changed.connect(lambda _: self._refresh_sector_analysis())
        self.sector_widget.edit_splits_toggled.connect(self.track_map.set_edit_splits_mode)
        self.sector_widget.clear_custom_splits_requested.connect(self._on_clear_custom_splits)
        self.sector_widget.sector_clicked.connect(self._on_sector_table_clicked)

        self.statusBar().showMessage(
            "Pronto — Trascina qualsiasi file telemetrico (.csv, .ld, .vbo, .mf4, .blf, .parquet) o usa la Sessione Demo."
        )

        if auto_load_demo:
            self.load_demo_session()

    def _build_menus_and_toolbar(self) -> None:
        toolbar = QToolBar("Barra Ingegneria di Pista", self)
        toolbar.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

        open_btn = QPushButton("📂 Apri Telemetria...")
        open_btn.setObjectName("PrimaryButton")
        open_btn.clicked.connect(self.open_file_dialog)
        toolbar.addWidget(open_btn)

        demo_btn = QPushButton("🏁 Sessione Demo GT3")
        demo_btn.clicked.connect(self.load_demo_session)
        toolbar.addWidget(demo_btn)

        export_samples_btn = QPushButton("💾 Genera File Campione")
        export_samples_btn.setToolTip(
            "Salva file telemetrici reali (.csv, .vbo, .ld/.ldx, .parquet) nella cartella sample_data"
        )
        export_samples_btn.clicked.connect(self.export_sample_files)
        toolbar.addWidget(export_samples_btn)

        toolbar.addSeparator()

        # Preset Workspace Selector (MoTeC i2 style)
        ws_lbl = QLabel("  Workspace: ")
        ws_lbl.setStyleSheet("color: #8b949e; font-weight: 600;")
        toolbar.addWidget(ws_lbl)

        self.workspace_combo = QComboBox()
        self.workspace_combo.addItems(
            [
                "Pilota & Performance",
                "Telaio & Sospensioni",
                "Motore & Temperature",
            ]
        )
        self.workspace_combo.currentIndexChanged.connect(self._apply_workspace_preset)
        toolbar.addWidget(self.workspace_combo)

        toolbar.addSeparator()

        # X-Axis Distance vs Time toggle
        axis_lbl = QLabel("  Asse X: ")
        axis_lbl.setStyleSheet("color: #8b949e; font-weight: 600;")
        toolbar.addWidget(axis_lbl)

        self.axis_combo = QComboBox()
        self.axis_combo.addItems(["Distanza (m)", "Tempo (s)"])
        self.axis_combo.currentIndexChanged.connect(self._on_axis_mode_changed)
        toolbar.addWidget(self.axis_combo)

        self.delta_checkbox = QCheckBox("Mostra Delta-T")
        self.delta_checkbox.setChecked(True)
        self.delta_checkbox.stateChanged.connect(lambda _: self._sync_all_views())
        toolbar.addWidget(self.delta_checkbox)

        toolbar.addSeparator()

        math_btn = QPushButton("🧮 Math Channels...")
        math_btn.clicked.connect(self.open_math_dialog)
        toolbar.addWidget(math_btn)

        stats_btn = QPushButton("📊 Dati Principali")
        stats_btn.setToolTip(
            "Apre la finestra separata con Minimo, Media e Massimo dei dati principali (Temperature, Pressioni, RPM, Velocità)"
        )
        stats_btn.clicked.connect(self.open_stats_window)
        toolbar.addWidget(stats_btn)

        zoom_btn = QPushButton("🔍 Reset Zoom")
        zoom_btn.clicked.connect(self._on_reset_zoom_clicked)
        toolbar.addWidget(zoom_btn)

        png_menu = QMenu(self)
        act_png_all = png_menu.addAction("🖼 Intero Workspace (Tutti i pannelli)...")
        act_png_all.triggered.connect(lambda: self.export_png("workspace"))
        act_png_charts = png_menu.addAction("📈 Solo Grafici Telemetrici...")
        act_png_charts.triggered.connect(lambda: self.export_png("charts"))
        act_png_map = png_menu.addAction("🗺 Solo Mappa Circuito...")
        act_png_map.triggered.connect(lambda: self.export_png("map"))

        png_btn = QToolButton(self)
        png_btn.setText("📷 Esporta PNG")
        png_btn.setToolTip("Salva un'immagine PNG ad alta risoluzione del Workspace, dei Grafici o della Mappa (Ctrl+E)")
        png_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        png_btn.setMenu(png_menu)
        png_btn.clicked.connect(lambda: self.export_png("workspace"))
        toolbar.addWidget(png_btn)

        # Menu Bar (File & Visualizza)
        file_menu = self.menuBar().addMenu("&File")
        act_open = QAction("Apri File Telemetria...", self)
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self.open_file_dialog)
        file_menu.addAction(act_open)

        act_demo = QAction("Carica Sessione Demo GT3", self)
        act_demo.triggered.connect(self.load_demo_session)
        file_menu.addAction(act_demo)

        act_samples = QAction("Esporta File Campione Multi-Formato...", self)
        act_samples.triggered.connect(self.export_sample_files)
        file_menu.addAction(act_samples)

        file_menu.addSeparator()
        export_submenu = file_menu.addMenu("Esporta Immagine PNG")
        act_menu_png_all = QAction("Intero Workspace (PNG)...", self)
        act_menu_png_all.setShortcut("Ctrl+E")
        act_menu_png_all.triggered.connect(lambda: self.export_png("workspace"))
        export_submenu.addAction(act_menu_png_all)
        act_menu_png_charts = QAction("Solo Grafici Telemetrici (PNG)...", self)
        act_menu_png_charts.triggered.connect(lambda: self.export_png("charts"))
        export_submenu.addAction(act_menu_png_charts)
        act_menu_png_map = QAction("Solo Mappa Circuito (PNG)...", self)
        act_menu_png_map.triggered.connect(lambda: self.export_png("map"))
        export_submenu.addAction(act_menu_png_map)

        file_menu.addSeparator()
        act_quit = QAction("Esci", self)
        act_quit.setShortcut("Ctrl+Q")
        act_quit.triggered.connect(self.close)
        file_menu.addAction(act_quit)

        view_menu = self.menuBar().addMenu("&Visualizza")
        act_stats = QAction("Finestra Dati Principali (Min / Media / Max)...", self)
        act_stats.setShortcut("Ctrl+I")
        act_stats.triggered.connect(self.open_stats_window)
        view_menu.addAction(act_stats)
        view_menu.addSeparator()
        view_menu.addAction(self.left_dock.toggleViewAction())
        view_menu.addAction(self.map_dock.toggleViewAction())
        view_menu.addAction(self.gg_dock.toggleViewAction())
        view_menu.addAction(self.sector_dock.toggleViewAction())

    def load_demo_session(self) -> None:
        session = generate_demo_session(rate_hz=100.0)
        self.set_active_session(session)
        self.statusBar().showMessage(
            "Sessione Demo GT3 caricata (5 giri @ 100 Hz — Giro 4 Best Lap evidenziato in viola)."
        )

    def open_file_dialog(self) -> None:
        proj_root = Path(__file__).resolve().parents[3]
        start_dir = str(proj_root / "sample_data") if (proj_root / "sample_data").is_dir() else str(proj_root)
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Apri File Telemetrico Universale",
            start_dir,
            self.registry.qt_file_dialog_filter(),
        )
        if path_str:
            self.load_file_path(Path(path_str))

    def load_file_path(self, path: Path) -> None:
        try:
            session = self.registry.load_file(path)
        except MissingCompanionFileError as need_comp:
            comp_str, _ = QFileDialog.getOpenFileName(
                self,
                str(need_comp),
                str(path.parent),
                need_comp.file_filter,
            )
            if not comp_str:
                return
            try:
                session = self.registry.load_file(path, companion_path=Path(comp_str))
            except Exception as exc:
                QMessageBox.critical(self, "Errore Apertura File", str(exc))
                return
        except ImporterError as exc:
            QMessageBox.warning(self, "Impossibile Importare il File", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Errore Inatteso", f"Errore durante la lettura di '{path.name}':\n{exc}")
            return

        self.set_active_session(session)
        self.statusBar().showMessage(
            f"Caricato '{path.name}' ({session.metadata.source_format}) — "
            f"{len(session.channels)} canali, {len(session.laps)} giri rilevati."
        )

    def set_active_session(self, session: TelemetrySession) -> None:
        self.session = session
        self.plot_workspace.set_highlighted_section(None, auto_zoom=False)
        self.lap_channel_dock.set_session(session)
        self._sync_all_views()

    def _sync_all_views(self) -> None:
        if self.session is None:
            return
        laps = self.lap_channel_dock.get_selected_laps()
        ref_lap = self.lap_channel_dock.get_reference_lap()
        channels = self.lap_channel_dock.get_selected_channels()
        colors = self.lap_channel_dock.get_lap_colors()

        self.plot_workspace.refresh_plots(
            session=self.session,
            selected_laps=laps,
            ref_lap=ref_lap,
            selected_channels=channels,
            lap_colors=colors,
            x_mode=self.x_mode,
            show_delta_t=self.delta_checkbox.isChecked(),
        )
        self.track_map.set_session_and_laps(
            session=self.session,
            selected_laps=laps,
            ref_lap=ref_lap,
            lap_colors=colors,
        )
        self.gg_widget.set_session_and_laps(
            session=self.session,
            selected_laps=laps,
            lap_colors=colors,
        )
        self._refresh_sector_analysis()
        if self.stats_window is not None:
            self.stats_window.set_session_context(self.session, laps)

    def open_stats_window(self) -> None:
        """Open or bring to front the independent Channel Statistics (Min / Mean / Max) window."""
        if self.stats_window is None:
            self.stats_window = ChannelStatsWindow(self)
            self.stats_window.jump_to_peak_requested.connect(self._on_jump_to_stat_peak)
        laps = self.lap_channel_dock.get_selected_laps()
        self.stats_window.set_session_context(self.session, laps)
        self.stats_window.show()
        self.stats_window.raise_()
        self.stats_window.activateWindow()

    def _on_jump_to_stat_peak(self, lap_num: int, dist_m: float) -> None:
        if self.session is None:
            return
        self.track_map.select_point_at_distance(dist_m)
        lap_tag = f"Giro {lap_num} @ " if lap_num > 0 else ""
        self.statusBar().showMessage(f"Cursore posizionato sul picco massimo: {lap_tag}{dist_m:.1f} m")

    def _refresh_sector_analysis(self) -> None:
        if self.session is None:
            self.sector_widget.update_analysis(None, None, {})
            return

        ref_num = self.lap_channel_dock.get_reference_lap()
        ref_lap = self.session.get_lap(ref_num) if ref_num is not None else self.session.get_best_lap()
        track_len = ref_lap.distance_m if ref_lap is not None else 1000.0

        mode = self.sector_widget.current_mode
        custom_splits = self.track_map.get_custom_splits()
        if mode == "custom":
            sectors = build_custom_sectors(track_len, custom_splits)
        else:
            sectors = detect_corners_and_straights(self.session, ref_lap_number=ref_num)

        analysis = compute_sector_analysis(self.session, sectors, mode=mode)
        self.track_map.set_sectors(sectors)
        self.sector_widget.update_analysis(
            session=self.session,
            analysis=analysis,
            lap_colors=self.lap_channel_dock.get_lap_colors(),
            has_custom_splits=bool(custom_splits),
        )

    def _on_custom_splits_changed(self, _splits: list[float]) -> None:
        self._refresh_sector_analysis()

    def _on_clear_custom_splits(self) -> None:
        self.track_map.clear_custom_splits(emit_signal=True)

    def _on_sector_table_clicked(self, d_start_m: float, d_end_m: float) -> None:
        # Exit split-placement mode if active so clicking a sector cleanly highlights & zooms it
        if self.sector_widget.place_splits_btn.isChecked():
            self.sector_widget.set_edit_splits_checked(False)
            self.track_map.set_edit_splits_mode(False)
        self.track_map.select_section_by_distance(d_start_m, d_end_m)

    def _on_axis_mode_changed(self, idx: int) -> None:
        self.x_mode = "distance" if idx == 0 else "time"
        self.plot_workspace.set_highlighted_section(None, auto_zoom=False)
        self._sync_all_views()
        self.track_map.reemit_active_section()

    def _apply_workspace_preset(self, idx: int) -> None:
        if self.session is None:
            return
        preset_canonicals: dict[int, list[str]] = {
            0: ["speed", "throttle", "brake", "rpm", "steer"],
            1: ["speed", "lat_g", "lon_g", "susp_fl", "susp_fr", "susp_rl", "susp_rr"],
            2: ["rpm", "coolant_temp", "oil_temp", "oil_press", "brake_temp", "battery_v"],
        }
        wanted = preset_canonicals.get(idx, [])
        picked: list[str] = []
        for cid in wanted:
            ch = self.session.find_channel_by_canonical(cid)
            if ch is not None and ch.name not in picked:
                picked.append(ch.name)
        if picked:
            self.lap_channel_dock.set_selected_channels(picked)

    def open_math_dialog(self) -> None:
        if self.session is None:
            return
        dlg = MathChannelDialog(self.session, self)
        if dlg.exec() and dlg.created_channel is not None:
            new_ch = dlg.created_channel
            self.session.add_channel(new_ch)
            currently_checked = self.lap_channel_dock.get_selected_channels()
            if new_ch.name not in currently_checked:
                currently_checked.append(new_ch.name)
            self.lap_channel_dock.rebuild_channel_tree(currently_checked)
            self._sync_all_views()
            self.statusBar().showMessage(
                f"Canale matematico '{new_ch.name}' [{new_ch.unit}] creato e aggiunto ai grafici."
            )

    def export_png(self, target: str = "workspace", file_path: Path | None = None) -> Path | None:
        """Export Workspace, Telemetry Charts, or Track Map as a crisp PNG image."""
        target_map: dict[str, tuple[QWidget, str]] = {
            "workspace": (self, "Workspace"),
            "charts": (self.plot_workspace, "Grafici"),
            "map": (self.track_map, "Mappa"),
        }
        widget, suffix_label = target_map.get(target, (self, "Workspace"))

        if file_path is None:
            proj_root = Path(__file__).resolve().parents[3]
            venue_raw = self.session.metadata.venue if self.session is not None else "Session"
            venue_slug = re.sub(r"[^0-9a-zA-Z_-]+", "_", venue_raw).strip("_") or "Session"
            default_name = f"TelemetryStudio_{venue_slug}_{suffix_label}.png"
            chosen_str, _ = QFileDialog.getSaveFileName(
                self,
                f"Esporta {suffix_label} in PNG",
                str(proj_root / default_name),
                "Immagine PNG (*.png)",
            )
            if not chosen_str:
                return None
            out_path = Path(chosen_str)
            if out_path.suffix.lower() != ".png":
                out_path = out_path.with_suffix(".png")
        else:
            out_path = Path(file_path)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        pixmap = widget.grab()
        if not pixmap.save(str(out_path), "PNG"):
            if file_path is None:
                QMessageBox.critical(
                    self,
                    "Errore Esportazione PNG",
                    f"Impossibile salvare l'immagine PNG in:\n{out_path}",
                )
            return None

        self.statusBar().showMessage(f"Immagine PNG salvata con successo: {out_path}")
        return out_path

    def export_sample_files(self) -> None:
        session = self.session if self.session is not None else generate_demo_session()
        proj_root = Path(__file__).resolve().parents[3]
        out_dir = proj_root / "sample_data"
        out_dir.mkdir(parents=True, exist_ok=True)

        csv_p = out_dir / "gt3_session_aim.csv"
        vbo_p = out_dir / "gt3_session_vbox.vbo"
        ld_p = out_dir / "gt3_session_motec.ld"
        pq_p = out_dir / "gt3_session_polars.parquet"

        export_sample_aim_csv(session, csv_p)
        export_sample_vbo(session, vbo_p)
        export_sample_motec_ld(session, ld_p)

        # Also export Parquet tabular file
        first_ch = next(iter(session.channels.values()))
        t_master = first_ch.time
        cols = {"Time": t_master}
        for c in session.channels.values():
            cols[c.name] = c.sample_at(t_master)
        pl.DataFrame(cols).write_parquet(pq_p)

        QMessageBox.information(
            self,
            "File Campione Generati",
            "Creati con successo 4 file telemetrici reali multi-formato in:\n"
            f"{out_dir}\n\n"
            f"• {csv_p.name} (AiM Race Studio CSV con Beacon)\n"
            f"• {vbo_p.name} (Racelogic VBOX GPS/CAN)\n"
            f"• {ld_p.name} + .ldx (MoTeC i2 Binario)\n"
            f"• {pq_p.name} (Apache Parquet ad alta velocità)\n\n"
            "Puoi aprirli subito tramite 'Apri Telemetria' o trascinandoli nella finestra!",
        )

    def _on_cursor_moved(self, x_val: float, lap_times_abs: dict[int, float]) -> None:
        self.lap_channel_dock.update_cursor_readout(lap_times_abs)
        self.track_map.update_cursor_positions(lap_times_abs)
        self.gg_widget.update_cursor_positions(lap_times_abs)
        unit = "m" if self.x_mode == "distance" else "s"
        self.statusBar().showMessage(f"Cursore: {x_val:.2f} {unit}")

    def _on_map_point_selected(self, d_rel_m: float, t_rel_s: float) -> None:
        x_val = d_rel_m if self.x_mode == "distance" else t_rel_s
        lap_times_abs = self.plot_workspace.set_cursor_x(x_val, emit_signal=False)
        self.lap_channel_dock.update_cursor_readout(lap_times_abs)
        self.track_map.update_cursor_positions(lap_times_abs)
        self.gg_widget.update_cursor_positions(lap_times_abs)
        unit = "m" if self.x_mode == "distance" else "s"
        self.statusBar().showMessage(f"Punto mappa selezionato: {x_val:.1f} {unit}")

    def _on_map_section_selected(
        self,
        d_start_m: float,
        d_end_m: float,
        t_start_s: float,
        t_end_s: float,
        should_zoom: bool,
    ) -> None:
        x0, x1 = (d_start_m, d_end_m) if self.x_mode == "distance" else (t_start_s, t_end_s)
        self.plot_workspace.set_highlighted_section((x0, x1), auto_zoom=should_zoom)
        # Position cursor at midpoint of selected section so channel readouts reflect the section
        x_mid = 0.5 * (x0 + x1)
        lap_times_abs = self.plot_workspace.set_cursor_x(x_mid, emit_signal=False)
        self.lap_channel_dock.update_cursor_readout(lap_times_abs)
        self.track_map.update_cursor_positions(lap_times_abs)
        self.gg_widget.update_cursor_positions(lap_times_abs)
        unit = "m" if self.x_mode == "distance" else "s"
        self.statusBar().showMessage(f"Sezione mappa selezionata: {x0:.1f} – {x1:.1f} {unit}")

    def _on_map_section_cleared(self) -> None:
        self.plot_workspace.reset_zoom()
        self.statusBar().showMessage("Selezione sezione mappa rimossa.")

    def _on_reset_zoom_clicked(self) -> None:
        self.track_map.clear_section(emit_signal=False)
        self.plot_workspace.reset_zoom()

    def _on_plot_zoom_range_changed(self, x0: float, x1: float) -> None:
        if self.session is None:
            return
        if self.x_mode == "distance":
            d0, d1 = x0, x1
        else:
            ref_num = self.lap_channel_dock.get_reference_lap()
            ref_lap = self.session.get_lap(ref_num) if ref_num is not None else self.session.get_best_lap()
            if ref_lap is None:
                return
            d_base = float(self.session.distance_at_time(ref_lap.start_time))
            d0 = float(self.session.distance_at_time(min(ref_lap.end_time, ref_lap.start_time + x0))) - d_base
            d1 = float(self.session.distance_at_time(min(ref_lap.end_time, ref_lap.start_time + x1))) - d_base
        self.track_map.preview_section_on_map_only(d0, d1)
        unit = "m" if self.x_mode == "distance" else "s"
        self.statusBar().showMessage(
            f"Zoom grafico: {x0:.1f} – {x1:.1f} {unit} (Doppio click SX = Zoom avanti • Doppio click DX = Reset)"
        )

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._initial_layout_applied:
            self._initial_layout_applied = True
            self.resizeDocks(
                [self.left_dock, self.map_dock],
                [370, 345],
                Qt.Orientation.Horizontal,
            )
            self.resizeDocks(
                [self.map_dock, self.gg_dock],
                [460, 380],
                Qt.Orientation.Vertical,
            )
            self.resizeDocks(
                [self.sector_dock],
                [245],
                Qt.Orientation.Vertical,
            )

    # --- Drag & Drop universal file loading ---
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self.load_file_path(Path(local))
