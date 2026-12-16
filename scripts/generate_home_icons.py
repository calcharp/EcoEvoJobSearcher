#!/usr/bin/env python3
"""Rasterize dark-mode Eco & Evo Jobs home-screen icons from logo.svg."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SVG_PATH = ROOT / "static" / "img" / "logo.svg"
OUT_DIR = ROOT / "static" / "img"

BG = (0x1B, 0x1B, 0x1C, 255)
FRAME = (0xCF, 0xCE, 0xCB, 255)
MOTIF = (0x5B, 0x7A, 0xFF, 255)

# ViewBox is 0..100. Keep essential geometry inside maskable safe zone (~80%).
MASKABLE_SCALE = 0.72
STANDARD_SCALE = 0.78


def parse_groups(svg: str) -> dict[str, list[tuple[float, float, float, float]]]:
    groups: dict[str, list[tuple[float, float, float, float]]] = {}
    for match in re.finditer(
        r'<g\s+class="([^"]+)"[^>]*>(.*?)</g>',
        svg,
        flags=re.DOTALL,
    ):
        name = match.group(1)
        body = match.group(2)
        rects = []
        for r in re.finditer(
            r'<rect\s+x="([^"]+)"\s+y="([^"]+)"\s+width="([^"]+)"\s+height="([^"]+)"\s*/>',
            body,
        ):
            rects.append(tuple(float(r.group(i)) for i in range(1, 5)))
        groups[name] = rects
    if "logo-frame" not in groups or "logo-motif" not in groups:
        raise SystemExit("logo.svg missing logo-frame or logo-motif groups")
    return groups


def render(size: int, *, maskable: bool) -> Image.Image:
    svg = SVG_PATH.read_text(encoding="utf-8")
    groups = parse_groups(svg)
    img = Image.new("RGBA", (size, size), BG)
    draw = ImageDraw.Draw(img)
    scale = (MASKABLE_SCALE if maskable else STANDARD_SCALE) * size / 100.0
    offset = (size - 100 * scale) / 2.0

    def paint(rects: list[tuple[float, float, float, float]], color: tuple[int, int, int, int]) -> None:
        for x, y, w, h in rects:
            x0 = offset + x * scale
            y0 = offset + y * scale
            x1 = offset + (x + w) * scale
            y1 = offset + (y + h) * scale
            draw.rectangle([x0, y0, x1, y1], fill=color)

    paint(groups["logo-frame"], FRAME)
    paint(groups["logo-motif"], MOTIF)
    return img


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        ("apple-touch-icon.png", 180, False),
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
        ("favicon-32.png", 32, False),
        ("favicon-16.png", 16, False),
    ]
    for name, size, maskable in specs:
        path = OUT_DIR / name
        render(size, maskable=maskable).save(path, format="PNG", optimize=True)
        print(f"Wrote {path} ({size}x{size})")

    # Dark-mode reference SVG with hardcoded colors (does not inherit CSS vars).
    svg = SVG_PATH.read_text(encoding="utf-8")
    dark = svg
    dark = re.sub(
        r'(<g\s+class="logo-frame"\s+fill=")[^"]+(")',
        r"\1#CFCECB\2",
        dark,
        count=1,
    )
    dark = re.sub(
        r'(<g\s+class="logo-motif"\s+fill=")[^"]+(")',
        r"\1#5B7AFF\2",
        dark,
        count=1,
    )
    if 'viewBox="0 0 100 100"' in dark and "<rect" in dark:
        dark = dark.replace(
            'viewBox="0 0 100 100" fill="none"',
            'viewBox="0 0 100 100" fill="none"',
            1,
        )
        # Insert solid background rect after opening svg tag.
        dark = re.sub(
            r"(<svg[^>]*>)",
            r'\1\n<rect width="100" height="100" fill="#1B1B1C"/>',
            dark,
            count=1,
        )
    (OUT_DIR / "logo-dark-icon.svg").write_text(dark, encoding="utf-8")
    print(f"Wrote {OUT_DIR / 'logo-dark-icon.svg'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
