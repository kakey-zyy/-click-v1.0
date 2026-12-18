from __future__ import annotations

import sys
import traceback

if __name__ == "__main__" and "--self-check" in sys.argv:
    from test_ui import run

    try:
        raise SystemExit(run())
    except Exception:
        if sys.stderr:
            traceback.print_exc()
        elif getattr(sys, "frozen", False):
            from pathlib import Path

            Path(sys.executable).with_suffix(".self-check.log").write_text(
                traceback.format_exc(), encoding="utf8"
            )
        raise SystemExit(1)

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from app import __version__, i18n, preferences, winapi
from app.ui import theme
from app.ui.main_window import MainWindow, build_app_icon


def main() -> int:
    winapi.set_dpi_awareness()

    app = QApplication(sys.argv)
    i18n.set_language(preferences.load().get("language", "zh"))
    app.setApplicationName("安可click")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("FoxholeClicker")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setWindowIcon(build_app_icon(64))
    theme.apply_theme(app)

    def _excepthook(exc_type, exc_value, exc_tb):
        try:
            traceback.print_exception(exc_type, exc_value, exc_tb)
        except Exception:
            pass
        try:
            QMessageBox.critical(
                None,
                "安可click",
                "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
            )
        except Exception:
            pass

    sys.excepthook = _excepthook

    app.main_window = window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
