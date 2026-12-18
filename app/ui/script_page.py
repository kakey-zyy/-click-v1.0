"""Text script editor page with syntax highlighting and a run console."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeySequence,
    QShortcut,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextFormat,
    QTextCursor,
    QPainter,
)
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QTextEdit,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from ..automation.sink import RuntimeTarget
from . import theme

TargetProvider = Callable[[], tuple[Optional[RuntimeTarget], float, str]]

_KEYWORDS = (
    "drag",
    "wheel",
    "move",
    "move_rel",
    "find_color",
    "pixel",
    "ocr",
    "type_slow",
    "region_change",
    "note",
    "times",
    "every",
    "jitter",
    "graph",
    "contains",
    "call",
    "parallel",
    "detect",
    "click",
    "click_match",
    "area_click",
    "find",
    "key",
    "hold",
    "type",
    "text",
    "wait",
    "log",
    "set",
    "if",
    "else",
    "while",
    "loop",
    "repeat",
    "break",
    "stop",
    "end",
    "random",
    "wait_find",
    "found",
    "not_found",
    "chance",
    "true",
    "false",
)


class ScriptHighlighter(QSyntaxHighlighter):
    def __init__(self, document) -> None:
        super().__init__(document)
        self.update_colors()

    def update_colors(self):
        self._rules = []
        dark = theme.color("surface").lightness() < 128
        keyword_format = QTextCharFormat()
        keyword_format.setForeground(QColor("#e0a458" if dark else "#884714"))
        keyword_format.setFontWeight(QFont.Bold)
        for word in sorted(set(_KEYWORDS), key=len, reverse=True):
            pattern = QRegularExpression(rf"\b{word}\b")
            self._rules.append((pattern, keyword_format))

        string_format = QTextCharFormat()
        string_format.setForeground(QColor("#8fd18f" if dark else "#18633e"))
        self._rules.append((QRegularExpression(r'"[^"\\]*(?:\\.[^"\\]*)*"'), string_format))

        var_format = QTextCharFormat()
        var_format.setForeground(QColor("#5aa9e6" if dark else "#205693"))
        self._rules.append((QRegularExpression(r"\$[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*"), var_format))

        number_format = QTextCharFormat()
        number_format.setForeground(QColor("#c792ea" if dark else "#793599"))
        self._rules.append((QRegularExpression(r"\b\d+(?:\.\d+)?\b"), number_format))

        comment_format = QTextCharFormat()
        comment_format.setForeground(QColor("#a0acbf" if dark else "#626670"))
        comment_format.setFontItalic(True)
        self._rules.append((QRegularExpression(r"(?:^|\s)(#|//).*$"), comment_format))
        self._rules.append((QRegularExpression(r'"[^"\\]*(?:\\.[^"\\]*)*"'), string_format))

        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self._rules:
            matches = pattern.globalMatch(text)
            while matches.hasNext():
                match = matches.next()
                self.setFormat(match.capturedStart(), match.capturedLength(), fmt)


class Gutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def paintEvent(self, event):
        editor = self.editor
        painter = QPainter(self)
        painter.fillRect(event.rect(), theme.color("field"))
        block = editor.firstVisibleBlock()
        current = editor.textCursor().blockNumber()
        while block.isValid():
            y = int(editor.blockBoundingGeometry(block).translated(editor.contentOffset()).top())
            if y > event.rect().bottom():
                break
            n = block.blockNumber()
            painter.setPen(theme.color("accent" if n == current else "muted"))
            painter.drawText(
                0,
                y,
                self.width() - 8,
                editor.fontMetrics().height(),
                Qt.AlignRight | Qt.AlignVCenter,
                str(n + 1),
            )
            block = block.next()


class SourceEdit(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setObjectName("Code")
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.gutter = Gutter(self)
        self.setTabStopDistance(32)
        self.updateRequest.connect(lambda *_: self.gutter.update())
        self.blockCountChanged.connect(self._size)
        self.cursorPositionChanged.connect(self.gutter.update)
        self._size()

    def _size(self):
        width = max(40, self.fontMetrics().horizontalAdvance(str(self.blockCount())) + 18)
        self.setViewportMargins(width, 0, 0, 0)
        r = self.contentsRect()
        self.gutter.setGeometry(r.left(), r.top(), width, r.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "gutter"):
            self._size()

    def keyPressEvent(self, event):
        if not self.isReadOnly() and event.key() == Qt.Key_Tab and not event.modifiers():
            self.insertPlainText("    ")
            return
        if not self.isReadOnly() and event.key() in (Qt.Key_Enter, Qt.Key_Return) and not event.modifiers():
            c = self.textCursor()
            line = c.block().text()[: c.positionInBlock()]
            spaces = line[: len(line) - len(line.lstrip())]
            if line.strip().endswith(("{", ":", "：")):
                spaces += "    "
            self.insertPlainText("\n" + spaces)
            return
        super().keyPressEvent(event)

    def mark(self, line, error=False, focus=False):
        block = self.document().findBlockByNumber(max(0, line - 1))
        if line <= 0 or not block.isValid():
            self.setExtraSelections([])
            return
        selection = QTextEdit.ExtraSelection()
        color = theme.color("danger" if error else "accent")
        color.setAlpha(46)
        selection.format.setBackground(color)
        selection.format.setProperty(QTextFormat.FullWidthSelection, True)
        selection.cursor = QTextCursor(block)
        self.setExtraSelections([selection])
        if focus:
            self.setTextCursor(selection.cursor)
            self.centerCursor()
            self.setFocus()


class ScriptPage(QWidget):
    changed = Signal()

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self._loading = False
        self.editor = SourceEdit()
        self.highlighter = ScriptHighlighter(self.editor.document())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.editor, 1)
        self.toolbar = QWidget()
        actions = QHBoxLayout(self.toolbar)
        actions.setContentsMargins(0, 0, 0, 0)
        self.location = QLabel()
        self.location.setProperty("role", "hint")
        actions.addWidget(self.location)
        actions.addStretch(1)
        self.search = QLineEdit()
        self.search.setMaximumWidth(200)
        self.search.setPlaceholderText(tr("查找") + "  Ctrl+F")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.find_next)
        actions.addWidget(self.search)
        shortcut = QShortcut(QKeySequence.Find, self)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self.search.setFocus)
        self.snippets = QComboBox()
        self.snippets.addItem(tr("插入示例"), "")
        for title, snippet in (
            (
                "等待图像",
                'wait_find "target.png" 5000 200 0.85\nif found {\n    click_match 0 0\n} else {\n    log "Timeout"\n}\n',
            ),
            ("随机整数", 'random $n 1 100\nlog "$n"\n'),
            (
                "多窗口自动化",
                'log "$window_index / $window_count"\nset $x = $width / 2\nset $y = $height / 2\nclick $x $y\n',
            ),
            ("循环", "loop 3 500 {\n    key space\n}\n"),
            ("长按", "hold ctrl+shift+s 350\n"),
            ("拖动鼠标", "move 60 80\ndrag 60 80 220 120 350 left\nwheel 220 120 -2\n"),
            ("查找颜色", 'if find_color "#FFAA00" 12 3000 150 {\n    log "$match_x · $match_y"\n}\n'),
            ("读取像素", 'pixel $color 20 20\nlog "$color"\n'),
            ("文字识别", 'ocr "" $text\nlog "$text"\n'),
            ("区域变化", 'if region_change still 0.015 8000 150 500 {\n    log "OK"\n}\n'),
            ("条件判断", 'if $window_index == 1 {\n    log "1"\n} else {\n    log "$window_index"\n}\n'),
        ):
            self.snippets.addItem(tr(title), snippet)
        self.snippets.activated.connect(self.insert_example)
        actions.addWidget(self.snippets)
        self.editor.textChanged.connect(self._edit)
        self.editor.cursorPositionChanged.connect(self._location)
        self._location()
        self.hint = QLabel(
            "Ctrl+Enter   ·   $window_index   $window_count   $width   $height   $match_x   $match_y   $found"
        )
        self.hint.setProperty("role", "hint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

    def _location(self):
        c = self.editor.textCursor()
        self.location.setText(
            f"{c.blockNumber() + 1}  /  {self.editor.blockCount()}     ·     {c.positionInBlock() + 1}"
        )

    def find_next(self):
        if self.search.text() and not self.editor.find(self.search.text()):
            old = self.editor.textCursor()
            self.editor.moveCursor(QTextCursor.Start)
            if not self.editor.find(self.search.text()):
                self.editor.setTextCursor(old)

    def insert_example(self, index):
        if index and not self.editor.isReadOnly():
            self.editor.insertPlainText(self.snippets.itemData(index))
            self.snippets.setCurrentIndex(0)
            self.editor.setFocus()

    def current_doc(self):
        return self.workspace.script(self.workspace.active_flow_id)

    def show_doc(self):
        doc = self.current_doc()
        self._loading = True
        try:
            if self.editor.toPlainText() != doc.text or getattr(self, "_id", "") != doc.id:
                self.editor.setPlainText(doc.text)
                self._id = doc.id
            self.editor.mark(0)
            self._location()
        finally:
            self._loading = False

    def _edit(self):
        doc = self.current_doc()
        self.editor.mark(0)
        if not self._loading and doc and doc.text != self.editor.toPlainText():
            doc.text = self.editor.toPlainText()
            doc.dirty = "script"
            self._location()
            self.changed.emit()
