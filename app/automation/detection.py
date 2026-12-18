"""Optional CPU inference for local, explicitly installed YOLO ONNX detectors."""

from pathlib import Path
import math
import cv2
import numpy as np
from app.config import DATA_DIR
from app.i18n import tr

MODEL_DIR = DATA_DIR / "models"


def model_path(name):
    if (
        not isinstance(name, str)
        or not name
        or Path(name).name != name
        or ":" in name
        or Path(name).suffix.lower() != ".onnx"
        or Path(name).is_reserved()
    ):
        return None
    path = MODEL_DIR / name
    if not path.is_file() or path.is_symlink() or path.resolve().parent != MODEL_DIR.resolve():
        return None
    return path


def decode(output, format_id, scale, px, py, w, h, confidence, desired):
    """Return the strongest eligible box. Regions use client pixel coordinates."""
    data = np.asarray(output)
    if data.ndim == 3 and data.shape[0] == 1:
        data = data[0]
    if data.ndim != 2:
        raise ValueError(tr("不支持的模型输出：{0}", data.shape))
    if format_id == "v8":
        data = data.T
    if format_id == "nms":
        if data.shape[1] != 6:
            raise ValueError(tr("不支持的模型输出：{0}", data.shape))
        scores = data[:, 4]
        classes = data[:, 5].astype(np.int32)
    else:
        start = 5 if format_id == "v5" else 4
        if data.shape[1] <= start or data.shape[1] > 4096:
            raise ValueError(tr("不支持的模型输出：{0}", data.shape))
        classes = np.argmax(data[:, start:], axis=1)
        scores = data[np.arange(len(data)), classes + start]
        if start == 5:
            scores = scores * data[:, 4]
    valid = np.flatnonzero(
        np.isfinite(scores) & (scores >= confidence) & ((desired == -1) | (classes == desired))
    )
    for index in valid[np.argsort(-scores[valid])]:
        a, b, c, d = map(float, data[index, :4])
        if not all(math.isfinite(v) for v in (a, b, c, d)):
            continue
        if format_id == "nms":
            x1, y1, x2, y2 = a, b, c, d
        else:
            x1, y1, x2, y2 = a - c / 2, b - d / 2, a + c / 2, b + d / 2
        left = max(0, (x1 - px) / scale)
        top = max(0, (y1 - py) / scale)
        right = min(w, (x2 - px) / scale)
        bottom = min(h, (y2 - py) / scale)
        if right <= left or bottom <= top:
            continue
        return (int((left + right) / 2), int((top + bottom) / 2), int(classes[index]), float(scores[index]))
    return None


class Detector:
    def __init__(self, path):
        self.id = path.name, path.stat().st_mtime_ns
        if path.stat().st_size > 512 * 1024**2:
            raise ValueError(tr("模型文件过大"))
        self.net = cv2.dnn.readNetFromONNX(np.fromfile(str(path), dtype=np.uint8))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)

    def run(self, frame, options):
        size = int(options.get("size", 640))
        if not 32 <= size <= 2048:
            raise ValueError(str(size))
        h, w = frame.shape[:2]
        scale = min(size / w, size / h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        px, py = (size - nw) // 2, (size - nh) // 2
        padded = np.full((size, size, 3), 114, np.uint8)
        padded[py : py + nh, px : px + nw] = cv2.resize(frame, (nw, nh))
        blob = cv2.dnn.blobFromImage(padded, 1 / 255.0, (size, size), swapRB=True)
        self.net.setInput(blob)
        return decode(
            self.net.forward(),
            options.get("format", "v8"),
            scale,
            px,
            py,
            w,
            h,
            float(options.get("threshold", 0.5)),
            int(options.get("class_id", -1)),
        )
