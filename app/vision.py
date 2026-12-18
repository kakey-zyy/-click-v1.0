"""Template matching helpers (OpenCV + numpy)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.i18n import tr


@dataclass
class Match:
    x: int
    y: int
    w: int
    h: int
    score: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def as_dict(self) -> dict:
        return {
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
            "cx": self.cx,
            "cy": self.cy,
            "score": self.score,
        }


def imread_unicode(path: str | Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    if data.size == 0:
        raise ValueError(tr("无法读取图片: {0}", path))
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(tr("无法解析图片: {0}", path))
    return image


def imwrite_unicode(path: str | Path, image: np.ndarray) -> None:
    suffix = Path(path).suffix or ".png"
    ok, buffer = cv2.imencode(suffix, image)
    if not ok:
        raise ValueError(tr("无法编码图片: {0}", path))
    Path(path).write_bytes(buffer.tobytes())


def match_template(
    frame: np.ndarray,
    template: np.ndarray,
    threshold: float = 0.85,
    grayscale: bool = True,
    max_results: int = 30,
) -> list[Match]:
    if frame is None or template is None or frame.size == 0 or template.size == 0:
        return []
    fh, fw = frame.shape[:2]
    th, tw = template.shape[:2]
    if tw > fw or th > fh:
        return []

    search = frame
    needle = template
    if grayscale:
        search = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        needle = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)

    # 低纹理模板（纯色按钮、色块）会让 CCOEFF 的方差趋近 0，改用平方差匹配
    gray_template = needle if needle.ndim == 2 else cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
    flat_template = float(gray_template.std()) < 4.0
    try:
        if flat_template:
            raw = cv2.matchTemplate(search, needle, cv2.TM_SQDIFF_NORMED)
            result = np.clip(1.0 - raw, 0.0, 1.0)
        else:
            result = cv2.matchTemplate(search, needle, cv2.TM_CCOEFF_NORMED)
    except cv2.error:
        return []
    result = np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0)

    ys, xs = np.where(result >= float(threshold))
    if len(xs) == 0:
        return []

    scores = result[ys, xs]
    order = np.argsort(scores)[::-1]
    kept: list[Match] = []
    for index in order:
        x = int(xs[index])
        y = int(ys[index])
        score = float(scores[index])
        cx = x + tw / 2.0
        cy = y + th / 2.0
        duplicate = False
        for other in kept:
            if abs(cx - other.cx) < tw * 0.6 and abs(cy - other.cy) < th * 0.6:
                duplicate = True
                break
        if duplicate:
            continue
        kept.append(Match(x, y, tw, th, round(score, 4)))
        if len(kept) >= max_results:
            break
    return kept
