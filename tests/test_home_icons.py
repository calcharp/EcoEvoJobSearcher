"""Home-screen icon assets and web manifest."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from jobboards.static_publish import write_webmanifest

ROOT = Path(__file__).resolve().parent.parent
IMG = ROOT / "static" / "img"

BG = (0x1B, 0x1B, 0x1C, 255)
FRAME = (0xCF, 0xCE, 0xCB)
MOTIF = (0x5B, 0x7A, 0xFF)


def test_icon_files_exist_with_sizes():
    specs = {
        "apple-touch-icon.png": 180,
        "icon-192.png": 192,
        "icon-512.png": 512,
        "icon-maskable-512.png": 512,
        "favicon-32.png": 32,
        "favicon-16.png": 16,
    }
    for name, size in specs.items():
        path = IMG / name
        assert path.exists(), f"missing {name}"
        with Image.open(path) as im:
            assert im.size == (size, size)
            assert im.mode in {"RGBA", "RGB"}


def test_icons_use_dark_background():
    with Image.open(IMG / "apple-touch-icon.png") as im:
        rgba = im.convert("RGBA")
        corner = rgba.getpixel((2, 2))
        assert corner[:3] == BG[:3]


def test_icons_contain_frame_and_motif_colors():
    with Image.open(IMG / "icon-512.png") as im:
        pixels = set(im.convert("RGBA").getdata())
    frames = {p[:3] for p in pixels}
    assert FRAME in frames
    assert MOTIF in frames
    assert BG[:3] in frames


def test_webmanifest_paths(tmp_path):
    write_webmanifest(tmp_path, "/EcoEvoJobSearcher/")
    data = json.loads((tmp_path / "site.webmanifest").read_text(encoding="utf-8"))
    assert data["name"] == "Eco & Evo Jobs"
    assert data["short_name"] == "EcoEvo Jobs"
    assert data["theme_color"] == "#1B1B1C"
    assert data["background_color"] == "#1B1B1C"
    assert data["start_url"].endswith("index.html")
    assert data["scope"].endswith("/")
    purposes = {i["purpose"] for i in data["icons"]}
    assert "any" in purposes
    assert "maskable" in purposes
    for icon in data["icons"]:
        assert "static/img/" in icon["src"]
        assert not icon["src"].startswith("http")
