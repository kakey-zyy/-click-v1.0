"""Generate assets/app.ico and app.png (Pillow required, build-time only)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ASSETS.mkdir(exist_ok=True)

SCALE = 1024
AMBER = (217, 164, 65, 255)
BG = (21, 26, 36, 255)

image = Image.new("RGBA", (SCALE, SCALE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)

margin = int(SCALE * 0.06)
radius = int(SCALE * 0.22)
draw.rounded_rectangle(
    [margin, margin, SCALE - margin, SCALE - margin],
    radius=radius,
    fill=BG,
    outline=AMBER,
    width=max(2, int(SCALE * 0.028)),
)

center = SCALE // 2
ring = int(SCALE * 0.19)
stroke = max(3, int(SCALE * 0.038))
draw.ellipse(
    [center - ring, center - ring, center + ring, center + ring],
    outline=AMBER,
    width=stroke,
)
for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
    start = int(ring * 1.72)
    end = int(ring * 0.56)
    draw.line(
        [center + dx * end, center + dy * end, center + dx * start, center + dy * start],
        fill=AMBER,
        width=stroke,
    )

image.resize((256, 256), Image.LANCZOS).save(
    ASSETS / "app.ico",
    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
image.resize((256, 256), Image.LANCZOS).save(ASSETS / "app.png")
print(f"icon written to {ASSETS / 'app.ico'}")
