"""The graph and source editor are two views of one versioned workflow."""

from __future__ import annotations
import re
from pathlib import Path
from datetime import datetime
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QWidget,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QComboBox,
    QMenu,
    QInputDialog,
    QTabBar,
    QTabWidget,
    QStackedWidget,
    QPlainTextEdit,
    QSplitter,
    QFileDialog,
    QMessageBox,
    QListWidget,
    QListWidgetItem,
    QLabel,
    QDialog,
    QDialogButtonBox,
    QTableWidget,
    QHeaderView,
    QTableWidgetItem,
    QSpinBox,
    QAbstractItemView,
)
from app import workflows as projects, winapi
from app.i18n import tr
from ..automation.flow import Flow
from ..automation.graph import inspect_flow
from ..automation.runner import FlowRunner
from .flow_page import FlowPage
from .script_page import ScriptPage
from . import theme


def button(label, callback, role=""):
    b = QPushButton(tr(label))
    b.setCursor(Qt.PointingHandCursor)
    if role:
        b.setProperty("role", role)
    if callback:
        b.clicked.connect(callback)
    return b


class AssignmentDialog(QDialog):
    def __init__(self, ws, target, plans, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("窗口分配"))
        self.resize(750, 415)
        layout = QVBoxLayout(self)
        tip = QLabel(tr("为每个目标选择工作流和启动延迟。分配仅在本次打开期间有效。"))
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.items = []
        handles = target.extra_hwnds or [target.hwnd]
        table = QTableWidget(len(handles), 3)
        table.setHorizontalHeaderLabels([tr("目标窗口"), tr("工作流"), tr("启动延迟")])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setColumnWidth(2, 140)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(42)
        for row, hwnd in enumerate(handles):
            pid = winapi.window_pid(hwnd)
            table.setItem(row, 0, QTableWidgetItem(f"{hwnd:X}  ·  {winapi.get_window_title(hwnd)}"))
            combo = QComboBox()
            combo.addItem(tr("当前工作流"), "")
            for flow in ws.flows:
                combo.addItem(flow.name, flow.id)
            delay = QSpinBox()
            delay.setRange(0, 3600000)
            delay.setSuffix(" ms")
            key = (hwnd, pid)
            selected, ms = plans.get(key, ("", 0))
            combo.setCurrentIndex(max(0, combo.findData(selected)))
            delay.setValue(ms)
            self.items.append((key, combo, delay))
            table.setCellWidget(row, 1, combo)
            table.setCellWidget(row, 2, delay)
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.addButton(tr("重置"), QDialogButtonBox.ResetRole).clicked.connect(self.reset)
        layout.addWidget(buttons)

    def reset(self):
        for _, combo, delay in self.items:
            combo.setCurrentIndex(0)
            delay.setValue(0)

    def selected(self):
        return {
            key: (combo.currentData(), delay.value())
            for key, combo, delay in self.items
            if combo.currentData() or delay.value()
        }


