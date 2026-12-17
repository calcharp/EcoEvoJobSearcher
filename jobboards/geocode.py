"""
Geographic resolution entrypoints.

Production resolution is offline (ROR + GeoNames + overrides) via jobboards.geo.
This module keeps stable import paths used by the rest of the app and removes
the legacy Photon/Nominatim + location-fallback contamination paths.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from jobboards.db import connect, make_id
from jobboards.geo.normalize import resolution_input_key
from jobboards.geo.resolve import resolve_place
from jobboards.geo.store import (
    get_geo_for_keys as _get_geo_for_keys_linked,
    get_job_geo as _get_job_geo,
    init_resolution_schema,
    link_place,
    list_map_jobs as _list_map_jobs,
    map_coverage_summary as _map_coverage_summary,
    resolve_and_store,
    save_resolution,
)

# Re-exports for static_publish / scripts
get_job_geo = _get_job_geo
list_map_jobs = _list_map_jobs
map_coverage_summary = _map_coverage_summary


def init_geo_schema(conn) -> None:
    """Initialize both legacy stub table (read-only compat) and new resolutions."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS geo_cache (
            place_key TEXT PRIMARY KEY,
            institution TEXT NOT NULL,
            location TEXT,
            query TEXT NOT NULL,
            lat REAL,
            lon REAL,
            precision TEXT,
            display_name TEXT,
            geocoded_at TEXT,
            error TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_geo_cache_coords ON geo_cache(lat, lon);
        """
    )
    init_resolution_schema(conn)


def place_key(institution: str, location: Optional[str]) -> str:
    inst = " ".join((institution or "").strip().lower().split())
    loc = " ".join((location or "").strip().lower().split())
    return make_id("geo", inst, loc)


def get_geo_for_keys(keys: list[str]) -> dict[str, dict[str, Any]]:
    return _get_geo_for_keys_linked(keys)


def get_place_map_status(institution: str, location: Optional[str] = None) -> str:
    if not (institution or "").strip():
        return "no_institution"
    geo = get_job_geo(institution, location)
    if geo:
        return "mapped"
    key = resolution_input_key(institution, location)
    from jobboards.geo.store import get_resolution

    row = get_resolution(key)
    if not row:
        return "pending"
    return "unresolved"


_TERMINAL_STATUSES = frozenset(
    {
        "resolved",
        "remote",
        "insufficient_information",
        "ambiguous",
        "geographic_conflict",
        "no_match",
    }
)


def _distinct_job_places() -> list[tuple[str, str]]:
    with connect() as conn:
        init_geo_schema(conn)
        rows = conn.execute(
            """
            SELECT DISTINCT institution, COALESCE(location, '') AS location
            FROM jobs
            WHERE COALESCE(institution, '') != ''
            ORDER BY institution, location
            """
        ).fetchall()
    return [(r["institution"], r["location"]) for r in rows]


def get_pending_places(limit: int | None = None) -> list[tuple[str, str, str]]:
    """
    Return distinct (place_key, institution, location) still needing resolution.

    Scans every distinct job place (no LIMIT * 20 truncation). A finite
    ``limit`` only caps how many are returned for this call.

    Terminal failures recorded under an older resolver_version are treated as
    pending again so rule changes take effect.
    """
    from jobboards.geo.resolve import ResolverVersion
    from jobboards.geo.store import get_resolution

    if limit is not None and limit <= 0:
        return []

    out: list[tuple[str, str, str]] = []
    for inst, loc in _distinct_job_places():
        key = resolution_input_key(inst, loc)
        existing = get_resolution(key)
        if existing and existing.get("latitude") is not None:
            # Revisit automated successes when resolver version changes
            if (
                existing.get("manually_verified")
                or existing.get("resolver_version") == ResolverVersion
            ):
                continue
        if (
            existing
            and existing.get("resolution_status") in _TERMINAL_STATUSES
            and existing.get("resolver_version") == ResolverVersion
        ):
            continue
        out.append((place_key(inst, loc), inst, loc))
        if limit is not None and len(out) >= limit:
            break
    return out


def get_failed_places(limit: int | None = None) -> list[tuple[str, str, str]]:
    """Places that were attempted and ended unresolved (eligible for retry)."""
    from jobboards.geo.store import get_resolution

    if limit is not None and limit <= 0:
        return []

    out: list[tuple[str, str, str]] = []
    for inst, loc in _distinct_job_places():
        key = resolution_input_key(inst, loc)
        existing = get_resolution(key)
        if not existing:
            continue
        if existing.get("latitude") is not None:
            continue
        if existing.get("manually_verified"):
            continue
        if existing.get("resolution_status") not in _TERMINAL_STATUSES | {"transient_error"}:
            continue
        out.append((place_key(inst, loc), inst, loc))
        if limit is not None and len(out) >= limit:
            break
    return out


def geo_stats() -> dict[str, int]:
    with connect() as conn:
        init_geo_schema(conn)
        total_places = conn.execute(
            """
            SELECT COUNT(*) AS c FROM (
                SELECT DISTINCT institution, COALESCE(location, '') FROM jobs
                WHERE COALESCE(institution, '') != ''
            )
            """
        ).fetchone()["c"]
        cached = conn.execute(
            "SELECT COUNT(*) AS c FROM geo_resolutions WHERE latitude IS NOT NULL"
        ).fetchone()["c"]
        failed = conn.execute(
            """
            SELECT COUNT(*) AS c FROM geo_resolutions
            WHERE latitude IS NULL AND resolution_status != 'pending'
            """
        ).fetchone()["c"]
    pending = max(total_places - cached - failed, 0)
    return {
        "total_places": total_places,
        "cached": cached,
        "failed": failed,
        "pending": pending,
    }


def geocode_place(institution: str, location: Optional[str]) -> dict[str, Any]:
    """Resolve one place offline and persist."""
    res = resolve_and_store(institution, location)
    key = place_key(institution, location or "")
    if res.ok():
        return {
            "place_key": key,
            "ok": True,
            "lat": res.latitude,
            "lon": res.longitude,
            "precision": res.precision,
            "display_name": res.matched_name or res.matched_city,
        }
    return {"place_key": key, "ok": False, "status": res.resolution_status, "reason": res.diagnostic_reason}


def run_geocode_batch(max_places: int = 200) -> int:
    """Process up to ``max_places`` pending places once (no inner retry loop)."""
    return run_geocode_all(max_total=max_places)


def run_geocode_retry_batch(max_places: int = 200) -> int:
    return run_geocode_retry_all(max_total=max_places)


def _process_place_snapshot(
    places: list[tuple[str, str, str]],
    *,
    force: bool,
    progress_every: int = 50,
) -> dict[str, int]:
    """Process each place at most once; never re-queue within this invocation."""
    import time

    total = len(places)
    resolved = 0
    unresolved = 0
    t0 = time.monotonic()
    if total:
        print(f"Resolving {total:,} distinct places", flush=True)
    for i, (_, inst, loc) in enumerate(places, start=1):
        if force:
            res = resolve_and_store(inst, loc or None, force=True)
            ok = res.ok()
        else:
            result = geocode_place(inst, loc or None)
            ok = bool(result.get("ok"))
        if ok:
            resolved += 1
        else:
            unresolved += 1
        if progress_every and (i % progress_every == 0 or i == total):
            elapsed = time.monotonic() - t0
            print(
                f"{i:,}/{total:,} processed — {resolved:,} resolved — "
                f"{unresolved:,} unresolved — {elapsed:.1f}s",
                flush=True,
            )
    remaining = len(get_pending_places())
    print(
        f"Geographic pass done: {resolved:,} resolved, {unresolved:,} unresolved, "
        f"{remaining:,} still pending — {time.monotonic() - t0:.1f}s",
        flush=True,
    )
    return {
        "processed": total,
        "resolved": resolved,
        "unresolved": unresolved,
        "pending_remaining": remaining,
    }


def run_geocode_all(max_total: Optional[int] = None) -> int:
    """
    Finite geographic update: snapshot pending keys once, process each at most once.

    ``max_total=0`` processes nothing. Unresolved rows may be retried on a later run.
    """
    if max_total is not None and max_total <= 0:
        print("Geocode limit is 0 — skipping resolution", flush=True)
        return 0
    pending = get_pending_places(limit=max_total)
    summary = _process_place_snapshot(pending, force=False)
    return summary["processed"]


def run_geocode_retry_all(max_total: Optional[int] = None) -> int:
    """Finite retry of previously unresolved places (one attempt each)."""
    if max_total is not None and max_total <= 0:
        return 0
    failed = get_failed_places(limit=max_total)
    summary = _process_place_snapshot(failed, force=True)
    return summary["processed"]


def run_job_geocode_all(max_total: Optional[int] = None) -> int:
    """
    Job-aware geographic pass (EvolDir evidence + weak institutions).

    Processes each selected job at most once. Safe to run after place geocode.
    """
    import time

    from jobboards.db import connect
    from jobboards.geo.job_resolve import init_job_geo_schema, resolve_job
    from jobboards.geo.resolve import ResolverVersion

    if max_total is not None and max_total <= 0:
        return 0

    with connect() as conn:
        init_job_geo_schema(conn)
        rows = conn.execute(
            """
            SELECT id, source, institution, location, source_slug, description_raw,
                   title, subject_area, url
            FROM jobs
            WHERE source = 'evoldir'
               OR LOWER(TRIM(COALESCE(institution, ''))) IN ('u', 'usa', 'job', 'natural', 'east', 'royal')
               OR TRIM(COALESCE(institution, '')) = ''
            ORDER BY posted_at DESC
            """
        ).fetchall()
        jobs = [dict(r) for r in rows]

    # Skip jobs already linked at current resolver version with a successful map
    pending_jobs: list[dict[str, Any]] = []
    with connect() as conn:
        init_job_geo_schema(conn)
        for job in jobs:
            link = conn.execute(
                "SELECT resolver_version, resolution_key FROM job_geo_links WHERE job_id = ?",
                (job["id"],),
            ).fetchone()
            if (
                link
                and link["resolver_version"] == ResolverVersion
                and link["resolution_key"]
            ):
                res = conn.execute(
                    "SELECT latitude FROM geo_resolutions WHERE resolution_key = ?",
                    (link["resolution_key"],),
                ).fetchone()
                if res and res["latitude"] is not None:
                    continue
                # Keep unresolved at current version only if force-retry desired;
                # skip to avoid reprocessing unchanged terminal failures every run.
                continue
            pending_jobs.append(job)
            if max_total is not None and len(pending_jobs) >= max_total:
                break

    total = len(pending_jobs)
    if not total:
        print("Job-aware geocode: nothing pending", flush=True)
        return 0
    print(f"Job-aware resolving {total:,} jobs ({ResolverVersion})", flush=True)
    t0 = time.monotonic()
    resolved = 0
    for i, job in enumerate(pending_jobs, start=1):
        result = resolve_job(job, force=False)
        if result.resolution and result.resolution.ok():
            resolved += 1
        if i % 50 == 0 or i == total:
            print(
                f"jobs {i:,}/{total:,} — {resolved:,} mapped — {time.monotonic() - t0:.1f}s",
                flush=True,
            )
    print(
        f"Job-aware geocode done: {resolved:,}/{total:,} newly mapped — "
        f"{time.monotonic() - t0:.1f}s",
        flush=True,
    )
    return total


def validate_snapshot_geography() -> dict[str, Any]:
    """Raise if the jobs DB looks like geography was never processed."""
    from jobboards.geo.store import map_coverage_summary

    stats = geo_stats()
    coverage = map_coverage_summary()
    pending = get_pending_places()
    if stats["total_places"] > 0 and stats["cached"] == 0 and stats["failed"] == 0:
        raise RuntimeError(
            "Geographic snapshot validation failed: no resolutions recorded "
            f"for {stats['total_places']} distinct places"
        )
    if coverage["jobs_total"] > 0 and coverage["jobs_on_map"] == 0 and not pending:
        # All processed but none mapped can be legitimate; only fail if none processed.
        pass
    if coverage["jobs_total"] > 50 and coverage["jobs_on_map"] == 0 and len(pending) > 0:
        raise RuntimeError(
            "Geographic snapshot validation failed: "
            f"{coverage['jobs_on_map']} mapped / {coverage['jobs_total']} jobs, "
            f"{len(pending)} places still pending (resolution incomplete)"
        )
    if coverage["jobs_total"] > 50 and coverage["jobs_on_map"] == 0:
        raise RuntimeError(
            "Geographic snapshot validation failed: zero mapped jobs after resolution"
        )
    campus = coverage.get("jobs_campus_precision", 0)
    city = coverage.get("jobs_city_precision", 0)
    if campus + city != coverage["jobs_on_map"]:
        raise RuntimeError(
            "Geographic coverage inconsistency: "
            f"campus({campus})+city({city}) != on_map({coverage['jobs_on_map']})"
        )
    return {"geo_stats": stats, "coverage": coverage, "pending": len(pending)}


def import_geo_cache(path: Path) -> int:
    """
    Legacy seed import — DISABLED for overwrites.

    The historical data/geo-cache.json is treated as untrusted. Imports are
    ignored so older contaminated seeds cannot overwrite newer validations.
    Use scripts/benchmark_geography.py to compare against the legacy file.
    """
    if not path.is_file():
        return 0
    # Intentionally no-op for production safety (spec §3.C / §3.E).
    return 0


def export_geo_cache(path: Path) -> int:
    """Export current geo_resolutions for diagnostics (not a production seed)."""
    with connect() as conn:
        init_geo_schema(conn)
        rows = conn.execute(
            """
            SELECT resolution_key AS place_key, institution_original AS institution,
                   location_original AS location, matched_name AS query,
                   latitude AS lat, longitude AS lon, precision, matched_name AS display_name,
                   resolved_at AS geocoded_at, diagnostic_reason AS error
            FROM geo_resolutions
            ORDER BY resolution_key
            """
        ).fetchall()
    entries = [dict(r) for r in rows]
    payload = {
        "version": 2,
        "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "entries": entries,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(entries)


# Explicitly removed contamination APIs (raise if anything still calls them)
def _cached_location_fallback(*_a, **_k):
    raise RuntimeError(
        "_cached_location_fallback has been removed — it contaminated coordinates"
    )


def repair_geo_cache_location_fallbacks() -> int:
    raise RuntimeError(
        "repair_geo_cache_location_fallbacks has been removed — it contaminated coordinates"
    )
