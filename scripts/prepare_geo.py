#!/usr/bin/env python3
"""Download Natural Earth 110m GeoJSON basemap layers into static/geo/.

Sources: https://github.com/nvkelso/natural-earth-vector (public domain).
No API keys. Prefer 110m for a compact global Leaflet basemap.
"""

from __future__ import annotations

import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "static" / "geo"

# Raw GitHub first; jsDelivr as fallback CDN.
BASE_RAW = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson"
)
BASE_CDN = (
    "https://cdn.jsdelivr.net/gh/nvkelso/natural-earth-vector@master/geojson"
)

# (source_filename, output_filename, optional)
ASSETS: list[tuple[str, str, bool]] = [
    ("ne_110m_land.geojson", "land-110m.geojson", False),
    ("ne_110m_admin_0_boundary_lines_land.geojson", "boundaries-110m.geojson", False),
    ("ne_110m_lakes.geojson", "lakes-110m.geojson", True),
]

# Skip populated places / 50m land by default — 110m land+boundaries are enough
# for a global job map and keep total assets well under ~3MB.
MAX_OPTIONAL_BYTES = 1_500_000  # skip optional layers larger than this
TARGET_TOTAL_BYTES = 3_000_000


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def download(url: str, dest: Path) -> int:
    """Download url to dest via urllib. Returns byte size written."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "EcoEvo-JobBoards-prepare_geo/1.0"},
    )
    with urllib.request.urlopen(req, context=_ssl_context(), timeout=120) as resp:
        data = resp.read()
    dest.write_bytes(data)
    return len(data)


def download_with_fallback(filename: str, dest: Path) -> tuple[int, str]:
    """Try raw GitHub, then jsDelivr. Returns (bytes, source_url)."""
    errors: list[str] = []
    for base in (BASE_RAW, BASE_CDN):
        url = f"{base}/{filename}"
        try:
            size = download(url, dest)
            return size, url
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("All download sources failed:\n  " + "\n  ".join(errors))


def validate_geojson(path: Path) -> None:
    """Ensure file parses as GeoJSON FeatureCollection (or GeometryCollection)."""
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "type" not in data:
        raise ValueError(f"{path.name}: not a GeoJSON object")


def write_readme(out_dir: Path) -> None:
    readme = out_dir / "README.md"
    readme.write_text(
        """# Natural Earth basemap assets

Local Leaflet GeoJSON layers for EcoEvo JobBoards. No tile API keys.

## Files

| File | Source |
|------|--------|
| `land-110m.geojson` | `ne_110m_land.geojson` |
| `boundaries-110m.geojson` | `ne_110m_admin_0_boundary_lines_land.geojson` |
| `lakes-110m.geojson` | `ne_110m_lakes.geojson` (optional) |

## License

Natural Earth data is in the **public domain**.

> Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com.

See: https://www.naturalearthdata.com/about/terms-of-use/

Source repository: https://github.com/nvkelso/natural-earth-vector

## Refresh

```bash
python scripts/prepare_geo.py
```
""",
        encoding="utf-8",
    )


def fmt_bytes(n: int) -> str:
    if n >= 1_048_576:
        return f"{n / 1_048_576:.2f} MB ({n:,} bytes)"
    if n >= 1024:
        return f"{n / 1024:.1f} KB ({n:,} bytes)"
    return f"{n} bytes"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_readme(OUT_DIR)

    print(f"Output directory: {OUT_DIR}")
    print()

    total = 0
    written: list[tuple[str, int]] = []

    for src_name, out_name, optional in ASSETS:
        dest = OUT_DIR / out_name
        try:
            size, url = download_with_fallback(src_name, dest)
        except RuntimeError as exc:
            if optional:
                print(f"SKIP {out_name}: download failed ({exc})")
                continue
            print(f"ERROR downloading {src_name}:\n{exc}", file=sys.stderr)
            return 1

        if optional and size > MAX_OPTIONAL_BYTES:
            dest.unlink(missing_ok=True)
            print(
                f"SKIP {out_name}: {fmt_bytes(size)} exceeds "
                f"{fmt_bytes(MAX_OPTIONAL_BYTES)} optional limit"
            )
            continue

        try:
            validate_geojson(dest)
        except (json.JSONDecodeError, ValueError) as exc:
            if optional:
                dest.unlink(missing_ok=True)
                print(f"SKIP {out_name}: invalid GeoJSON ({exc})")
                continue
            print(f"ERROR validating {out_name}: {exc}", file=sys.stderr)
            return 1

        # 110m layers are already small; copy as-is (no simplification needed).
        print(f"OK   {out_name:28s} {fmt_bytes(size):>28s}")
        print(f"     from {url}")
        total += size
        written.append((out_name, size))

    print()
    print(f"Total geo assets: {fmt_bytes(total)}")
    if total > TARGET_TOTAL_BYTES:
        print(
            f"WARNING: total exceeds preferred ~{fmt_bytes(TARGET_TOTAL_BYTES)} budget",
            file=sys.stderr,
        )
    else:
        print(f"Within preferred ~{fmt_bytes(TARGET_TOTAL_BYTES)} budget.")

    print()
    print("Final assets:")
    for name, size in written:
        print(f"  {OUT_DIR / name}  ({size} bytes)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
