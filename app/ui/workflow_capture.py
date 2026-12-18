"""Sample coordinates, RGB colors, OCR regions or template crops without input."""

from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QComboBox, QLabel, QInputDialog
from app import winapi, storage
from app.i18n import tr
from ..capture import CaptureManager
from .preview import PreviewWidget


class CaptureDialog(QDialog):
    def __init__(self, parent, node, target, scale):
        super().__init__(parent)
        self.setWindowTitle(tr("从窗口取点或框选"))
        self.resize(940, 625)
        self.node = node
        self.scale = scale
        self.result_params = {}
        self.provider = CaptureManager(target.backend)
        self.targets = {s.hwnd: s for s in (target.sink.targets if target.extra_hwnds else [target.sink])}
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.combo = QComboBox()
        for hwnd in self.targets:
            self.combo.addItem(f"{hwnd:X} · {winapi.get_window_title(hwnd)}", hwnd)
        self.combo.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.combo, 1)
        button = QPushButton(tr("刷新"))
        button.clicked.connect(self.refresh)
        top.addWidget(button)
        self.action = QComboBox()
        if node.type == "find_color":
            self.action.addItem(tr("读取像素"), "color")
        if "x" in node.params:
            self.action.addItem(tr("固定坐标"), "point")
        if node.type == "drag":
            self.action.addItem(tr("终点坐标"), "end")
        if "template" in node.params:
            self.action.addItem(tr("截取模板"), "template")
        if "region" in node.params:
            self.action.addItem(tr("搜索区域") if node.type != "click" else tr("区域内随机"), "region")
        self.action.currentIndexChanged.connect(self.begin)
        top.addWidget(self.action)
        root.addLayout(top)
        self.preview = PreviewWidget()
        root.addWidget(self.preview, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setProperty("role", "hint")
        root.addWidget(self.status)
        self.preview.point_selected.connect(self.point)
        self.preview.region_selected.connect(self.region)
        self.preview.selection_cancelled.connect(self.reject)
        self.refresh()

    def refresh(self):
        handle = self.combo.currentData()
        self.preview.clear()
        try:
            if not self.targets[handle].valid():
                raise ValueError(tr("目标窗口已关闭"))
            if winapi.is_minimized(handle):
                raise ValueError(tr("窗口已最小化，屏幕截图不可用"))
            frame = self.provider.capture(handle)
            self.preview.set_frame(frame)
            self.status.setText(f"{frame.shape[1]} × {frame.shape[0]}    ·    " + tr("右键或 Esc 取消"))
            self.begin()
        except Exception as exc:
            self.status.setText(str(exc))
            self.preview.set_error(str(exc))

    def begin(self):
        if self.preview.has_frame():
            self.preview.start_select(
                "point" if self.action.currentData() in ("point", "end", "color") else "region"
            )

    def point(self, x, y):
        mode = self.action.currentData()
        if mode == "color":
            self.result_params = {"color": "#%02X%02X%02X" % tuple(self.preview.frame()[y, x, :3][::-1])}
        else:
            suffix = "2" if mode == "end" else ""
            self.result_params = {"x" + suffix: round(x / self.scale), "y" + suffix: round(y / self.scale)}
            if self.node.type == "click":
                self.result_params["target"] = "point"
            if self.node.type == "move":
                self.result_params["relative"] = False
        self.accept()

    def region(self, rect):
        if self.action.currentData() == "template":
            text, ok = QInputDialog.getText(self, tr("截取模板"), tr("名称"), text=tr("模板"))
            if not ok or not text.strip():
                self.begin()
                return
            x, y, w, h = rect
            try:
                name = storage.save_template_image(self.preview.frame()[y : y + h, x : x + w].copy(), text)
                self.result_params = {"template": name}
            except Exception as exc:
                self.status.setText(str(exc))
                self.begin()
                return
        else:
            self.result_params = {"region": list(rect)}
            if self.node.type == "click":
                self.result_params["target"] = "area"
                self.result_params["region"] = [
                    max(1 if i >= 2 else 0, round(n / self.scale)) for i, n in enumerate(rect)
                ]
        self.accept()


def capture(parent, node, target, scale):
    dialog = CaptureDialog(parent, node, target, scale)
    try:
        if dialog.exec() and dialog.result_params:
            node.params.update(dialog.result_params)
            return True
        return False
    finally:
        dialog.deleteLater()
