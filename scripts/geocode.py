#!/usr/bin/env python3
"""Resolve job locations offline using ROR + GeoNames (+ manual overrides)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobboards.db import init_db  # noqa: E402
from jobboards.geocode import (  # noqa: E402
    export_geo_cache,
    geo_stats,
    run_geocode_all,
    run_geocode_retry_all,
)
from jobboards.geo.store import resolve_and_store  # noqa: E402
from jobboards.db import connect  # noqa: E402


def _print_stats(label: str) -> None:
    stats = geo_stats()
    print(
        f"{label}: {stats['cached']} mapped, "
        f"{stats['failed']} failed/unresolved, "
        f"{stats['pending']} pending "
        f"(of {stats['total_places']} distinct places)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Offline geographic resolution for EcoEvo Job Searcher"
    )
    parser.add_argument(
        "--retry-unresolved",
        action="store_true",
        help="Force re-resolve previously unresolved places",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Force re-resolve every distinct institution/location in jobs.db",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max places to process this run",
    )
    parser.add_argument(
        "--export",
        nargs="?",
        const=str(ROOT / "data" / "geo-resolutions-export.json"),
        metavar="PATH",
        help="Export resolution table after running",
    )
    args = parser.parse_args()

    init_db()
    _print_stats("Before")

    if args.rebuild:
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT institution, COALESCE(location, '') AS location
                FROM jobs WHERE COALESCE(institution, '') != ''
                """
            ).fetchall()
        n = 0
        for r in rows:
            if args.limit is not None and n >= args.limit:
                break
            resolve_and_store(r["institution"], r["location"] or None, force=True)
            n += 1
        print(f"Rebuilt {n} place(s)")
    elif args.retry_unresolved:
        n = run_geocode_retry_all(max_total=args.limit)
        print(f"Retried {n} unresolved place(s)")
    else:
        n = run_geocode_all(max_total=args.limit)
        print(f"Resolved {n} new place(s)")

    _print_stats("After")
    if args.export:
        path = Path(args.export)
        count = export_geo_cache(path)
        print(f"Exported {count} rows -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
