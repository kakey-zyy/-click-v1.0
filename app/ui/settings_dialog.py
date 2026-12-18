from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from app import VERSION_TAG
from app.i18n import tr


class SettingsDialog(QDialog):
    def __init__(
        self,
        parent,
        hotkey_start: str,
        hotkey_stop: str,
        preview_interval: int,
        preview_enabled: bool,
        restore_cursor: bool = True,
        restore_focus: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("设置"))
        self.setModal(True)
        self.setMinimumWidth(480)
        self._values: dict | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(14)

        title = QLabel(tr("全局设置") + f"    ·    安可click {VERSION_TAG}")
        title.setProperty("role", "cardTitle")
        layout.addWidget(title)

        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.start_edit = QLineEdit(hotkey_start)
        self.start_edit.setPlaceholderText(tr("例如 f8，留空表示不启用"))
        form.addRow(self._label(tr("启动热键")), self.start_edit)

        self.stop_edit = QLineEdit(hotkey_stop)
        self.stop_edit.setPlaceholderText(tr("例如 f9 或 ctrl+alt+s"))
        form.addRow(self._label(tr("停止热键")), self.stop_edit)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(80, 2000)
        self.interval_spin.setValue(int(preview_interval))
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.interval_spin.setFixedWidth(110)
        form.addRow(self._label(tr("预览刷新")), self.interval_spin)

        self.preview_check = QCheckBox(tr("启动时显示实时预览"))
        self.preview_check.setChecked(bool(preview_enabled))
        form.addRow("", self.preview_check)

        layout.addLayout(form)

        protect_title = QLabel(tr("前台点击保护"))
        protect_title.setProperty("role", "cardTitle")
        layout.addWidget(protect_title)
        protect_box = QVBoxLayout()
        protect_box.setSpacing(8)
        self.restore_cursor_check = QCheckBox(tr("点击后还原鼠标位置"))
        self.restore_cursor_check.setChecked(bool(restore_cursor))
        self.restore_cursor_check.setToolTip(tr("关闭后，光标会停留在最后一次点击的位置"))
        protect_box.addWidget(self.restore_cursor_check)
        self.restore_focus_check = QCheckBox(tr("点击后恢复原来的前台窗口（减少键盘影响）"))
        self.restore_focus_check.setChecked(bool(restore_focus))
        self.restore_focus_check.setToolTip(
            tr("从别的窗口操作时，点击完会把键盘焦点还给原窗口；若游戏因此漏点，可关闭此项")
        )
        protect_box.addWidget(self.restore_focus_check)
        layout.addLayout(protect_box)
        protect_hint = QLabel(tr("仅对「前台点击」生效。后台点击本身不会移动鼠标、也不会抢占键盘焦点。"))
        protect_hint.setProperty("role", "hint")
        protect_hint.setWordWrap(True)
        layout.addWidget(protect_hint)

        hint = QLabel(
            tr("组合键示例：f8、ctrl+alt+s、shift+f9。使用 Windows 全局热键，仅在本程序运行期间有效。")
        )
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.error_label = QLabel("")
        self.error_label.setProperty("role", "red")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("取消"))
        cancel.clicked.connect(self.reject)
        save = QPushButton(tr("保存"))
        save.setProperty("role", "primary")
        save.clicked.connect(self._on_save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "muted")
        return label

    def _on_save(self) -> None:
        start = self.start_edit.text().strip().lower()
        stop = self.stop_edit.text().strip().lower()
        if start and stop and start == stop:
            self.error_label.setText(tr("启动和停止热键不能相同。"))
            return
        self.error_label.setText("")
        self._values = {
            "hotkey_start": start,
            "hotkey_stop": stop,
            "preview_interval": int(self.interval_spin.value()),
            "preview_enabled": bool(self.preview_check.isChecked()),
            "restore_cursor": bool(self.restore_cursor_check.isChecked()),
            "restore_focus": bool(self.restore_focus_check.isChecked()),
        }
        self.accept()

    def values(self) -> dict | None:
        return self._values

    @classmethod
    def ask(
        cls,
        parent,
        hotkey_start,
        hotkey_stop,
        preview_interval,
        preview_enabled,
        restore_cursor=True,
        restore_focus=True,
    ):
        dialog = cls(
            parent,
            hotkey_start,
            hotkey_stop,
            preview_interval,
            preview_enabled,
            restore_cursor,
            restore_focus,
        )
        if dialog.exec() == QDialog.Accepted:
            return dialog.values()
        return None
