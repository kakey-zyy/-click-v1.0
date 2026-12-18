"""Only localize application strings. User text and input tokens remain unchanged."""

import json
from pathlib import Path

_messages = {}
language = "zh"


def set_language(code):
    global language, _messages
    from .preferences import LANGUAGES

    language = code if isinstance(code, str) and code in LANGUAGES else "zh"
    from PySide6.QtCore import QCoreApplication, QLibraryInfo, QTranslator

    app = QCoreApplication.instance()
    if app:
        old = getattr(app, "_qt_language", None)
        if old:
            app.removeTranslator(old)
        qt_catalog = QTranslator()
        suffix = "zh_CN" if language == "zh" else language
        if qt_catalog.load("qtbase_" + suffix, QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(qt_catalog)
        app._qt_language = qt_catalog
    _messages = {}
    if language != "zh":
        path = Path(__file__).with_name("locales") / (language + ".json")
        if path.is_file():
            _messages = json.loads(path.read_text(encoding="utf8"))


def tr(source, *args):
    message = _messages.get(source, source)
    return message.format(*args) if args else message
