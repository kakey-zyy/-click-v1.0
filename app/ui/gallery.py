from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from .. import storage
from ..config import TEMPLATE_SUFFIXES

_IMAGE_FILTER = "图片 (*.png *.jpg *.jpeg *.bmp)"


class _GalleryList(QListWidget):
    files_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

    def _valid_paths(self, urls) -> list[Path]:
        paths = []
        for url in urls:
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_file() and path.suffix.lower() in TEMPLATE_SUFFIXES:
                paths.append(path)
        return paths

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() and self._valid_paths(event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() and self._valid_paths(event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        paths = self._valid_paths(event.mimeData().urls())
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()
        else:
            event.ignore()


class TemplateGallery(QWidget):
    template_activated = Signal(str)
    imported = Signal(list)
    renamed = Signal(str, str)
    deleted = Signal(str)
    changed = Signal()
    crop_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.empty_label = QLabel(tr("暂无模板\n可以导入图片，或从实时画面截取"))
        self.empty_label.setProperty("role", "hint")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)

        self.list = _GalleryList()
        self.list.setObjectName("GalleryList")
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(104, 82))
        self.list.setGridSize(QSize(124, 128))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setWordWrap(True)
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(3)
        self.list.setSelectionMode(QListWidget.SingleSelection)
        self.list.itemDoubleClicked.connect(self._on_activate)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.list.files_dropped.connect(self.import_files)
        layout.addWidget(self.list, 1)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self.import_btn = QPushButton(tr("导入图片"))
        self.import_btn.clicked.connect(self.import_dialog)
        self.crop_btn = QPushButton(tr("从画面截取"))
        self.crop_btn.clicked.connect(self.crop_requested.emit)
        self.rename_btn = QPushButton(tr("重命名"))
        self.rename_btn.setProperty("role", "ghost")
        self.rename_btn.clicked.connect(self._rename_selected)
        self.delete_btn = QPushButton(tr("删除"))
        self.delete_btn.setProperty("role", "ghost")
        self.delete_btn.clicked.connect(self._delete_selected)
        grid.addWidget(self.import_btn, 0, 0)
        grid.addWidget(self.crop_btn, 0, 1)
        grid.addWidget(self.rename_btn, 1, 0)
        grid.addWidget(self.delete_btn, 1, 1)
        layout.addLayout(grid)

        hint = QLabel(tr("双击模板可应用到当前规则，也支持直接拖入图片。"))
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.refresh()

    # ------------------------------------------------------------------ state
    def refresh(self) -> None:
        selected = self.current_filename()
        self.list.clear()
        files = storage.list_templates()
        for path in files:
            pixmap = QPixmap(str(path))
            icon = QIcon()
            if not pixmap.isNull():
                icon = QIcon(pixmap.scaled(104, 82, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            item = QListWidgetItem(icon, path.stem)
            item.setData(Qt.UserRole, path.name)
            size = f"{pixmap.width()} × {pixmap.height()}" if not pixmap.isNull() else tr("无法预览")
            item.setToolTip(f"{path.name}\n{size}")
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self.list.addItem(item)
            if path.name == selected:
                self.list.setCurrentItem(item)
        self.empty_label.setVisible(not files)
        self._update_buttons()

    def current_filename(self) -> str:
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else ""

    def _update_buttons(self) -> None:
        has_selection = self.list.currentItem() is not None
        self.rename_btn.setEnabled(has_selection)
        self.delete_btn.setEnabled(has_selection)

    # ------------------------------------------------------------------ import
    def import_dialog(self) -> list[str]:
        paths, _ = QFileDialog.getOpenFileNames(self, tr("导入模板图片"), "", tr(_IMAGE_FILTER))
        if not paths:
            return []
        return self.import_files([Path(p) for p in paths])

    def import_files(self, paths: list[Path]) -> list[str]:
        imported: list[str] = []
        errors: list[str] = []
        for path in paths:
            try:
                imported.append(storage.import_template(path))
            except Exception as exc:
                errors.append(f"{Path(path).name}: {exc}")
        if imported:
            self.refresh()
            self.imported.emit(imported)
            self.changed.emit()
        if errors:
            QMessageBox.warning(self, tr("导入失败"), "\n".join(errors))
        return imported

    # ----------------------------------------------------------------- actions
    def _on_activate(self, item: QListWidgetItem) -> None:
        filename = item.data(Qt.UserRole)
        if filename:
            self.template_activated.emit(filename)

    def _rename_selected(self) -> None:
        filename = self.current_filename()
        if not filename:
            return
        stem = Path(filename).stem
        new_name, ok = QInputDialog.getText(self, tr("重命名模板"), tr("新名称："), text=stem)
        if not ok:
            return
        new_name = new_name.strip()
        if not new_name or new_name == stem:
            return
        try:
            renamed_to = storage.rename_template(filename, new_name)
        except Exception as exc:
            QMessageBox.warning(self, tr("重命名失败"), str(exc))
            return
        self.refresh()
        self.renamed.emit(filename, renamed_to)
        self.changed.emit()

    def _delete_selected(self) -> None:
        filename = self.current_filename()
        if not filename:
            return
        answer = QMessageBox.question(
            self,
            tr("删除模板"),
            tr("确定删除模板「{0}」？\n引用它的规则将失去模板。", Path(filename).stem),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        storage.delete_template(filename)
        self.refresh()
        self.deleted.emit(filename)
        self.changed.emit()
