from app.i18n import tr

"""A resizable keyboard map. Persist stable tokens, never translated captions."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..keycodes import blocked_codes, filter_code

MAIN = [
    "esc f1 f2 f3 f4 f5 f6 f7 f8 f9 f10 f11 f12",
    "vkc0 1 2 3 4 5 6 7 8 9 0 - = backspace",
    "tab q w e r t y u i o p [ ] vkdc",
    "capslock a s d f g h j k l vkba ' enter",
    "lshift z x c v b n m comma . / rshift",
    "lctrl lwin lalt space ralt rwin menu rctrl",
]
NAV = ["printscreen scrolllock pause", "ins home pgup", "del end pgdn", "", "_ up _", "left down right"]
NUM = [
    "numlock divide multiply subtract",
    "num7 num8 num9 add",
    "num4 num5 num6 _",
    "num1 num2 num3 numenter",
    "num0 _ decimal _",
]
MOUSE = ["mouse1 mouse3 mouse2 mouse4 mouse5", "wheelup wheeldown wheelleft wheelright mousemove"]
EXTRA = [
    " ".join(f"f{i}" for i in range(13, 25)),
    "mute volume- volumeup prevtrack play nexttrack mediastop media mail app1 app2 sleep",
    "browserback browserforward browserhome refresh stop search favorites iso clear separator cancel",
    "vk15 vk16 vk17 vk18 vk19 vk1a vk1c vk1d vk1e vk1f",
]
LABELS = dict(
    zip(
        "mouse1 mouse3 mouse2 mouse4 mouse5 wheelup wheeldown wheelleft wheelright mousemove".split(),
        ["LMB", "MMB", "RMB", "X1", "X2", "Wheel ↑", "Wheel ↓", "Wheel ←", "Wheel →", "Move"],
    )
)
LABELS.update(
    {
        "vkc0": chr(96),
        "vkdc": "\\",
        "vkba": ";",
        "comma": ",",
        "esc": "Esc",
        "capslock": "Caps",
        "printscreen": "PrtSc",
        "scrolllock": "ScrLk",
        "numlock": "Num",
        "backspace": "Backspace",
        "numenter": "Enter",
        "divide": "/",
        "multiply": "×",
        "subtract": "−",
        "decimal": ".",
        "add": "+",
        "left": "←",
        "right": "→",
        "up": "↑",
        "down": "↓",
        "prevtrack": "Prev",
        "nexttrack": "Next",
        "volume-": "Vol −",
        "volumeup": "Vol +",
        "mediastop": "Stop ■",
        "browserback": "Back",
        "browserforward": "Forward",
        "browserhome": "Web",
        "vk15": "Kana",
        "vk16": "IME on",
        "vk17": "Junja",
        "vk18": "Final",
        "vk19": "Kanji",
        "vk1a": "IME off",
        "vk1c": "Convert",
        "vk1d": "NonConvert",
        "vk1e": "Accept",
        "vk1f": "Mode",
        **{f"num{i}": str(i) for i in range(10)},
        **{
            side + name: side.upper() + " " + name.title()
            for name in ("alt", "shift", "win", "ctrl")
            for side in "lr"
        },
    }
)
TOKENS = {filter_code(t): t for row in MAIN + NAV + NUM + MOUSE + EXTRA for t in row.split() if t != "_"}
OTHER = [f"vk{i:02x}" for i in range(1, 255) if i not in TOKENS]
TOKENS.update({filter_code(t): t for t in OTHER})
VK_ROWS = [" ".join(OTHER[i : i + 12]) for i in range(0, len(OTHER), 12)]


def summary(text):
    codes = blocked_codes(text)
    return "  ·  ".join(
        ("Num Enter" if t == "numenter" else t.title() if t.startswith("num") else LABELS.get(t, t.upper()))
        for code, t in TOKENS.items()
        if code in codes
    )


class KeyPicker(QDialog):
    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("屏蔽键"))
        self.buttons = {}
        self.selected = blocked_codes(text)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 16)
        hint = QLabel(tr("点击切换，红色表示已屏蔽。关闭窗口自动应用，Esc 取消。全局快捷键优先。"))
        hint.setWordWrap(True)
        root.addWidget(hint)
        tabs = QTabWidget()
        root.addWidget(tabs, 1)
        for title, groups in [
            (tr("键盘与鼠标"), [(MAIN, 15), (NAV, 3), (NUM, 4)]),
            (tr("扩展与媒体"), [(EXTRA, 12)]),
            (tr("其他虚拟键"), [(VK_ROWS, 12)]),
        ]:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            panel = QWidget()
            body = QVBoxLayout(panel)
            row = QHBoxLayout()
            row.setSpacing(14)
            for rows, stretch in groups:
                row.addWidget(self._section(rows), stretch, Qt.AlignTop)
            body.addLayout(row)
            if len(groups) > 1:
                body.addSpacing(12)
                body.addWidget(self._section(MOUSE))
            body.addStretch()
            scroll.setWidget(panel)
            tabs.addTab(scroll, title)
        footer = QHBoxLayout()
        self.count = QLabel()
        footer.addWidget(self.count)
        footer.addStretch()
        for caption, slot in [(tr("清空"), self.clear), (tr("取消"), self.reject), (tr("完成"), self.accept)]:
            b = QPushButton(caption)
            b.setAutoDefault(False)
            if slot == self.accept:
                b.setProperty("role", "primary")
            b.clicked.connect(slot)
            footer.addWidget(b)
        root.addLayout(footer)
        self._update()
        area = self.screen().availableGeometry()
        self.resize(min(1220, area.width() - 40), min(600, area.height() - 80))

    def _section(self, rows):
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for i, row in enumerate(rows):
            grid.setRowMinimumHeight(i, 42)
            line = QHBoxLayout()
            line.setSpacing(4)
            if rows is not NUM:
                grid.addLayout(line, i, 0)
            for j, t in enumerate(row.split()):
                if t == "_":
                    if rows is not NUM:
                        line.addStretch()
                    continue
                code = filter_code(t)
                b = QPushButton(
                    LABELS.get(t, t.upper() if len(t) <= 3 or t.startswith(("f", "vk")) else t.title())
                )
                b.setAccessibleName(t)
                b.setToolTip(t.upper() + (f"   VK 0x{code:02X}" if code < 256 else ""))
                b.setCursor(Qt.PointingHandCursor)
                b.setAutoDefault(False)
                b.setProperty("role", "keycap")
                b.setCheckable(True)
                b.setChecked(code in self.selected)
                b.setMinimumWidth(38)
                b.setFixedHeight(88 if t in ("add", "numenter") else 42)
                b.toggled.connect(lambda checked, c=code: self._toggle(c, checked))
                self.buttons[code] = b
                if rows is NUM:
                    grid.addWidget(b, i, j, 2 if t in ("add", "numenter") else 1, 2 if t == "num0" else 1)
                else:
                    if rows is MAIN and i == 0 and j in (1, 5, 9):
                        line.addSpacing(12)
                    line.addWidget(b, 12 if t == "space" else 4 if len(t) > 3 else 2)
        return panel

    def _toggle(self, code, checked):
        (self.selected.add if checked else self.selected.discard)(code)
        self._update()

    def _update(self):
        self.count.setText(f"●  {len(self.selected)} / {len(self.buttons)}")

    def clear(self):
        for button in self.buttons.values():
            button.setChecked(False)

    def value(self):
        return ",".join(t for c, t in TOKENS.items() if c in self.selected)

    def closeEvent(self, event):
        self.accept()
        event.accept()
