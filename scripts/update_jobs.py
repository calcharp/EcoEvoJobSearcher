#!/usr/bin/env python3
"""Scrape job sources and resolve geography offline (no static publish)."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobboards.db import connect, init_db, job_stats  # noqa: E402
from jobboards.geocode import (  # noqa: E402
    geo_stats,
    get_pending_places,
    run_geocode_all,
    run_geocode_retry_all,
    run_job_geocode_all,
    validate_snapshot_geography,
)
from jobboards.geo.reference import (  # noqa: E402
    ReferenceValidationError,
    default_reference_path,
    validate_reference_database,
)
from jobboards.scrape.runner import ScrapeState, scrape_all  # noqa: E402


def _log(msg: str) -> None:
    print(msg, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh job data + offline geocoding")
    parser.add_argument("--skip-scrape", action="store_true")
    parser.add_argument("--skip-geocode", action="store_true")
    parser.add_argument("--geocode-limit", type=int, default=None)
    parser.add_argument(
        "--rebuild-geography",
        action="store_true",
        help="Force re-resolve previously unresolved / stale places and jobs",
    )
    parser.add_argument(
        "--allow-missing-reference",
        action="store_true",
        help="Do not require a geographic reference database",
    )
    parser.add_argument(
        "--min-organizations",
        type=int,
        default=int(os.environ.get("JOBBOARDS_MIN_ORGS", "1")),
        help="Minimum organization rows required in the reference DB",
    )
    args = parser.parse_args()

    t_all = time.monotonic()
    _log("Loading job database…")
    t0 = time.monotonic()
    init_db()
    _log(f"Job database ready in {time.monotonic() - t0:.1f}s — {job_stats()}")

    if not args.skip_geocode and not args.allow_missing_reference:
        _log(f"Validating geographic reference ({default_reference_path()})…")
        t0 = time.monotonic()
        try:
            info = validate_reference_database(
                min_organizations=max(1, args.min_organizations),
                min_cities=1,
            )
        except ReferenceValidationError as exc:
            _log(f"ERROR: {exc}")
            return 2
        _log(
            f"Geographic reference OK in {time.monotonic() - t0:.1f}s — "
            f"{info['organizations']:,} orgs, {info['cities']:,} cities"
        )

    if not args.skip_scrape:
        state = ScrapeState()
        started = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        state.update(phase="starting", message="Scraping…", started_at=started)
        _log("Scraping sources (ecoevojobs → EvolDir)…")
        t0 = time.monotonic()
        stop_watch = threading.Event()

        def _progress_loop() -> None:
            last = ""
            while not stop_watch.wait(10):
                snap = state.snapshot()
                phase = snap.get("phase") or ""
                key = f"{phase}|{snap.get('ecoevo_done')}|{snap.get('evoldir_done')}"
                if key == last:
                    continue
                last = key
                elapsed = time.monotonic() - t0
                if phase == "ecoevojobs":
                    _log(
                        f"[scrape] ecoevojobs {snap.get('ecoevo_done')}/{snap.get('ecoevo_total')} "
                        f"— {elapsed:.0f}s"
                    )
                elif phase == "evoldir":
                    _log(
                        f"[scrape] EvolDir {snap.get('evoldir_done')}/{snap.get('evoldir_total')} "
                        f"— {elapsed:.0f}s"
                    )
                elif phase and phase not in ("idle",):
                    _log(f"[scrape] phase={phase} — {snap.get('message')} — {elapsed:.0f}s")

        watcher = threading.Thread(target=_progress_loop, daemon=True)
        watcher.start()
        scrape_all(state)
        stop_watch.set()
        if state.phase == "error":
            _log(f"Scrape error: {state.error}")
            return 1
        for w in state.warnings or []:
            _log(f"Warning: {w}")
        _log(
            f"Scrape finished in {time.monotonic() - t0:.1f}s — "
            f"ecoevo={state.ecoevo_count} evoldir={state.evoldir_count} — {job_stats()}"
        )
    else:
        _log("Skipping scrape (--skip-scrape)")
        with connect() as conn:
            conn.execute(
                "DELETE FROM jobs WHERE source NOT IN ('ecoevojobs', 'evoldir')"
            )
        _log(f"Inactive sources cleared — {job_stats()}")

    if not args.skip_geocode:
        _log("Enumerating pending geographic locations…")
        t0 = time.monotonic()
        pending_n = len(get_pending_places(limit=args.geocode_limit))
        _log(f"Pending places: {pending_n:,} (enumerated in {time.monotonic() - t0:.1f}s)")
        _log("Resolving locations offline…")
        g0 = time.monotonic()
        if args.rebuild_geography:
            n = run_geocode_retry_all(max_total=args.geocode_limit)
            _log(f"Rebuild retry finished: {n} places in {time.monotonic() - g0:.1f}s")
            g0 = time.monotonic()
        n = run_geocode_all(max_total=args.geocode_limit)
        _log(f"Geocode finished: {n} places in {time.monotonic() - g0:.1f}s — {geo_stats()}")
        g1 = time.monotonic()
        # On rebuild, clear job links so EvolDir evidence is reapplied
        if args.rebuild_geography:
            with connect() as conn:
                try:
                    conn.execute("DELETE FROM job_geo_links")
                except Exception:
                    pass
        nj = run_job_geocode_all(max_total=args.geocode_limit)
        _log(f"Job-aware geocode finished: {nj} jobs in {time.monotonic() - g1:.1f}s")
        _log("Validating geographic coverage…")
        summary = validate_snapshot_geography()
        cov = summary["coverage"]
        _log(
            f"Coverage: {cov['jobs_on_map']:,}/{cov['jobs_total']:,} mapped "
            f"(campus={cov.get('jobs_campus_precision', 0)}, "
            f"city={cov.get('jobs_city_precision', 0)}, "
            f"unresolved={cov.get('jobs_unresolved', 0)}, "
            f"pending={cov.get('jobs_pending', 0)})"
        )
    else:
        _log("Skipping geocode (--skip-geocode)")

    _log(f"update_jobs total elapsed {time.monotonic() - t_all:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
