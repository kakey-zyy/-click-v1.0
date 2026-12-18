"""Offline UI regression checks, using isolated data and Windows fonts."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path


def run():
    with tempfile.TemporaryDirectory() as folder:
        os.environ["FOXHOLE_CLICKER_DATA"] = folder
        from PySide6.QtCore import QEvent, Qt, QTimer
        from PySide6.QtWidgets import (
            QAbstractButton,
            QApplication,
            QLabel,
            QTabWidget,
        )

        from app import preferences, storage, winapi
        from app.automation.flow import NODE_DEFS
        from app.hotkeys import HotkeyManager
        from app.i18n import set_language, tr
        from app.keycodes import blocked_codes
        from app.scripting.convert import flow_to_script, script_to_flow
        from app.scripting.parser import parse_script
        from app.ui import theme
        from app.ui.key_picker import TOKENS, KeyPicker
        from app.ui.main_window import MainWindow
        from app.workspace import SyncConfig

        assert str(preferences.DATA_DIR) == folder
        app = QApplication([])
        app.setStyle("Fusion")
        app.setQuitOnLastWindowClosed(False)
        errors = []

        def report(t, v, b):
            errors.append("".join(traceback.format_exception(t, v, b)))

        sys.excepthook = report
        # No global shortcut registration, capture or input to real apps.
        HotkeyManager.rebind = lambda *args: None
        winapi.list_windows = lambda: []

        def tick():
            for _ in range(4):
                app.processEvents()
            if errors:
                raise AssertionError(errors)

        from app.project_io import load_project, save_package, reader_source
        from app.automation.ocr import recognize
        from winrt.windows.media.ocr import OcrEngine
        import cv2, numpy as np, io, zipfile

        with zipfile.ZipFile(io.BytesIO(reader_source())) as archive:
            assert "LCA-Reader/LICENSE" in archive.namelist()
        if getattr(sys, "frozen", False):
            sample = load_project(Path(sys._MEIPASS) / "reader-sample.lca")
            assert sample.flow.nodes[2].get("ms") == 10
        if list(OcrEngine.available_recognizer_languages):
            image = np.full((140, 430, 3), 255, np.uint8)
            cv2.putText(image, "ABC 123", (20, 95), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 3, cv2.LINE_AA)
            ocr_text, _ = recognize(image)
            assert isinstance(ocr_text, str)
        assert not SyncConfig().block_keys
        assert len(TOKENS) == 260
        assert all(blocked_codes(t) == {c} for c, t in TOKENS.items())
        assert blocked_codes("ctrl,shift,alt,win") == {160, 161, 162, 163, 164, 165, 91, 92}
        assert SyncConfig.from_dict({"mode": "physical", "background_only": False}).background_only
        for code, design in zip(preferences.LANGUAGES, theme.THEMES):
            set_language(code)
            if code != "zh":
                table = json.loads(
                    (Path(preferences.__file__).parent / "locales" / (code + ".json")).read_text("utf8")
                )
                assert len(table) >= 560
                for key, value in table.items():
                    assert value and sorted(re.findall(r"\{\d+\}", key)) == sorted(
                        re.findall(r"\{\d+\}", value)
                    )
            preferences.save(language=code, theme=design)
            theme.apply_theme(app)
            if theme.THEMES[design][2]:
                assert theme.art and not theme.art.isNull()
            win = MainWindow()
            win.setAttribute(Qt.WA_DontShowOnScreen)
            win.resize(1320, 820)
            win.show()
            tick()
            assert set(win._mode_buttons) == {"click", "workflow", "macro", "sync", "projection"}
            assert win.language_combo.currentData() == code
            assert win.theme_combo.currentData() == design
            assert win._mode_buttons["click"].text() == tr("连点器")
            if not win.rules:
                win._add_rule()
                win.macro_page.add_btn.click()
            for mode in win._mode_buttons:
                win._set_mode(mode)
                tick()
                assert not win.grab().isNull()
                if win.centralWidget().widget().size().width() > 1320:
                    raise AssertionError((code, mode, win.centralWidget().widget().size()))
                if code != "zh":
                    for widget in win.findChildren(QAbstractButton) + win.findChildren(QLabel):
                        if widget.isVisible() and re.search("[一-龥]", widget.text()):
                            if code != "ja":
                                raise AssertionError((code, mode, widget.text()))
            sync = win.sync_page

            def press():
                dialog = app.activeModalWidget()
                if not isinstance(dialog, KeyPicker):
                    errors.append("No key picker")
                    return
                try:
                    dialog.clear()
                    for vk in (13, 0x5B, 0xA2, 0xA5, 0x70, 0x87, 1, 5, 0x10D, 0x201):
                        dialog.buttons[vk].click()
                        assert dialog.buttons[vk].isChecked()
                    for index in range(3):
                        dialog.findChild(QTabWidget).setCurrentIndex(index)
                        assert not dialog.grab().isNull()
                finally:
                    dialog.close()

            QTimer.singleShot(0, press)
            sync._pick_keys()
            tick()
            assert len(sync._config_snapshot()["_block_vks"]) == 10
            assert "F24" in sync.block_label.text()
            sync.broadcast_check.setChecked(True)
            assert not win.start_btn.isEnabled()
            assert win._provide_target()[0] is None
            sync.broadcast_check.setChecked(False)
            f = win.flow_page
            n = len(f.current_flow().nodes)
            f._add_at_center("random")
            f._restore(-1)
            assert len(f.current_flow().nodes) == n
            f._restore(1)
            assert len(f.current_flow().nodes) == n + 1
            f._restore(-1)
            for node_type in NODE_DEFS:
                from app.automation.flow import FlowNode

                f.inspector.set_node(FlowNode(type=node_type))
            win._set_mode("workflow")
            w = win.workflow_page
            graph_id = w.current().id
            count = len(win.workspace.flows)
            w.tabs.setCurrentIndex(1)
            tick()
            assert w.ws.workflow_view == "script"
            original = win.script_page.editor.toPlainText()
            win.script_page.editor.setPlainText("key space\nif xxx {")
            previous = w.current().to_dict()
            w.tabs.setCurrentIndex(0)
            tick()
            assert w.tabs.currentIndex() == 1 and w.current().to_dict() == previous
            assert win.script_page.editor.textCursor().blockNumber() == 1
            win.script_page.editor.setPlainText("loop 2 {\n    key ctrl+a\n}")
            w.tabs.setCurrentIndex(0)
            tick()
            assert w.tabs.currentIndex() == 0 and len(w.current().nodes) == 4
            assert w.current().id == graph_id and len(win.workspace.flows) == count
            f.canvas.select_node(w.current().nodes[2].id)
            f.canvas.copy_nodes()
            f.canvas.paste_nodes()
            assert len(w.current().nodes) == 5
            f._restore(-1)
            assert len(w.current().nodes) == 4
            w.tabs.setCurrentIndex(1)
            win.script_page.editor.setPlainText(original)
            w.tabs.setCurrentIndex(0)
            w.tabs.setCurrentIndex(1)
            w.check_btn.click()
            tick()
            assert w.issues.count()
            package = Path(folder) / "demo.zip"
            save_package(package, w.current(), original)
            assert load_project(package).text == original
            w.tabs.setCurrentIndex(0)
            tick()
            doc = win.script_page.editor.toPlainText()
            parse_script(doc)
            parse_script(flow_to_script(script_to_flow(doc)))
            win._save_now()
            assert storage.load_workspace().sync.block_keys == win.workspace.sync.block_keys
            assert storage.load_workspace().scripts[0].text == doc
            win.close()
            win.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            tick()
            if sys.stdout:
                print("OK", code, design, flush=True)
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
