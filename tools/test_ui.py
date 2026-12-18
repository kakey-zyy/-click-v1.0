"""Offscreen UI smoke test: builds every page without touching real config."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import storage  # noqa: E402
from app.models import AppConfig  # noqa: E402
from app.workspace import Workspace  # noqa: E402


def main() -> None:
    memory = {"config": AppConfig(), "workspace": Workspace()}
    memory["workspace"].ensure_defaults()
    storage.load_config = lambda: memory["config"]
    storage.load_workspace = lambda: memory["workspace"]
    storage.save_config = lambda cfg: memory.__setitem__("config", cfg)
    storage.save_workspace = lambda ws: memory.__setitem__("workspace", ws)

    from app.ui import theme
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    from app.hotkeys import HotkeyManager

    HotkeyManager.rebind = lambda *_: None
    theme.apply_theme(app)
    window = MainWindow()
    assert window.stack.count() == 4

    for mode in ("click", "workflow", "macro", "sync"):
        window._set_mode(mode)
        assert window._mode == mode

    window._set_mode("workflow")
    before = len(window.workspace.flows[0].nodes)
    window.flow_page._add_at_center("log")
    assert len(window.workspace.flows[0].nodes) == before + 1

    from app.scripting.convert import flow_to_script

    text = flow_to_script(window.flow_page.current_flow())
    assert text

    from app.workflows import add_script

    window.workflow_page._open(add_script(window.workspace, 'log "hello"\nwait 10\n', "测试导入"))
    assert any(flow.name == "测试导入" for flow in window.workspace.flows)

    window._set_mode("macro")
    window.macro_page._add_macro()
    macro = window.macro_page.current_macro()
    assert macro is not None
    macro.trigger = "f6"
    macro.actions.append(
        __import__("app.workspace", fromlist=["MacroAction"]).MacroAction("key", {"combo": "f"})
    )
    window.macro_page.refresh_list(select_id=macro.id)

    window._set_mode("workflow")
    window.workflow_page.tabs.setCurrentIndex(1)
    window.script_page.editor.setPlainText('log "smoke"\n')
    window.workflow_page.tabs.setCurrentIndex(0)
    assert window.flow_page.current_flow().nodes[1].params["message"] == "smoke"
    assert any(flow.name == window.script_page.current_doc().name for flow in window.workspace.flows)

    window._set_mode("sync")
    window.sync_page.refresh_windows()

    window._set_mode("click")
    window.close()
    print("ui smoke passed")


if __name__ == "__main__":
    main()
