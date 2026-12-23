from __future__ import annotations

import sys
from PySide6.QtWidgets import QApplication

from telemetry_studio.ui.main_window import MainWindow
from telemetry_studio.ui.theme import DARK_MOTORSPORT_QSS


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Telemetry Studio")
    app.setOrganizationName("Motorsport Engineering")
    app.setStyleSheet(DARK_MOTORSPORT_QSS)

    window = MainWindow(auto_load_demo=True)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
