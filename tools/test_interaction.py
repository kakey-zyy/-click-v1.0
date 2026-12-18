import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os, sys, tempfile

os.environ["QT_QPA_PLATFORM"] = "windows"
tmp = tempfile.TemporaryDirectory()
os.environ["FOXHOLE_CLICKER_DATA"] = tmp.name
from PySide6.QtWidgets import QApplication
from app import preferences

preferences.save(language="zh")
from app.i18n import set_language

set_language(preferences.load()["language"])
from app.ui import theme
from app.ui.main_window import MainWindow
from app import winapi
from app.hotkeys import HotkeyManager

HotkeyManager.rebind = lambda *args: None
winapi.list_windows = lambda: []
app = QApplication([])
app.setStyle("Fusion")
theme.apply_theme(app, "kraft")
Path("build").mkdir(exist_ok=True)
window = MainWindow()
window.resize(1300, 820)
from PySide6.QtCore import Qt

window.setAttribute(Qt.WA_DontShowOnScreen)
window.show()


def snap(widget, name):
    for _ in range(4):
        app.processEvents()
    print(name, widget.size(), widget.minimumSizeHint())
    widget.grab().save("build/" + name + ".png")


window._set_mode("workflow")
w = window.workflow_page
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QListWidget, QInputDialog
from types import SimpleNamespace
from unittest.mock import patch
from app.workspace import SyncConfig

canvas = w.flow_page.canvas
w.flow_page.canvas.select_node(w.current().nodes[1].id)
edge = next(iter(canvas._edge_items.values()))
edge.setSelected(True)
assert edge.shape().contains(edge.path().pointAtPercent(0.5))
snap(window, "finalworkflow")
window._set_mode("sync")
page = window.sync_page
with patch.object(QInputDialog, "getText", return_value=("ctrl+alt+p", True)):
    page.pause_key.click()
assert SyncConfig.from_dict(window.workspace.sync.to_dict()).pause_key == "ctrl+alt+p"
page._engine._running = True
page._on_engine_state(True)
window._on_hotkey("sync_pause")
assert page._engine.paused
snap(window, "finalsync")
window._on_hotkey("sync_pause")
assert not page._engine.paused
page._engine._running = False
page._on_engine_state(False)
window._set_mode("click")
winapi.list_windows = lambda: [
    SimpleNamespace(hwnd=h, title=str(h), class_name="test") for h in (12301, 12302)
]


def choose():
    d = app.activeModalWidget()
    v = d.findChild(QListWidget)
    for i in range(v.count()):
        v.item(i).setCheckState(Qt.Checked)
    d.accept()


with patch.object(winapi, "is_window", return_value=True):
    QTimer.singleShot(50, choose)
    window.choose_targets.click()
    print(page.selected_hwnds(), window.workspace.sync.enabled)
    assert page.selected_hwnds() == [12301, 12302] and window.workspace.sync.enabled
window.close()
