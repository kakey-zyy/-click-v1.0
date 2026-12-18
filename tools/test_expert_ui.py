"""Check the professional workspace with legacy preferences and all palettes."""
import os
import tempfile

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication, QPushButton, QToolTip


def run():
    with tempfile.TemporaryDirectory() as data:
        os.environ["FOXHOLE_CLICKER_DATA"] = data
        from app import preferences, winapi
        from app.hotkeys import HotkeyManager
        from app.ui import theme
        from app.ui.main_window import MainWindow, SettingsDialog
        from app.ui.projection import Layer, QRect
        app = QApplication([])
        app.setStyle("Fusion")
        preferences.save(simple_mode=True)
        theme.apply_theme(app)
        HotkeyManager.rebind = lambda *args: None
        winapi.list_windows = lambda: []
        w = MainWindow()
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.resize(1200, 760)
        w.show()
        app.processEvents()
        assert w.stack.count() == 5
        assert not hasattr(SettingsDialog(w, "f8", "f9", 300, True), "mode_group")
        assert w.credit.isVisible()
        for mode, button in w._mode_buttons.items():
            button.click()
            app.processEvents()
            assert w._mode == mode and w.page_title.text() == button.text()
            assert w.centralWidget().widget().width() == 1200
        p = w.projection
        x = Layer("Test", "Test", (0, 0, 0), QRect(0, 0, 480, 270), paused=True)
        p.layers.append(x)
        p.rebuild(x)
        _, visible, pause = p.rows[x]
        assert visible.toolTip() == "隐藏画面" and pause.toolTip() == "继续捕获"
        visible.click()
        assert visible.toolTip() == "显示画面"
        visible.click()
        assert visible.toolTip() == "隐藏画面"
        for i in range(len(theme.THEMES)):
            w.theme_combo.setCurrentIndex(i)
            app.processEvents()
            icons = [b for b in w.findChildren(QPushButton) if b.property("glyph")]
            assert len(icons) >= 25
            for b in icons:
                assert not b.icon().isNull() and b.toolTip() and b.accessibleName()
            for b in (w.settings_btn, visible, pause):
                pt = b.rect().center()
                QApplication.sendEvent(b, QHelpEvent(QEvent.ToolTip, pt, b.mapToGlobal(pt)))
                assert QToolTip.text() == b.toolTip(), (b.toolTip(), QToolTip.text())
                QToolTip.hideText()
        print(len(icons), "icon controls OK")
        w.close()


if __name__ == "__main__":
    run()
