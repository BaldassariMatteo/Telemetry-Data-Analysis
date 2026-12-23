from __future__ import annotations

import numpy as np
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from telemetry_studio.core.math_engine import PRESET_MATH_CHANNELS, evaluate_math_channel
from telemetry_studio.core.models import Channel, TelemetrySession, sanitize_identifier


class MathChannelDialog(QDialog):
    """Dialog to build, validate, and add custom Math Channels & Butterworth filters."""

    def __init__(self, session: TelemetrySession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Math Channel & Filter Builder")
        self.resize(620, 470)
        self._session = session
        self.created_channel: Channel | None = None

        layout = QVBoxLayout(self)

        # Preset selector
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset Rapido Motorsport:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItem("— Seleziona una formula preimpostata —")
        for p_name, p_unit, p_formula, p_desc in PRESET_MATH_CHANNELS:
            self.preset_combo.addItem(f"{p_name} [{p_unit}] — {p_desc}", (p_name, p_unit, p_formula))
        self.preset_combo.currentIndexChanged.connect(self._on_preset_selected)
        preset_row.addWidget(self.preset_combo, stretch=1)
        layout.addLayout(preset_row)

        form = QFormLayout()
        self.name_edit = QLineEdit("G_Combined")
        self.unit_edit = QLineEdit("g")
        self.formula_edit = QLineEdit("sqrt(Lat_G**2 + Lon_G**2)")
        form.addRow("Nome Canale:", self.name_edit)
        form.addRow("Unità di Misura:", self.unit_edit)
        form.addRow("Formula Vettoriale:", self.formula_edit)
        layout.addLayout(form)

        help_lbl = QLabel(
            "Funzioni disponibili: <code>sqrt(x)</code>, <code>abs(x)</code>, "
            "<code>lowpass(x, cutoff_hz)</code>, <code>derivative(x)</code>, "
            "<code>integral(x)</code>, <code>moving_avg(x, N)</code>, <code>clip(x, min, max)</code>. "
            "Doppio click su un canale sotto per inserirlo nella formula:"
        )
        help_lbl.setWordWrap(True)
        help_lbl.setStyleSheet("color: #8b949e;")
        layout.addWidget(help_lbl)

        self.vars_list = QListWidget()
        for ch_name, ch_obj in session.channels.items():
            ident = sanitize_identifier(ch_name)
            item = QListWidgetItem(f"{ident}   (da '{ch_name}' [{ch_obj.unit}])")
            item.setData(256, ident)
            self.vars_list.addItem(item)
        self.vars_list.itemDoubleClicked.connect(self._insert_variable)
        layout.addWidget(self.vars_list, stretch=1)

        self.preview_label = QLabel("Clicca 'Verifica Anteprima' per controllare min / max / media.")
        self.preview_label.setStyleSheet(
            "background-color: #161b22; border: 1px solid #30363d; border-radius: 5px; padding: 6px;"
        )
        layout.addWidget(self.preview_label)

        btn_row = QHBoxLayout()
        preview_btn = QPushButton("Verifica Anteprima")
        preview_btn.clicked.connect(self._on_preview)
        cancel_btn = QPushButton("Annulla")
        cancel_btn.clicked.connect(self.reject)
        create_btn = QPushButton("Aggiungi Canale")
        create_btn.setObjectName("PrimaryButton")
        create_btn.clicked.connect(self._on_create)
        btn_row.addWidget(preview_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(create_btn)
        layout.addLayout(btn_row)

    def _on_preset_selected(self, idx: int) -> None:
        data = self.preset_combo.itemData(idx)
        if data:
            p_name, p_unit, p_formula = data
            self.name_edit.setText(p_name)
            self.unit_edit.setText(p_unit)
            self.formula_edit.setText(p_formula)

    def _insert_variable(self, item: QListWidgetItem) -> None:
        ident = item.data(256)
        cur = self.formula_edit.text()
        self.formula_edit.setText(f"{cur}{ident}")
        self.formula_edit.setFocus()

    def _evaluate(self) -> Channel | None:
        name = self.name_edit.text().strip()
        unit = self.unit_edit.text().strip()
        formula = self.formula_edit.text().strip()
        if not name or not formula:
            QMessageBox.warning(self, "Dati mancanti", "Inserisci sia il nome del canale sia la formula.")
            return None
        try:
            return evaluate_math_channel(self._session, name=name, unit=unit, formula=formula)
        except Exception as exc:
            QMessageBox.critical(self, "Errore Formula", f"Impossibile calcolare la formula:\n{exc}")
            return None

    def _on_preview(self) -> None:
        ch = self._evaluate()
        if ch is not None:
            vmin = float(np.min(ch.values))
            vmax = float(np.max(ch.values))
            vmean = float(np.mean(ch.values))
            self.preview_label.setText(
                f"<span style='color:#3fb950; font-weight:700;'>✓ Formula valida</span> — "
                f"Campioni: {ch.values.size} @ {ch.sample_rate_hz:.0f} Hz &nbsp;|&nbsp; "
                f"Min: <b>{vmin:.3f}</b> {ch.unit} &nbsp;|&nbsp; "
                f"Media: <b>{vmean:.3f}</b> {ch.unit} &nbsp;|&nbsp; "
                f"Max: <b>{vmax:.3f}</b> {ch.unit}"
            )

    def _on_create(self) -> None:
        ch = self._evaluate()
        if ch is not None:
            self.created_channel = ch
            self.accept()