class WorkflowPage(QWidget):
    changed = Signal()
    log = Signal(str)
    gallery_changed = Signal()

    def __init__(self, workspace, provider, parent=None):
        super().__init__(parent)
        self.ws = workspace
        self.provider = provider
        self.plans = {}
        self._snapshots = {}
        self._runner = FlowRunner(self)
        self._runner.sig_state.connect(self._state)
        self._runner.sig_log.connect(self._message)
        self._runner.sig_finished.connect(self._finished)
        self._runner.sig_node.connect(self._node)
        self._runner.sig_paused.connect(self._pause_state)
        self._runner.sig_trace.connect(self._trace)
        self.flow_page = FlowPage(workspace)
        self.script_page = ScriptPage(workspace)
        self._build()
        self.flow_page.changed.connect(self.graph_edited)
        self.script_page.changed.connect(self.source_edited)
        self.flow_page.inspector.pick_requested.connect(self.pick)
        self.flow_page.inspector.script_requested.connect(self.edit_child)
        self.flow_page.inspector.model_requested.connect(self.select_model)
        self._open(self.current(), self.ws.workflow_view)
        self.setAcceptDrops(True)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(140)
        self.project_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.project_combo.setAccessibleName(tr("工作流"))
        self.project_combo.activated.connect(self.choose)
        top.addWidget(self.project_combo, 2)
        self.new_btn = button("新建", self.new)
        self.more = button("···", None)
        self.more.setToolTip(tr("管理工作流"))
        operations = QMenu(self.more)
        operations.addAction(tr("重命名"), self.rename)
        operations.addAction(tr("复制"), self.duplicate)
        operations.addAction(tr("删除"), self.delete)
        operations.addSeparator()
        operations.addAction(tr("操作录制"), self.record)
        operations.addAction(tr("预演（不发送输入）"), lambda: self.run_workflow(preview=True))
        operations.addAction(tr("从宏生成工作流"), self.macro)
        operations.addAction(tr("还原上次有效的流程图"), self.revert)
        operations.addSeparator()
        operations.addAction(tr("LCA 读取工具源码与许可") + " · AGPL-3.0", self.reader_sources)
        self.more.setMenu(operations)
        self.import_btn = button("导入", self.import_dialog)
        self.export_btn = button("导出", None)
        self.export_menu = QMenu(self.export_btn)
        self.export_menu.addAction(tr("导出为脚本") + "  ·  FHX / TXT", self.export_script)
        self.export_menu.addAction(tr("工作流与模板") + "  ·  ZIP", self.export_package)
        self.export_menu.addAction(tr("LCA 中文脚本") + "  ·  TXT", self.export_chinese)
        self.export_btn.setMenu(self.export_menu)
        self.record_btn = button("录制", self.record)
        self.record_btn.setToolTip(tr("操作录制"))
        self.preview_btn = button("预演", lambda: self.run_workflow(preview=True))
        self.preview_btn.setToolTip(tr("预演不发送输入，跳过等待，识别均按未命中处理。"))
        self.assign_btn = button("窗口分配", self.assign)
        self.check_btn = button("检查", self.check)
        self.step_btn = button("单步", self.step)
        self.pause_btn = button("暂停", self.pause)
        self.pause_btn.setEnabled(False)
        self.run_btn = button("运行", self.run_workflow, "primary")
        self.run_btn.setToolTip("Ctrl+Enter")
        self.edit_buttons = [
            self.new_btn,
            self.more,
            self.import_btn,
            self.export_btn,
            self.assign_btn,
            self.check_btn,
        ]
        for b in self.edit_buttons[:4] + [self.record_btn]:
            top.addWidget(b)
        top.addSpacing(7)
        for b in self.edit_buttons[4:] + [self.preview_btn, self.step_btn, self.pause_btn, self.run_btn]:
            top.addWidget(b)
        self.edit_buttons.extend([self.record_btn, self.preview_btn])
        layout.addLayout(top)
        row = QHBoxLayout()
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.addTab(tr("流程图"))
        self.tabs.addTab(tr("脚本"))
        self.tabs.currentChanged.connect(self._view_changed)
        row.addWidget(self.tabs)
        self.tools = QStackedWidget()
        self.pages = QStackedWidget()
        for page in [self.flow_page, self.script_page]:
            self.tools.addWidget(page.toolbar)
            self.pages.addWidget(page)
        row.addWidget(self.tools, 1)
        layout.addLayout(row)
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(self.pages)
        self.console = QPlainTextEdit()
        self.console.setObjectName("Log")
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(500)
        self.console.setPlaceholderText(tr("检查工作流，或按 Ctrl+Enter 运行。"))
        self.variables = QPlainTextEdit()
        self.variables.setObjectName("Log")
        self.variables.setReadOnly(True)
        self.issues = QListWidget()
        self.issues.itemClicked.connect(self.show_issue)
        self.output = QTabWidget()
        self.output.addTab(self.console, tr("运行日志"))
        self.output.addTab(self.variables, tr("变量"))
        self.output.addTab(self.issues, tr("检查结果"))
        self.output.currentChanged.connect(self._read_snapshots)
        clear = button("清空", self.clear, "ghost")
        self.output.setCornerWidget(clear)
        self.output.setMinimumHeight(85)
        self.pages.setMinimumHeight(190)
        self.splitter.addWidget(self.output)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([490, 126])
        self.splitter.setCollapsible(0, False)
        layout.addWidget(self.splitter, 1)
        for key, callback in (
            ("Ctrl+Return", self.run_workflow),
            ("Ctrl+Enter", self.run_workflow),
            ("Ctrl+O", self.import_dialog),
            ("Ctrl+Shift+S", self.export_script),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)

    def current(self):
        return self.ws.flow(self.ws.active_flow_id)

    def _refresh_names(self):
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for flow in self.ws.flows:
            self.project_combo.addItem(flow.name, flow.id)
        self.project_combo.setCurrentIndex(self.project_combo.findData(self.ws.active_flow_id))
        self.project_combo.blockSignals(False)

    def _open(self, flow, view="flow"):
        projects.select(self.ws, flow)
        self._refresh_names()
        doc = self.ws.script(flow.id)
        self.flow_page.show_flow(flow)
        if doc.dirty == "script":
            view = "script"
        if view == "script" and doc.dirty == "graph":
            try:
                projects.render(self.ws, flow)
            except Exception as exc:
                self._error(exc)
                view = "flow"
        self.script_page.show_doc()
        self.issues.clear()
        self._show_view(view)
        self.changed.emit()

    def _show_view(self, view):
        i = 1 if view == "script" else 0
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(i)
        self.tabs.blockSignals(False)
        self.pages.setCurrentIndex(i)
        self.tools.setCurrentIndex(i)
        self.ws.workflow_view = view

    def _view_changed(self, index):
        flow = self.current()
        if index == 0:
            if not self.compile():
                self._show_view("script")
                return
        else:
            try:
                projects.render(self.ws, flow)
                self.script_page.show_doc()
            except Exception as exc:
                self._error(exc)
                self._show_view("flow")
                return
        self._show_view("flow" if index == 0 else "script")
        self.changed.emit()

    def compile(self):
        try:
            flow = self.current()
            if projects.compile_draft(self.ws, flow):
                self.flow_page.show_flow(flow, False)
                self.changed.emit()
            return True
        except Exception as exc:
            self._error(exc)
            self.script_page.editor.mark(getattr(exc, "line", 0), True, True)
            return False

    def graph_edited(self):
        doc = self.ws.script(self.ws.active_flow_id)
        if doc and doc.dirty != "script":
            doc.dirty = "graph"
        self.issues.clear()
        self.changed.emit()

    def source_edited(self):
        self.issues.clear()
        self.changed.emit()

    def choose(self, index):
        flow = self.ws.flow(self.project_combo.itemData(index))
        if flow and flow != self.current():
            self._open(flow, self.ws.workflow_view)

    def new(self):
        name, ok = QInputDialog.getText(
            self, tr("新建工作流"), tr("名称"), text=projects.unique_name(self.ws, tr("工作流"))
        )
        if ok and name.strip():
            self._open(projects.add(self.ws, Flow.blank(name.strip())), self.ws.workflow_view)

    def duplicate(self):
        self._open(projects.duplicate(self.ws, self.current()), self.ws.workflow_view)

    def rename(self):
        flow = self.current()
        text, ok = QInputDialog.getText(self, tr("重命名"), tr("名称"), text=flow.name)
        if ok and text.strip() and text.strip() != flow.name:
            flow.name = projects.unique_name(self.ws, text)
            self.ws.script(flow.id).name = flow.name
            self._refresh_names()
            self.changed.emit()

    def delete(self):
        flow = self.current()
        if (
            QMessageBox.question(
                self,
                tr("删除"),
                tr("删除工作流「{0}」及其脚本？", flow.name),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        i = self.ws.flows.index(flow)
        self.ws.flows.remove(flow)
        self.ws.scripts.remove(self.ws.script(flow.id))
        self.plans = {k: v for k, v in self.plans.items() if v[0] != flow.id}
        self._plans_label()
        if not self.ws.flows:
            projects.add(self.ws, Flow.blank(tr("工作流")))
        self._open(self.ws.flows[min(i, len(self.ws.flows) - 1)])

    def revert(self):
        flow = self.current()
        doc = self.ws.script(flow.id)
        if doc.dirty == "script":
            if (
                QMessageBox.question(
                    self,
                    tr("还原上次有效的流程图"),
                    tr("放弃当前脚本草稿？"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            doc.dirty = "graph"
            projects.render(self.ws, flow, force=True)
        self._open(flow)

    def record(self):
        from .workflow_record import RecordDialog

        target, scale, error = self.provider()
        if not target:
            self._error(error)
            return
        dialog = RecordDialog(target, scale, self)
        try:
            if dialog.exec() and dialog.lines:
                text = "\n".join(dialog.lines) + "\n"
                self._open(projects.add_script(self.ws, text, tr("操作录制")))
        except Exception as exc:
            self._error(exc)
        finally:
            dialog.deleteLater()

    def macro(self):
        if not self.ws.macros:
            self._message(tr("请先新建宏"))
            return
        options = [f"{i + 1} · {m.name}" for i, m in enumerate(self.ws.macros)]
        name, ok = QInputDialog.getItem(self, tr("从宏生成工作流"), tr("宏"), options, 0, False)
        if ok:
            from ..project_io import from_macro

            self._open(projects.add(self.ws, from_macro(self.ws.macros[options.index(name)])))

    def dragEnterEvent(self, event):
        if (
            not self.is_running()
            and event.mimeData().hasUrls()
            and all(x.isLocalFile() for x in event.mimeData().urls())
        ):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls() and not self.is_running():
            for uri in event.mimeData().urls():
                if uri.isLocalFile():
                    self.open_file(Path(uri.toLocalFile()))
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def import_dialog(self):
        if self.is_running():
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            tr("导入工作流或脚本"),
            "",
            tr("工作流或脚本")
            + " (*.fhx *.txt *.zip *.json *.toml *.lca *.lcas);;"
            + tr("全部文件")
            + " (*)",
        )
        for path in files:
            self.open_file(Path(path))

    def open_file(self, path):
        from ..project_io import load_project, workspace_projects

        try:
            batch = workspace_projects(path) or [(load_project(path), None)]
            first = None
            self.output.setCurrentIndex(0)
            for imported, dirty in batch:
                flow = projects.add(self.ws, imported.flow, imported.text, dirty=dirty)
                first = first or flow
                self._message(tr("已导入工作流「{0}」", flow.name))
                for notice in imported.notices:
                    self._message("• " + notice)
            self._open(first)
            self.gallery_changed.emit()
            return True
        except Exception as exc:
            self._error(exc)
            return False

    def export_script(self):
        if self.is_running():
            return
        flow = self.current()
        try:
            doc = self.ws.script(flow.id)
            text = doc.text if doc.dirty == "script" else projects.render(self.ws, flow)
            path, _ = QFileDialog.getSaveFileName(
                self, tr("导出为脚本"), self._filename() + ".fhx", "FHX (*.fhx);;TXT (*.txt)"
            )
            if path:
                from ..project_io import save_text

                save_text(Path(path), text)
                self._message(tr("已导出：{0}", path))
                self.output.setCurrentIndex(0)
        except Exception as exc:
            self._error(exc)

    def export_chinese(self):
        if self.is_running() or not self.compile():
            return
        from ..scripting.export_lca import export_lca
        from ..project_io import save_text
        from ..scripting.convert import flow_to_script

        try:
            text = export_lca(flow_to_script(self.current()))
            path, _ = QFileDialog.getSaveFileName(
                self, tr("LCA 中文脚本"), self._filename() + ".lca.txt", "TXT (*.txt)"
            )
            if path:
                save_text(Path(path), text)
                self._message(tr("已导出：{0}", path))
                self.output.setCurrentIndex(0)
        except Exception as exc:
            self._error(exc)

    def export_package(self):
        if self.is_running() or not self.compile():
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("工作流与模板"), self._filename() + ".zip", "ZIP (*.zip)"
        )
        if path:
            from ..project_io import save_package

            try:
                notices = save_package(Path(path), self.current(), projects.render(self.ws, self.current()))
                self._message(tr("已导出：{0}", path))
                for msg in notices:
                    self._message("• " + msg)
                self.output.setCurrentIndex(0)
            except Exception as exc:
                self._error(exc)

    def reader_sources(self):
        from ..project_io import reader_source, atomic_output

        name, _ = QFileDialog.getSaveFileName(
            self, tr("LCA 读取工具源码与许可"), "LCA-Reader-source.zip", "ZIP (*.zip)"
        )
        if name:
            try:
                with atomic_output(Path(name)) as temp:
                    temp.write_bytes(reader_source())
                self._message(tr("已导出：{0}", name))
            except Exception as exc:
                self._error(exc)

    def _filename(self):
        return re.sub(r'[<>:"/\\|?*]', "_", self.current().name).strip(". ")[:115] or "workflow"

    def assign(self):
        target, _, error = self.provider()
        if not target:
            self._error(error)
            return
        dialog = AssignmentDialog(self.ws, target, self.plans, self)
        if dialog.exec():
            self.plans = dialog.selected()
            self._plans_label()
        dialog.deleteLater()

    def _plans_label(self):
        self.assign_btn.setText(tr("窗口分配") + (f"  · {len(self.plans)}" if self.plans else ""))

    def select_model(self, node):
        from ..automation.detection import MODEL_DIR
        from ..project_io import atomic_output
        import shutil

        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        filename, _ = QFileDialog.getOpenFileName(self, tr("选择模型"), str(MODEL_DIR), "ONNX (*.onnx)")
        if not filename:
            return
        try:
            src = Path(filename)
            if src.stat().st_size > 512 * 1024**2:
                raise ValueError(tr("模型文件过大"))
            dst = MODEL_DIR / src.name
            if src.resolve() != dst.resolve():
                i = 1
                while dst.exists() or dst.is_symlink():
                    i += 1
                    dst = MODEL_DIR / f"{src.stem}_{i}.onnx"
                with atomic_output(dst) as temp:
                    shutil.copyfile(src, temp)
            node.params["model"] = dst.name
            self.flow_page.inspector.set_node(node)
            self.flow_page._on_param_changed(node)
        except Exception as exc:
            self._error(exc)

    def edit_child(self, node, key):
        from .script_page import SourceEdit, ScriptHighlighter
        from ..scripting.convert import script_to_flow

        dialog = QDialog(self)
        dialog.setWindowTitle(tr("子工作流"))
        dialog.resize(665, 490)
        box = QVBoxLayout(dialog)
        explanation = QLabel(tr("载入工作流副本。原项目后续的修改不会影响这个快照。"))
        explanation.setWordWrap(True)
        box.addWidget(explanation)
        combo = QComboBox()
        combo.addItem(tr("选择工作流"), None)
        for flow in self.ws.flows:
            if flow.id != self.current().id:
                combo.addItem(flow.name, flow.id)
        box.addWidget(combo)
        editor = SourceEdit()
        editor.highlighter = ScriptHighlighter(editor.document())
        editor.setPlainText(node.get(key, ""))
        box.addWidget(editor)
        feedback = QLabel()
        feedback.setWordWrap(True)
        feedback.setProperty("role", "red")
        box.addWidget(feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.rejected.connect(dialog.reject)

        def load(index):
            child = self.ws.flow(combo.itemData(index))
            if child:
                try:
                    projects.compile_draft(self.ws, child)
                    editor.setPlainText(projects.render(self.ws, child))
                    feedback.clear()
                except Exception as exc:
                    feedback.setText(str(exc))

        combo.activated.connect(load)

        def accept():
            try:
                flow = script_to_flow(editor.toPlainText())
                issues = [i for i in inspect_flow(flow) if i.error]
                if issues:
                    raise ValueError(issues[0].message)
            except Exception as exc:
                feedback.setText(str(exc))
                editor.mark(getattr(exc, "line", 0), True, True)
                return
            dialog.accept()

        buttons.accepted.connect(accept)
        box.addWidget(buttons)
        if dialog.exec():
            node.params[key] = editor.toPlainText()
            if not node.get("title") and combo.currentData():
                node.params["title"] = combo.currentText()
            self.flow_page.inspector.set_node(node)
            self.flow_page._on_param_changed(node)
        dialog.deleteLater()

    def pick(self, node):
        target, scale, error = self.provider()
        if not target:
            self._error(error)
            return
        try:
            from .workflow_capture import capture

            if capture(self, node, target, scale):
                self.flow_page.inspector.set_node(node)
                self.flow_page._on_param_changed(node)
                self.gallery_changed.emit()
        except Exception as exc:
            self._error(exc)

    def show_issue(self, item):
        nid = item.data(Qt.UserRole)
        node = self.current().get_node(nid)
        if not node:
            return
        if self.ws.workflow_view == "script" and node.line:
            self.script_page.editor.mark(node.line, True, True)
        else:
            self.tabs.setCurrentIndex(0)
            self.flow_page.canvas.select_node(node.id)

    def check(self, *, show=True):
        if not self.compile():
            return False
        self.issues.clear()
        flow = self.current()
        try:
            issues = inspect_flow(flow)
        except Exception as exc:
            self._error(exc)
            return False
        for issue in issues:
            item = QListWidgetItem(("×  " if issue.error else "•  ") + issue.message)
            item.setForeground(theme.color("danger" if issue.error else "ink"))
            item.setData(Qt.UserRole, issue.node)
            self.issues.addItem(item)
        if not issues:
            self.issues.addItem("✓  " + tr("检查通过"))
        blocked = any(i.error for i in issues)
        if show or blocked:
            self.output.setCurrentIndex(2)
        return not blocked

    def run_workflow(self, *, step=False, preview=False):
        if self.is_running():
            self.stop()
            return
        if not self.check(show=False):
            return
        target, scale, error = self.provider()
        if preview:
            from ..automation.sink import RuntimeTarget, PreviewSink

            if not target:
                target = RuntimeTarget(PreviewSink(self._message), 0, label="1280 × 720")
            self._message(tr("预演不发送输入，跳过等待，识别均按未命中处理。"))
        elif not target:
            self._error(error)
            return
        slots = {}
        flow = self.current()
        try:
            projects.render(self.ws, flow)
            for hwnd in target.extra_hwnds or [target.hwnd]:
                plan = self.plans.get((hwnd, winapi.window_pid(hwnd)))
                if not plan:
                    continue
                flow_id, delay = plan
                slot = self.ws.flow(flow_id) if flow_id else flow
                if slot is None:
                    raise ValueError(tr("请重新分配窗口"))
                if slot is not flow:
                    projects.compile_draft(self.ws, slot)
                    problems = [i.message for i in inspect_flow(slot) if i.error]
                    if problems:
                        raise ValueError(slot.name + " · " + problems[0])
                    projects.render(self.ws, slot)
                slots[hwnd] = (slot, delay)
            self.flow_page.canvas.clear_highlights()
            self._snapshots.clear()
            self.variables.clear()
            self.output.setCurrentIndex(0)
            self._message(target.label)
            if self._runner.start(flow, target, scale, slots=slots, paused=step, preview=preview):
                self._state(True)
                if step:
                    self._runner.control.step()
        except Exception as exc:
            self._error(exc)

    def stop(self):
        self._runner.stop()

    def is_running(self):
        return self._runner.is_running()

    def pause(self):
        if self.is_running():
            control = self._runner.control
            if control.paused:
                control.resume()
            else:
                control.pause()

    def step(self):
        if self.is_running():
            self._runner.control.step()
        else:
            self.run_workflow(step=True)

    def _state(self, running):
        self.project_combo.setEnabled(not running)
        for b in self.edit_buttons:
            b.setEnabled(not running)
        self.pause_btn.setEnabled(running)
        self.run_btn.setText(tr("停止") if running else tr("运行"))
        self.run_btn.setProperty("role", "danger" if running else "primary")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        self.script_page.editor.setReadOnly(running)
        self.script_page.snippets.setEnabled(not running)
        self.flow_page.palette.setEnabled(not running)
        self.flow_page.inspector.setEnabled(not running)
        self.flow_page.toolbar.setEnabled(not running)
        self.flow_page.canvas.setInteractive(not running)
        self.flow_page.canvas.locked = running
        self._pause_state(running and self._runner.control.paused)

    def _pause_state(self, paused):
        self.pause_btn.setText(tr("继续") if paused else tr("暂停"))
        self.step_btn.setEnabled(paused or not self.is_running())
        if paused:
            self.output.setCurrentIndex(1)

    def _node(self, nid, state):
        self.flow_page.canvas.highlight(nid, state)

    def _trace(self, flow_id, node, line, index, variables):
        flow = self.ws.flow(flow_id)
        if not flow:
            return
        self._snapshots[index] = (flow.name, variables)
        if self.output.currentIndex() == 1:
            self._read_snapshots()
        if flow_id == self.ws.active_flow_id and (index == 1 or self._runner.control.paused):
            if self._runner.control.paused:
                self.flow_page.canvas.highlight(node, "run")
                item = self.flow_page.canvas._node_items.get(node)
                if item:
                    self.flow_page.canvas.ensureVisible(item)
            if self.ws.workflow_view == "script":
                self.script_page.editor.mark(line, False, self._runner.control.paused)

    def _read_snapshots(self):
        lines = []
        for index, (name, values) in sorted(self._snapshots.items()):
            parts = ["$" + k + " = " + str(v)[:200] for k, v in values.items()]
            lines.append(f"[{index} · {name}]   " + "     ".join(parts))
        self.variables.setPlainText("\n".join(lines))

    def _finished(self, reason):
        self._pause_state(False)
        self._read_snapshots()
        self.script_page.editor.mark(0)
        self.step_btn.setEnabled(True)
        if self.output.currentIndex() != 0:
            self.output.setCurrentIndex(0)

    def clear(self):
        if self.output.currentIndex() == 1:
            self._snapshots.clear()
        self.output.currentWidget().clear()

    def _message(self, message):
        message = str(message)
        self.console.appendPlainText(datetime.now().strftime("%H:%M:%S") + "   " + message)
        self.log.emit(message)

    def _error(self, exc):
        self.output.setCurrentIndex(0)
        self._message("×  " + str(exc))
        if self.splitter.sizes()[1] < 80:
            self.splitter.setSizes([430, 145])
