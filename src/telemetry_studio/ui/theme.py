from __future__ import annotations

# Distinct high-contrast colors for overlaid telemetry laps
LAP_COLORS: list[str] = [
    "#00E5FF",  # Cyan
    "#FFB300",  # Motorsport Amber
    "#FF4081",  # Neon Magenta
    "#00E676",  # Racing Emerald Green
    "#FF5252",  # Coral Red
    "#448AFF",  # Electric Blue
    "#E040FB",  # Bright Violet
    "#FFD740",  # Signal Yellow
]

BEST_LAP_HEX = "#B388FF"  # Motorsport Purple for fastest lap


DARK_MOTORSPORT_QSS = """
QMainWindow, QWidget {
    background-color: #0d1117;
    color: #e6edf3;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 12px;
}

QDockWidget {
    titlebar-close-icon: none;
    font-weight: 600;
    color: #c9d1d9;
}

QDockWidget::title {
    background-color: #161b22;
    padding: 6px 10px;
    border-bottom: 1px solid #30363d;
    border-top: 1px solid #21262d;
}

QToolBar {
    background-color: #161b22;
    border-bottom: 1px solid #30363d;
    spacing: 4px;
    padding: 3px 6px;
}

QPushButton, QToolButton {
    background-color: #21262d;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 5px;
    padding: 4px 8px;
    font-weight: 600;
}

QPushButton:hover, QToolButton:hover {
    background-color: #30363d;
    border-color: #58a6ff;
}

QPushButton:pressed, QToolButton:pressed {
    background-color: #1f6feb;
}

QPushButton#PrimaryButton {
    background-color: #1f6feb;
    border-color: #388bfd;
    color: #ffffff;
}

QPushButton#PrimaryButton:hover {
    background-color: #388bfd;
}

QComboBox, QLineEdit {
    background-color: #0d1117;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 4px;
    padding: 4px 8px;
}

QComboBox:hover, QLineEdit:focus {
    border-color: #58a6ff;
}

QTableWidget, QTreeWidget, QListWidget {
    background-color: #0d1117;
    alternate-background-color: #131820;
    border: 1px solid #21262d;
    gridline-color: #21262d;
    selection-background-color: #1c2533;
}

QHeaderView::section {
    background-color: #161b22;
    color: #8b949e;
    font-weight: 600;
    padding: 5px 6px;
    border: none;
    border-right: 1px solid #21262d;
    border-bottom: 1px solid #30363d;
}

QStatusBar {
    background-color: #161b22;
    color: #8b949e;
    border-top: 1px solid #30363d;
}

QGroupBox {
    border: 1px solid #30363d;
    border-radius: 6px;
    margin-top: 8px;
    padding-top: 10px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #58a6ff;
}
"""
