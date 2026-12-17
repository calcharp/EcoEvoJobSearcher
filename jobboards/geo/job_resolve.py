"""Job-aware geographic resolution (place cache + per-job links)."""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from jobboards.geo.evoldir_evidence import (
    EvolDirEvidence,
    evidence_fingerprint,
    extract_evoldir_evidence,
)
from jobboards.geo.normalize import (
    distinctive_tokens,
    is_generic_institution,
    normalize_name,
    resolution_input_key,
)
from jobboards.geo.reference import connect_reference, default_reference_path, lookup_org_by_normalized_name
from jobboards.geo.resolve import Resolution, ResolverVersion, resolve_place
from jobboards.geo.store import (
    get_resolution,
    init_resolution_schema,
    link_place,
    save_resolution,
)

JOB_GEO_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_geo_links (
    job_id TEXT PRIMARY KEY,
    resolution_key TEXT,
    evidence_fingerprint TEXT,
    resolver_version TEXT,
    reference_version TEXT,
    overrides_version TEXT,
    method TEXT,
    diagnostic_reason TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_geo_res ON job_geo_links(resolution_key);
CREATE INDEX IF NOT EXISTS idx_job_geo_fp ON job_geo_links(evidence_fingerprint);
"""


@dataclass
class JobGeoResult:
    job_id: str
    resolution: Optional[Resolution]
    evidence: Optional[EvolDirEvidence]
    method: str
    reused_place: bool = False


def init_job_geo_schema(conn) -> None:
    init_resolution_schema(conn)
    conn.executescript(JOB_GEO_SCHEMA)


def _input_fingerprint(job: dict[str, Any], evidence_fp: str) -> str:
    parts = [
        normalize_name(job.get("institution") or ""),
        normalize_name(job.get("location") or ""),
        normalize_name(job.get("source_slug") or ""),
        evidence_fp,
        ResolverVersion,
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:20]
    return digest


def _lookup_name_callback(conn: sqlite3.Connection):
    cache: dict[str, bool] = {}

    def lookup(norm: str) -> bool:
        if norm in cache:
            return cache[norm]
        rows = lookup_org_by_normalized_name(conn, norm)
        # Prefer non-acronym hits for description phrases
        ok = any(
            r["name_type"] and "acronym" not in (r["name_type"] or "").lower()
            for r in rows
        ) or bool(rows and len(norm.split()) >= 3)
        cache[norm] = bool(ok and rows)
        return cache[norm]

    return lookup


def resolve_job(
    job: dict[str, Any],
    *,
    reference_path: Path | None = None,
    force: bool = False,
) -> JobGeoResult:
    """
    Resolve geography for a single job, using EvolDir evidence when needed.

    Always writes/updates job_geo_links. Reuses place-level geo_resolutions when
    the resolved institution+location identity is shared and non-generic.
    """
    from jobboards.db import connect, make_id
    from jobboards.geo.overrides import overrides_fingerprint
    from jobboards.geo.resolve import _now, _ref_versions

    job_id = job["id"]
    source = (job.get("source") or "").lower()
    ref_path = reference_path or default_reference_path()

    evidence: Optional[EvolDirEvidence] = None
    institution = job.get("institution") or ""
    location = job.get("location") or ""

    with connect() as conn:
        init_job_geo_schema(conn)
        if not force:
            existing = conn.execute(
                "SELECT * FROM job_geo_links WHERE job_id = ?", (job_id,)
            ).fetchone()
        else:
            existing = None

    # Build evidence for EvolDir (and for weak institutions generally)
    need_evidence = source == "evoldir" or is_generic_institution(institution)
    if need_evidence and ref_path.is_file():
        with connect_reference(ref_path, readonly=True) as rconn:
            lookup = _lookup_name_callback(rconn)
            evidence = extract_evoldir_evidence(
                source_slug=job.get("source_slug"),
                description_raw=job.get("description_raw"),
                institution=institution,
                location=location,
                lookup_normalized_name=lookup if source == "evoldir" else None,
            )
    elif need_evidence:
        evidence = extract_evoldir_evidence(
            source_slug=job.get("source_slug"),
            description_raw=job.get("description_raw"),
            institution=institution,
            location=location,
        )

    ev_fp = evidence_fingerprint(evidence) if evidence else ""
    fp = _input_fingerprint(job, ev_fp)

    if existing and not force:
        if (
            existing["evidence_fingerprint"] == fp
            and existing["resolver_version"] == ResolverVersion
            and existing["resolution_key"]
        ):
            res = get_resolution(existing["resolution_key"])
            if res:
                return JobGeoResult(
                    job_id=job_id,
                    resolution=Resolution(**{k: res.get(k) for k in Resolution.__dataclass_fields__}),  # type: ignore[arg-type]
                    evidence=evidence,
                    method=existing["method"] or "cache",
                    reused_place=True,
                )

    # Choose institution/location for place resolution
    try_pairs: list[tuple[str, Optional[str], str]] = []
    if evidence and not evidence.is_remote:
        loc_str = evidence.as_location_string() or location or None
        for cand in evidence.institution_candidates[:5]:
            if is_generic_institution(cand):
                continue
            try_pairs.append((cand, loc_str, "evoldir_evidence"))
        # Prefer original non-generic institution with evidence location
        if institution and not is_generic_institution(institution) and loc_str:
            try_pairs.insert(0, (institution, loc_str, "evoldir_place"))
    # Original fields last
    try_pairs.append((institution, location or None, "place_fields"))

    resolution: Optional[Resolution] = None
    method = "unresolved"
    for inst, loc, meth in try_pairs:
        if not (inst or "").strip() and not (loc or "").strip():
            continue
        # Skip sharing place keys for generic institutions without city
        if is_generic_institution(inst) and not (loc and parse_has_city(loc)):
            continue
        res = resolve_place(inst, loc, reference_path=ref_path)
        if res.ok():
            # Require corroboration with slug/admin evidence when present
            if evidence and evidence.admin1 and res.matched_region:
                from jobboards.geo.normalize import admin1_compatible

                if not admin1_compatible(evidence.admin1, res.matched_region, evidence.country_code):
                    if resolution is None:
                        resolution = res
                        method = meth
                    continue
            if evidence and evidence.country_code and res.matched_country:
                if evidence.country_code.lower() != str(res.matched_country).lower():
                    if resolution is None:
                        resolution = res
                        method = meth
                    continue
            # Reject org matches whose matched name shares no distinctive tokens
            # with the query (e.g. Oxford/Emory → Aletheia University).
            if res.resolution_method and res.resolution_method.startswith("ror"):
                q_toks = set(distinctive_tokens(normalize_name(inst)))
                m_toks = set(
                    distinctive_tokens(
                        normalize_name(res.matched_name or res.matched_city or "")
                    )
                )
                if q_toks and m_toks and not (q_toks & m_toks):
                    if resolution is None:
                        resolution = res
                        method = meth
                    continue
            resolution = res
            method = meth
            break
        if resolution is None:
            resolution = res
            method = meth

    if resolution is None:
        # Synthetic unresolved
        key = resolution_input_key(institution, location)
        resolution = Resolution(
            resolution_key=key,
            institution_original=institution,
            location_original=location,
            institution_normalized=normalize_name(institution),
            location_normalized=normalize_name(location) if location else None,
            resolution_status="no_match",
            diagnostic_reason="No job-aware geographic match",
            resolved_at=_now(),
        )
        method = "none"

    # Persist place resolution when non-generic shared identity
    save_resolution(resolution)
    if not is_generic_institution(resolution.institution_original):
        place_key = make_id(
            "geo",
            (resolution.institution_original or "").strip().lower(),
            (resolution.location_original or "").strip().lower(),
        )
        link_place(
            place_key,
            resolution.institution_original or "",
            resolution.location_original,
            resolution.resolution_key,
        )

    ref_ver = None
    if ref_path.is_file():
        try:
            with connect_reference(ref_path, readonly=True) as rconn:
                ref_ver = _ref_versions(rconn)
        except Exception:
            ref_ver = None

    with connect() as conn:
        init_job_geo_schema(conn)
        conn.execute(
            """
            INSERT INTO job_geo_links(
                job_id, resolution_key, evidence_fingerprint, resolver_version,
                reference_version, overrides_version, method, diagnostic_reason, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                resolution_key=excluded.resolution_key,
                evidence_fingerprint=excluded.evidence_fingerprint,
                resolver_version=excluded.resolver_version,
                reference_version=excluded.reference_version,
                overrides_version=excluded.overrides_version,
                method=excluded.method,
                diagnostic_reason=excluded.diagnostic_reason,
                updated_at=excluded.updated_at
            """,
            (
                job_id,
                resolution.resolution_key,
                fp,
                ResolverVersion,
                ref_ver,
                overrides_fingerprint(),
                method,
                resolution.diagnostic_reason,
                resolution.resolved_at or _now(),
            ),
        )

    return JobGeoResult(
        job_id=job_id,
        resolution=resolution,
        evidence=evidence,
        method=method,
        reused_place=False,
    )


def parse_has_city(location: Optional[str]) -> bool:
    from jobboards.geo.normalize import parse_location

    loc = parse_location(location)
    return bool(loc.get("city")) and not loc.get("too_coarse")


def get_job_resolution(job_id: str) -> Optional[dict[str, Any]]:
    from jobboards.db import connect

    with connect() as conn:
        init_job_geo_schema(conn)
        link = conn.execute(
            "SELECT * FROM job_geo_links WHERE job_id = ?", (job_id,)
        ).fetchone()
        if not link or not link["resolution_key"]:
            return None
        row = conn.execute(
            "SELECT * FROM geo_resolutions WHERE resolution_key = ?",
            (link["resolution_key"],),
        ).fetchone()
    if not row:
        return None
    out = dict(row)
    out["job_method"] = link["method"]
    return out


def get_job_geo_by_id(job_id: str) -> Optional[dict[str, Any]]:
    row = get_job_resolution(job_id)
    if not row or row.get("latitude") is None:
        return None
    return {
        "lat": row["latitude"],
        "lon": row["longitude"],
        "geo_precision": row.get("precision") or "city",
        "display_name": row.get("matched_name") or row.get("matched_city"),
        "organization_id": row.get("organization_id"),
        "geographic_id": row.get("geographic_id"),
        "resolution_method": row.get("resolution_method"),
        "resolution_status": row.get("resolution_status"),
        "job_method": row.get("job_method"),
    }
