#!/usr/bin/env python3
"""Benchmark offline geographic resolution against the legacy geo-cache."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobboards.geo.haversine import haversine_km  # noqa: E402
from jobboards.geo.reference import build_reference_from_fixtures, default_reference_path  # noqa: E402
from jobboards.geo.resolve import resolve_place  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark geographic resolver")
    parser.add_argument(
        "--legacy",
        type=Path,
        default=ROOT / "data" / "legacy" / "geo-cache.json",
        help="Legacy geo-cache JSON for comparison",
    )
    parser.add_argument(
        "--reference",
        type=Path,
        default=None,
        help="geo-reference.sqlite path (default: app data or --fixtures)",
    )
    parser.add_argument(
        "--fixtures",
        action="store_true",
        help="Use tiny fixture reference DB",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "data" / "geo-reports",
        help="Directory for CSV/JSON reports",
    )
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    if args.fixtures:
        ref = args.out_dir / "fixture-ref.sqlite"
        args.out_dir.mkdir(parents=True, exist_ok=True)
        build_reference_from_fixtures(ROOT / "tests" / "fixtures" / "geo", ref)
    else:
        ref = args.reference or default_reference_path()
        if not ref.is_file():
            print(f"Reference DB not found: {ref}", file=sys.stderr)
            print("Run: python scripts/build_geo_reference.py", file=sys.stderr)
            return 1

    legacy = json.loads(args.legacy.read_text(encoding="utf-8"))
    entries = legacy.get("entries") or []
    if args.limit:
        entries = entries[: args.limit]

    args.out_dir.mkdir(parents=True, exist_ok=True)
    methods: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    buckets = Counter()
    disagreements = []
    unresolved = []

    t0 = time.monotonic()
    for e in entries:
        inst = e.get("institution") or ""
        loc = e.get("location") or ""
        res = resolve_place(inst, loc, reference_path=ref)
        methods[res.resolution_method] += 1
        statuses[res.resolution_status] += 1
        old_lat, old_lon = e.get("lat"), e.get("lon")
        if res.ok() and old_lat is not None and old_lon is not None:
            d = haversine_km(float(old_lat), float(old_lon), res.latitude, res.longitude)
            for thr in (10, 50, 100, 500, 1000):
                if d > thr:
                    buckets[f">{thr}km"] += 1
            if d > 50:
                disagreements.append(
                    {
                        "institution": inst,
                        "location": loc,
                        "legacy_query": e.get("query"),
                        "legacy_display": e.get("display_name"),
                        "legacy_lat": old_lat,
                        "legacy_lon": old_lon,
                        "new_method": res.resolution_method,
                        "new_name": res.matched_name,
                        "new_city": res.matched_city,
                        "new_country": res.matched_country,
                        "new_lat": res.latitude,
                        "new_lon": res.longitude,
                        "distance_km": round(d, 1),
                        "precision": res.precision,
                        "reason": res.diagnostic_reason,
                    }
                )
        elif not res.ok():
            unresolved.append(
                {
                    "institution": inst,
                    "location": loc,
                    "legacy_had_coords": old_lat is not None,
                    "status": res.resolution_status,
                    "reason": res.diagnostic_reason,
                }
            )
    elapsed = time.monotonic() - t0

    summary = {
        "places": len(entries),
        "elapsed_sec": round(elapsed, 2),
        "places_per_sec": round(len(entries) / elapsed, 1) if elapsed else None,
        "methods": dict(methods),
        "statuses": dict(statuses),
        "distance_exceeds": dict(buckets),
        "disagreements_over_50km": len(disagreements),
        "unresolved": len(unresolved),
        "reference": str(ref),
        "legacy": str(args.legacy),
    }
    (args.out_dir / "benchmark_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    with open(args.out_dir / "disagreements.csv", "w", encoding="utf-8", newline="") as f:
        if disagreements:
            w = csv.DictWriter(f, fieldnames=list(disagreements[0].keys()))
            w.writeheader()
            w.writerows(disagreements)
    with open(args.out_dir / "unresolved.csv", "w", encoding="utf-8", newline="") as f:
        if unresolved:
            w = csv.DictWriter(f, fieldnames=list(unresolved[0].keys()))
            w.writeheader()
            w.writerows(unresolved)

    print(json.dumps(summary, indent=2))
    print(f"Reports written under {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
