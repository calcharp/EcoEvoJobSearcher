"""Persistent geographic resolution cache (jobs.db)."""

from __future__ import annotations

from typing import Any, Optional

from jobboards.db import connect
from jobboards.geo.normalize import resolution_input_key
from jobboards.geo.resolve import Resolution, resolve_place, resolution_to_row

RESOLUTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS geo_resolutions (
    resolution_key TEXT PRIMARY KEY,
    organization_id TEXT,
    geographic_id TEXT,
    institution_original TEXT,
    location_original TEXT,
    institution_normalized TEXT,
    location_normalized TEXT,
    matched_name TEXT,
    matched_city TEXT,
    matched_region TEXT,
    matched_country TEXT,
    latitude REAL,
    longitude REAL,
    precision TEXT,
    resolution_method TEXT,
    resolution_status TEXT,
    match_score REAL,
    candidate_margin REAL,
    reference_version TEXT,
    resolver_version TEXT,
    overrides_version TEXT,
    resolved_at TEXT,
    diagnostic_reason TEXT,
    manually_verified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_geo_res_coords ON geo_resolutions(latitude, longitude);
CREATE INDEX IF NOT EXISTS idx_geo_res_status ON geo_resolutions(resolution_status);
CREATE INDEX IF NOT EXISTS idx_geo_res_inst ON geo_resolutions(institution_normalized);

-- Map raw job institution+location pairs onto resolution keys
CREATE TABLE IF NOT EXISTS geo_place_links (
    place_key TEXT PRIMARY KEY,
    institution TEXT NOT NULL,
    location TEXT,
    resolution_key TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_geo_place_res ON geo_place_links(resolution_key);
"""


def init_resolution_schema(conn) -> None:
    conn.executescript(RESOLUTION_SCHEMA)


def save_resolution(res: Resolution) -> None:
    row = resolution_to_row(res)
    cols = list(row.keys())
    placeholders = ", ".join("?" for _ in cols)
    assignments = ", ".join(f"{c}=excluded.{c}" for c in cols if c != "resolution_key")
    with connect() as conn:
        init_resolution_schema(conn)
        # Never overwrite manually verified rows with automated results
        existing = conn.execute(
            "SELECT manually_verified FROM geo_resolutions WHERE resolution_key = ?",
            (res.resolution_key,),
        ).fetchone()
        if existing and existing["manually_verified"] and not res.manually_verified:
            return
        conn.execute(
            f"""
            INSERT INTO geo_resolutions ({", ".join(cols)})
            VALUES ({placeholders})
            ON CONFLICT(resolution_key) DO UPDATE SET {assignments}
            """,
            [row[c] for c in cols],
        )


def link_place(place_key: str, institution: str, location: Optional[str], resolution_key: str) -> None:
    with connect() as conn:
        init_resolution_schema(conn)
        conn.execute(
            """
            INSERT INTO geo_place_links(place_key, institution, location, resolution_key)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(place_key) DO UPDATE SET
                institution=excluded.institution,
                location=excluded.location,
                resolution_key=excluded.resolution_key
            """,
            (place_key, institution or "", location or "", resolution_key),
        )


def get_resolution(resolution_key: str) -> Optional[dict[str, Any]]:
    with connect() as conn:
        init_resolution_schema(conn)
        row = conn.execute(
            "SELECT * FROM geo_resolutions WHERE resolution_key = ?",
            (resolution_key,),
        ).fetchone()
    return dict(row) if row else None


def get_job_geo(institution: str, location: Optional[str] = None) -> Optional[dict[str, Any]]:
    key = resolution_input_key(institution or "", location)
    row = get_resolution(key)
    if not row or row.get("latitude") is None or row.get("longitude") is None:
        # Fallback: try legacy v1 keys during migration
        if not key.startswith("v1:"):
            from jobboards.geo.normalize import normalize_name, parse_location, strip_department_prefix

            inst = normalize_name(strip_department_prefix(institution or ""))
            loc = parse_location(location)
            loc_bits = [
                normalize_name(loc["city"] or ""),
                normalize_name(loc["admin1"] or ""),
                (loc["country_code"] or ""),
                "remote" if loc["is_remote"] else "",
            ]
            legacy = f"v1:{'|'.join([inst, *[b for b in loc_bits if b]])}"
            row = get_resolution(legacy)
    if not row or row.get("latitude") is None or row.get("longitude") is None:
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
    }


class GeoPublishSnapshot:
    """Read-only in-memory geographic snapshot for one static publish pass."""

    def __init__(self) -> None:
        self.by_resolution_key: dict[str, dict[str, Any]] = {}
        self.job_links: dict[str, str] = {}  # job_id -> resolution_key
        self.place_links: dict[tuple[str, str], str] = {}  # (inst, loc) -> resolution_key
        self._status_cache: dict[str, str] = {}
        self._geo_cache: dict[str, Optional[dict[str, Any]]] = {}

    @classmethod
    def load(cls) -> "GeoPublishSnapshot":
        snap = cls()
        with connect() as conn:
            init_resolution_schema(conn)
            # job links optional during migration
            try:
                for row in conn.execute(
                    "SELECT job_id, resolution_key FROM job_geo_links WHERE resolution_key IS NOT NULL"
                ):
                    snap.job_links[row["job_id"]] = row["resolution_key"]
            except Exception:
                pass
            for row in conn.execute("SELECT place_key, institution, location, resolution_key FROM geo_place_links"):
                snap.place_links[(row["institution"] or "", row["location"] or "")] = row[
                    "resolution_key"
                ]
            for row in conn.execute("SELECT * FROM geo_resolutions"):
                snap.by_resolution_key[row["resolution_key"]] = dict(row)
        return snap

    def _geo_from_row(self, row: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if not row or row.get("latitude") is None or row.get("longitude") is None:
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
        }

    def geo_for_job(self, job: dict[str, Any]) -> Optional[dict[str, Any]]:
        jid = job.get("id") or ""
        if jid in self._geo_cache:
            return self._geo_cache[jid]
        row = None
        rk = self.job_links.get(jid)
        if rk:
            row = self.by_resolution_key.get(rk)
        if not row:
            inst = job.get("institution") or ""
            loc = job.get("location") or ""
            rk = self.place_links.get((inst, loc))
            if rk:
                row = self.by_resolution_key.get(rk)
            if not row:
                key = resolution_input_key(inst, loc or None)
                row = self.by_resolution_key.get(key)
        geo = self._geo_from_row(row)
        self._geo_cache[jid] = geo
        return geo

    def map_status_for_job(self, job: dict[str, Any]) -> str:
        jid = job.get("id") or ""
        if jid in self._status_cache:
            return self._status_cache[jid]
        inst = (job.get("institution") or "").strip()
        if not inst:
            status = "no_institution"
        elif self.geo_for_job(job):
            status = "mapped"
        else:
            rk = self.job_links.get(jid) or self.place_links.get(
                (job.get("institution") or "", job.get("location") or "")
            )
            row = self.by_resolution_key.get(rk) if rk else None
            if not row:
                key = resolution_input_key(job.get("institution") or "", job.get("location"))
                row = self.by_resolution_key.get(key)
            status = "unresolved" if row else "pending"
        self._status_cache[jid] = status
        return status

    def coverage_summary(self, jobs: list[dict[str, Any]]) -> dict[str, int]:
        total = 0
        on_map = 0
        unresolved = 0
        pending = 0
        campus = 0
        city = 0
        for job in jobs:
            if not (job.get("institution") or "").strip():
                continue
            total += 1
            geo = self.geo_for_job(job)
            status = self.map_status_for_job(job)
            if geo:
                on_map += 1
                if (geo.get("geo_precision") or "").lower() == "campus":
                    campus += 1
                else:
                    city += 1
            elif status == "pending":
                pending += 1
            else:
                unresolved += 1
        return {
            "jobs_total": total,
            "jobs_on_map": on_map,
            "jobs_unmapped": total - on_map,
            "jobs_unresolved": unresolved,
            "jobs_pending": pending,
            "jobs_campus_precision": campus,
            "jobs_city_precision": city,
            "places_total": 0,
            "places_mapped": 0,
            "places_failed": 0,
            "places_pending": 0,
        }


def get_geo_for_keys(keys: list[str]) -> dict[str, dict[str, Any]]:
    """Legacy helper: keys are old place_keys; resolve via geo_place_links when present."""
    if not keys:
        return {}
    with connect() as conn:
        init_resolution_schema(conn)
        placeholders = ",".join("?" for _ in keys)
        links = conn.execute(
            f"SELECT place_key, resolution_key FROM geo_place_links WHERE place_key IN ({placeholders})",
            keys,
        ).fetchall()
        link_map = {r["place_key"]: r["resolution_key"] for r in links}
        res_keys = list(set(link_map.values()))
        geo_by_res: dict[str, dict[str, Any]] = {}
        if res_keys:
            ph2 = ",".join("?" for _ in res_keys)
            for row in conn.execute(
                f"""
                SELECT * FROM geo_resolutions
                WHERE resolution_key IN ({ph2}) AND latitude IS NOT NULL
                """,
                res_keys,
            ):
                geo_by_res[row["resolution_key"]] = {
                    "lat": row["latitude"],
                    "lon": row["longitude"],
                    "geo_precision": row["precision"] or "city",
                    "display_name": row["matched_name"] or row["matched_city"],
                }
    out = {}
    for pk, rk in link_map.items():
        if rk in geo_by_res:
            out[pk] = geo_by_res[rk]
    return out


def list_map_jobs(
    sort: str = "posted_at",
    order: str = "desc",
) -> tuple[list[dict[str, Any]], int]:
    from jobboards.db import list_jobs
    from jobboards.db import make_id

    jobs = list_jobs(sort=sort, order=order)
    mapped = []
    missing = 0
    for job in jobs:
        inst = job.get("institution") or ""
        loc = job.get("location")
        if not inst.strip():
            missing += 1
            continue
        geo = get_job_geo(inst, loc)
        if not geo:
            missing += 1
            continue
        mapped.append(
            {
                "id": job["id"],
                "institution": inst,
                "location": loc,
                "subject_area": job.get("subject_area"),
                "title": job.get("title"),
                "lat": geo["lat"],
                "lon": geo["lon"],
                "geo_precision": geo["geo_precision"],
                "posted_at": job.get("posted_at"),
                "apply_by": job.get("apply_by"),
                "source": job.get("source"),
            }
        )
    return mapped, missing


def map_coverage_summary() -> dict[str, int]:
    from jobboards.db import connect as db_connect

    with db_connect() as conn:
        init_resolution_schema(conn)
        total_jobs = conn.execute(
            "SELECT COUNT(*) AS c FROM jobs WHERE COALESCE(institution, '') != ''"
        ).fetchone()["c"]
        jobs = conn.execute(
            "SELECT institution, location FROM jobs WHERE COALESCE(institution, '') != ''"
        ).fetchall()
    on_map = 0
    unresolved = 0
    pending = 0
    campus = 0
    city = 0
    for j in jobs:
        geo = get_job_geo(j["institution"], j["location"])
        key = resolution_input_key(j["institution"] or "", j["location"])
        row = get_resolution(key)
        if geo:
            on_map += 1
            prec = (geo.get("geo_precision") or "city").lower()
            if prec == "campus":
                campus += 1
            else:
                city += 1
        elif row:
            unresolved += 1
        else:
            pending += 1
    return {
        "jobs_total": total_jobs,
        "jobs_on_map": on_map,
        "jobs_unmapped": total_jobs - on_map,
        "jobs_unresolved": unresolved,
        "jobs_pending": pending,
        "jobs_campus_precision": campus,
        "jobs_city_precision": city,
        "places_total": 0,
        "places_mapped": 0,
        "places_failed": 0,
        "places_pending": 0,
    }


def _row_to_resolution(row: dict[str, Any]) -> Resolution:
    fields = Resolution.__dataclass_fields__
    payload = {k: row.get(k) for k in fields}
    return Resolution(**payload)  # type: ignore[arg-type]


def resolve_and_store(
    institution: str,
    location: Optional[str] = None,
    *,
    reference_path=None,
    force: bool = False,
) -> Resolution:
    from jobboards.db import make_id

    key = resolution_input_key(institution or "", location)
    if not force:
        existing = get_resolution(key)
        if existing and existing.get("manually_verified"):
            return _row_to_resolution(existing)
        if (
            existing
            and existing.get("resolution_status") == "resolved"
            and existing.get("latitude") is not None
        ):
            return _row_to_resolution(existing)
        # Unresolved rows become eligible again when the reference DB version changes
        if existing and existing.get("latitude") is None and reference_path is not None:
            from jobboards.geo.resolve import _ref_versions
            from jobboards.geo.reference import connect_reference

            try:
                with connect_reference(reference_path, readonly=True) as rconn:
                    current_ver = _ref_versions(rconn)
                if existing.get("reference_version") == current_ver:
                    return _row_to_resolution(existing)
            except FileNotFoundError:
                pass

    res = resolve_place(institution, location, reference_path=reference_path)
    save_resolution(res)
    place_key = make_id(
        "geo",
        (institution or "").strip().lower(),
        (location or "").strip().lower(),
    )
    link_place(place_key, institution or "", location, res.resolution_key)
    return res
