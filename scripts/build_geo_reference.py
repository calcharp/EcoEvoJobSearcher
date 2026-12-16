#!/usr/bin/env python3
"""Download ROR + GeoNames and build the offline geo-reference.sqlite database."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobboards.geo.reference import (  # noqa: E402
    build_reference_from_fixtures,
    connect_reference,
    default_reference_path,
    download_geonames_cities,
    download_ror_dump,
    import_geonames_cities,
    import_ror_into_reference,
    init_reference_schema,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build offline geographic reference DB")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output sqlite path (default: app data geo-reference.sqlite)",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=ROOT / "data" / "geo-raw",
        help="Download cache directory",
    )
    parser.add_argument(
        "--fixtures-only",
        action="store_true",
        help="Build a tiny fixture DB (no network) for tests/dev",
    )
    parser.add_argument(
        "--skip-ror",
        action="store_true",
        help="Skip ROR download/import",
    )
    parser.add_argument(
        "--skip-geonames",
        action="store_true",
        help="Skip GeoNames download/import",
    )
    args = parser.parse_args()
    out = args.out or default_reference_path()

    if args.fixtures_only:
        summary = build_reference_from_fixtures(ROOT / "tests" / "fixtures" / "geo", out)
        print(json.dumps(summary, indent=2))
        return 0

    t0 = time.monotonic()
    if out.exists():
        out.unlink()
    args.cache_dir.mkdir(parents=True, exist_ok=True)

    with connect_reference(out, readonly=False) as conn:
        init_reference_schema(conn)
        if not args.skip_ror:
            print("Downloading ROR dump…")
            zpath, version, url = download_ror_dump(args.cache_dir)
            print(f"Importing ROR {version}…")
            n = import_ror_into_reference(conn, zpath, version, url)
            print(f"  organizations: {n}")
        if not args.skip_geonames:
            print("Downloading GeoNames cities5000…")
            zpath = download_geonames_cities(args.cache_dir)
            print("Importing GeoNames cities…")
            n = import_geonames_cities(conn, zpath)
            print(f"  cities: {n}")

    elapsed = time.monotonic() - t0
    size_mb = out.stat().st_size / (1024 * 1024)
    print(f"Wrote {out} ({size_mb:.1f} MiB) in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
