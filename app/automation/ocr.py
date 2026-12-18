"""Local Windows OCR. No image, text or model is sent to an external service."""

from __future__ import annotations
import asyncio
import cv2
from app.i18n import tr


def recognize(frame, language="", keyword=""):
    import winrt.runtime as rt
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
    from winrt.windows.storage.streams import DataWriter
    from winrt.windows.globalization import Language

    async def read():
        tags = list(OcrEngine.available_recognizer_languages)
        engine = (
            OcrEngine.try_create_from_language(Language(language.strip()))
            if language.strip()
            else OcrEngine.try_create_from_user_profile_languages()
        )
        if engine is None and not language and tags:
            engine = OcrEngine.try_create_from_language(tags[0])
        if engine is None:
            raise RuntimeError(
                tr("没有可用的 OCR 语言包，已安装：{0}", ", ".join(t.language_tag for t in tags) or "—")
            )
        h, w = frame.shape[:2]
        scale = min(1.0, OcrEngine.max_image_dimension / max(h, w))
        if scale < 1:
            frame2 = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        else:
            frame2 = frame
        bgra = cv2.cvtColor(frame2, cv2.COLOR_BGR2BGRA)
        writer = DataWriter()
        writer.write_bytes(bgra.tobytes())
        image = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(),
            BitmapPixelFormat.BGRA8,
            bgra.shape[1],
            bgra.shape[0],
            BitmapAlphaMode.IGNORE,
        )
        try:
            result = await engine.recognize_async(image)
            lines = list(result.lines)
            text = "\n".join(line.text for line in lines)
            wanted = "".join(keyword.split()).casefold()
            for line in lines:
                words = list(line.words)
                starts = []
                label = ""
                for word in words:
                    token = "".join(word.text.split()).casefold()
                    starts.extend([word.bounding_rect] * len(token))
                    label += token
                if not label or wanted not in label:
                    continue
                index = label.index(wanted)
                boxes = starts[index : index + len(wanted)] if wanted else starts
                x0 = min(b.x for b in boxes)
                x1 = max(b.x + b.width for b in boxes)
                y0 = min(b.y for b in boxes)
                y1 = max(b.y + b.height for b in boxes)
                return text, (round((x0 + x1) / (2 * scale)), round((y0 + y1) / (2 * scale)))
            return text, None
        finally:
            image.close()
            writer.close()

    initialized = False
    try:
        try:
            rt.init_apartment(rt.MTA)
            initialized = True
        except OSError as exc:
            if getattr(exc, "winerror", 0) != -2147417850:
                raise
        return asyncio.run(read())
    finally:
        if initialized:
            rt.uninit_apartment()
