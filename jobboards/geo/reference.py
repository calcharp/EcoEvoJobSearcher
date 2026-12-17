"""Offline geographic reference database (ROR + GeoNames)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional
from urllib.request import Request, urlopen

from jobboards.geo.normalize import admin1_compatible, normalize_admin1, normalize_name

import os

from jobboards.config import app_data_dir

ROOT = Path(__file__).resolve().parent.parent.parent


def default_reference_path() -> Path:
    env = os.environ.get("JOBBOARDS_GEO_REFERENCE")
    if env:
        return Path(env)
    # Prefer app data for large generated DB; repo path for fixtures/tests.
    return app_data_dir() / "geo-reference.sqlite"


REFERENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations (
    ror_id TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    organization_type TEXT,
    status TEXT
);

CREATE TABLE IF NOT EXISTS organization_names (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ror_id TEXT NOT NULL,
    original_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    name_type TEXT,
    language TEXT
);
CREATE INDEX IF NOT EXISTS idx_org_names_norm ON organization_names(normalized_name);
CREATE INDEX IF NOT EXISTS idx_org_names_ror ON organization_names(ror_id);

CREATE TABLE IF NOT EXISTS organization_locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ror_id TEXT NOT NULL,
    geonames_id INTEGER,
    city TEXT,
    admin1 TEXT,
    country_code TEXT,
    latitude REAL,
    longitude REAL
);
CREATE INDEX IF NOT EXISTS idx_org_loc_ror ON organization_locations(ror_id);
CREATE INDEX IF NOT EXISTS idx_org_loc_cc ON organization_locations(country_code);

CREATE TABLE IF NOT EXISTS cities (
    geonames_id INTEGER PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    admin1 TEXT,
    country_code TEXT,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    population INTEGER
);
CREATE INDEX IF NOT EXISTS idx_cities_norm ON cities(normalized_name);
CREATE INDEX IF NOT EXISTS idx_cities_cc_norm ON cities(country_code, normalized_name);

CREATE TABLE IF NOT EXISTS city_names (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    geonames_id INTEGER NOT NULL,
    original_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_city_names_norm ON city_names(normalized_name);

CREATE TABLE IF NOT EXISTS reference_metadata (
    dataset_name TEXT PRIMARY KEY,
    dataset_version TEXT,
    source_url TEXT,
    downloaded_at TEXT,
    built_at TEXT,
    checksum TEXT,
    schema_version TEXT,
    row_counts_json TEXT
);
"""

ROR_ZENODO_CONCEPT = "https://zenodo.org/api/records/6347574"
GEONAMES_CITIES5000 = "https://download.geonames.org/export/dump/cities5000.zip"
GEONAMES_ADMIN1 = "https://download.geonames.org/export/dump/admin1CodesASCII.txt"
DOWNLOAD_UA = "EcoEvoJobSearcher/1.0 (github.com/calcharp/EcoEvoJobSearcher; geo-reference builder)"


@contextmanager
def connect_reference(path: Path | None = None, readonly: bool = False):
    path = path or default_reference_path()
    if readonly:
        if not path.is_file():
            raise FileNotFoundError(f"Geographic reference database not found: {path}")
        uri = f"file:{path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    try:
        yield conn
        if not readonly:
            conn.commit()
    finally:
        conn.close()


def init_reference_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(REFERENCE_SCHEMA)


REQUIRED_REFERENCE_TABLES = (
    "organizations",
    "organization_names",
    "organization_locations",
    "cities",
    "city_names",
    "reference_metadata",
)


class ReferenceValidationError(RuntimeError):
    """Geographic reference database is missing or unusable."""


def validate_reference_database(
    path: Path | None = None,
    *,
    min_organizations: int = 1,
    min_cities: int = 1,
) -> dict[str, Any]:
    """
    Confirm the offline reference DB exists, opens, and has expected content.

    Raises ReferenceValidationError on any hard failure.
    """
    path = path or default_reference_path()
    if not path.is_file():
        raise ReferenceValidationError(f"Geographic reference database not found: {path}")
    try:
        with connect_reference(path, readonly=True) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = [t for t in REQUIRED_REFERENCE_TABLES if t not in tables]
            if missing:
                raise ReferenceValidationError(
                    f"Reference DB missing tables {missing}: {path}"
                )
            org_n = conn.execute("SELECT COUNT(*) AS c FROM organizations").fetchone()["c"]
            city_n = conn.execute("SELECT COUNT(*) AS c FROM cities").fetchone()["c"]
            meta = [
                dict(r)
                for r in conn.execute(
                    "SELECT dataset_name, dataset_version, checksum FROM reference_metadata"
                )
            ]
            if org_n < min_organizations:
                raise ReferenceValidationError(
                    f"Reference DB has only {org_n} organizations (need >= {min_organizations})"
                )
            if city_n < min_cities:
                raise ReferenceValidationError(
                    f"Reference DB has only {city_n} cities (need >= {min_cities})"
                )
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise ReferenceValidationError(f"Reference DB integrity_check failed: {integrity}")
    except ReferenceValidationError:
        raise
    except Exception as exc:  # noqa: BLE001 — surface as validation failure
        raise ReferenceValidationError(f"Cannot open geographic reference DB {path}: {exc}") from exc
    return {
        "path": str(path),
        "organizations": org_n,
        "cities": city_n,
        "metadata": meta,
        "sha256": _sha256_file(path),
    }


def _http_get(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, headers={"User-Agent": DOWNLOAD_UA})
    with urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_ror_dump(cache_dir: Path) -> tuple[Path, str, str]:
    """Download latest ROR zip from Zenodo. Returns (zip_path, version, source_url)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    req = Request(ROR_ZENODO_CONCEPT, headers={"User-Agent": DOWNLOAD_UA})
    with urlopen(req, timeout=60) as resp:
        meta = json.loads(resp.read().decode("utf-8"))
    version = meta.get("metadata", {}).get("version") or meta.get("id")
    files = meta.get("files") or []
    zip_file = None
    for f in files:
        key = f.get("key") or ""
        if key.endswith(".zip") and "ror-data" in key:
            zip_file = f
            break
    if not zip_file:
        raise RuntimeError("No ROR data zip found on Zenodo concept record")
    links = zip_file.get("links") or {}
    url = links.get("download") or links.get("self")
    if not url:
        raise RuntimeError("ROR zip missing download URL")
    dest = cache_dir / (zip_file.get("key") or "ror-data.zip")
    if not dest.is_file():
        _http_get(url, dest)
    return dest, str(version), url


def _iter_ror_records(zip_path: Path) -> Iterator[dict[str, Any]]:
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if n.endswith(".json") and "ror-data" in n]
        if not names:
            raise RuntimeError(f"No ror-data JSON inside {zip_path}")
        # Prefer schema v2 filename patterns / newest
        names.sort()
        name = names[-1]
        with zf.open(name) as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise RuntimeError("Unexpected ROR JSON root (expected list)")
        for rec in data:
            yield rec


def _ror_names(rec: dict[str, Any]) -> list[tuple[str, str, Optional[str]]]:
    """Return list of (original, name_type, lang)."""
    out: list[tuple[str, str, Optional[str]]] = []
    names = rec.get("names") or []
    if names:
        for n in names:
            value = (n.get("value") or "").strip()
            if not value:
                continue
            types = n.get("types") or []
            typ = ",".join(types) if types else "label"
            out.append((value, typ, n.get("lang")))
        return out
    # Legacy / flattened fallbacks
    for key in ("name", "ror_display"):
        if rec.get(key):
            out.append((str(rec[key]), key, None))
    for alias in rec.get("aliases") or []:
        out.append((str(alias), "alias", None))
    for ac in rec.get("acronyms") or []:
        out.append((str(ac), "acronym", None))
    return out


def _ror_locations(rec: dict[str, Any]) -> list[dict[str, Any]]:
    locs = []
    for loc in rec.get("locations") or []:
        details = loc.get("geonames_details") or {}
        lat = details.get("lat")
        lng = details.get("lng")
        if lat is None or lng is None:
            continue
        try:
            lat_f, lon_f = float(lat), float(lng)
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat_f <= 90 and -180 <= lon_f <= 180):
            continue
        locs.append(
            {
                "geonames_id": loc.get("geonames_id") or details.get("geonames_id"),
                "city": details.get("name") or details.get("city"),
                "admin1": details.get("country_subdivision_name")
                or details.get("admin1_name"),
                "country_code": (details.get("country_code") or "").lower() or None,
                "latitude": lat_f,
                "longitude": lon_f,
            }
        )
    # Schema 1 addresses fallback
    for addr in rec.get("addresses") or []:
        lat, lng = addr.get("lat"), addr.get("lng")
        if lat is None or lng is None:
            continue
        try:
            lat_f, lon_f = float(lat), float(lng)
        except (TypeError, ValueError):
            continue
        locs.append(
            {
                "geonames_id": addr.get("geonames_city", {}).get("id")
                if isinstance(addr.get("geonames_city"), dict)
                else None,
                "city": addr.get("city"),
                "admin1": addr.get("state") or addr.get("region"),
                "country_code": (addr.get("country") or "").lower() or None,
                "latitude": lat_f,
                "longitude": lon_f,
            }
        )
    return locs


def import_ror_into_reference(conn: sqlite3.Connection, zip_path: Path, version: str, source_url: str) -> int:
    init_reference_schema(conn)
    conn.execute("DELETE FROM organization_names")
    conn.execute("DELETE FROM organization_locations")
    conn.execute("DELETE FROM organizations")
    count = 0
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    for rec in _iter_ror_records(zip_path):
        rid = (rec.get("id") or "").rstrip("/").split("/")[-1]
        if not rid:
            continue
        ror_id = rid if rid.startswith("0") or len(rid) >= 9 else rid
        # Prefer full ror.org id path tail
        if "ror.org" in str(rec.get("id") or ""):
            ror_id = str(rec["id"]).rstrip("/").split("/")[-1]
        names = _ror_names(rec)
        if not names:
            continue
        canonical = names[0][0]
        for original, typ, _lang in names:
            types = typ.split(",") if typ else []
            if "ror_display" in types or "label" in types:
                canonical = original
                break
        status = rec.get("status") or "active"
        types = rec.get("types") or []
        org_type = types[0] if types else None
        conn.execute(
            """
            INSERT OR REPLACE INTO organizations(ror_id, canonical_name, organization_type, status)
            VALUES (?, ?, ?, ?)
            """,
            (ror_id, canonical, org_type, status),
        )
        for original, typ, lang in names:
            conn.execute(
                """
                INSERT INTO organization_names(ror_id, original_name, normalized_name, name_type, language)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ror_id, original, normalize_name(original), typ, lang),
            )
        for loc in _ror_locations(rec):
            conn.execute(
                """
                INSERT INTO organization_locations(
                    ror_id, geonames_id, city, admin1, country_code, latitude, longitude
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ror_id,
                    loc.get("geonames_id"),
                    loc.get("city"),
                    loc.get("admin1"),
                    loc.get("country_code"),
                    loc["latitude"],
                    loc["longitude"],
                ),
            )
        count += 1
        if count % 5000 == 0:
            conn.commit()
    conn.execute(
        """
        INSERT OR REPLACE INTO reference_metadata(
            dataset_name, dataset_version, source_url, downloaded_at, built_at,
            checksum, schema_version, row_counts_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "ror",
            version,
            source_url,
            now,
            now,
            _sha256_file(zip_path),
            "ror-v2",
            json.dumps({"organizations": count}),
        ),
    )
    return count


def download_geonames_cities(cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / "cities5000.zip"
    if not dest.is_file():
        _http_get(GEONAMES_CITIES5000, dest)
    return dest


def import_geonames_cities(conn: sqlite3.Connection, zip_path: Path) -> int:
    init_reference_schema(conn)
    conn.execute("DELETE FROM city_names")
    conn.execute("DELETE FROM cities")
    count = 0
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with zipfile.ZipFile(zip_path) as zf:
        member = [n for n in zf.namelist() if n.endswith(".txt")][0]
        with zf.open(member) as fh:
            for raw in fh:
                line = raw.decode("utf-8", errors="replace").rstrip("\n")
                if not line:
                    continue
                parts = line.split("\t")
                if len(parts) < 15:
                    continue
                try:
                    gid = int(parts[0])
                    lat = float(parts[4])
                    lon = float(parts[5])
                    pop = int(parts[14] or 0)
                except ValueError:
                    continue
                name = parts[1]
                asciiname = parts[2] or name
                country = (parts[8] or "").lower()
                admin1 = parts[10] or None
                conn.execute(
                    """
                    INSERT OR REPLACE INTO cities(
                        geonames_id, canonical_name, normalized_name, admin1,
                        country_code, latitude, longitude, population
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gid,
                        name,
                        normalize_name(name),
                        admin1,
                        country,
                        lat,
                        lon,
                        pop,
                    ),
                )
                for alt in {name, asciiname}:
                    if not alt:
                        continue
                    conn.execute(
                        """
                        INSERT INTO city_names(geonames_id, original_name, normalized_name)
                        VALUES (?, ?, ?)
                        """,
                        (gid, alt, normalize_name(alt)),
                    )
                # Limited alternate names from field 3
                for alt in (parts[3] or "").split(",")[:8]:
                    alt = alt.strip()
                    if not alt:
                        continue
                    conn.execute(
                        """
                        INSERT INTO city_names(geonames_id, original_name, normalized_name)
                        VALUES (?, ?, ?)
                        """,
                        (gid, alt, normalize_name(alt)),
                    )
                count += 1
                if count % 5000 == 0:
                    conn.commit()
    conn.execute(
        """
        INSERT OR REPLACE INTO reference_metadata(
            dataset_name, dataset_version, source_url, downloaded_at, built_at,
            checksum, schema_version, row_counts_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "geonames_cities5000",
            "cities5000",
            GEONAMES_CITIES5000,
            now,
            now,
            _sha256_file(zip_path),
            "geonames-dump",
            json.dumps({"cities": count}),
        ),
    )
    return count


def build_reference_from_fixtures(fixture_dir: Path, dest: Path) -> dict[str, Any]:
    """Build a tiny reference DB from test fixtures (no network)."""
    if dest.exists():
        dest.unlink()
    with connect_reference(dest, readonly=False) as conn:
        init_reference_schema(conn)
        orgs = json.loads((fixture_dir / "ror_sample.json").read_text(encoding="utf-8"))
        for rec in orgs:
            rid = rec["ror_id"]
            conn.execute(
                "INSERT INTO organizations(ror_id, canonical_name, organization_type, status) VALUES (?,?,?,?)",
                (rid, rec["canonical_name"], rec.get("organization_type"), rec.get("status", "active")),
            )
            for n in rec.get("names") or []:
                conn.execute(
                    """
                    INSERT INTO organization_names(ror_id, original_name, normalized_name, name_type, language)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (rid, n["value"], normalize_name(n["value"]), n.get("type", "label"), n.get("lang")),
                )
            for loc in rec.get("locations") or []:
                conn.execute(
                    """
                    INSERT INTO organization_locations(
                        ror_id, geonames_id, city, admin1, country_code, latitude, longitude
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        loc.get("geonames_id"),
                        loc.get("city"),
                        loc.get("admin1"),
                        loc.get("country_code"),
                        loc["latitude"],
                        loc["longitude"],
                    ),
                )
        cities = json.loads((fixture_dir / "cities_sample.json").read_text(encoding="utf-8"))
        for c in cities:
            conn.execute(
                """
                INSERT INTO cities(
                    geonames_id, canonical_name, normalized_name, admin1,
                    country_code, latitude, longitude, population
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    c["geonames_id"],
                    c["name"],
                    normalize_name(c["name"]),
                    c.get("admin1"),
                    c.get("country_code"),
                    c["latitude"],
                    c["longitude"],
                    c.get("population", 0),
                ),
            )
            conn.execute(
                "INSERT INTO city_names(geonames_id, original_name, normalized_name) VALUES (?, ?, ?)",
                (c["geonames_id"], c["name"], normalize_name(c["name"])),
            )
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        for name, version in (("ror", "fixture"), ("geonames_cities5000", "fixture")):
            conn.execute(
                """
                INSERT OR REPLACE INTO reference_metadata(
                    dataset_name, dataset_version, source_url, downloaded_at, built_at,
                    checksum, schema_version, row_counts_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, version, "fixture", now, now, "fixture", "fixture", "{}"),
            )
    return {"path": str(dest), "organizations": len(orgs), "cities": len(cities)}


def lookup_org_by_normalized_name(
    conn: sqlite3.Connection,
    normalized: str,
    country_code: Optional[str] = None,
) -> list[sqlite3.Row]:
    if country_code:
        rows = conn.execute(
            """
            SELECT DISTINCT o.ror_id, o.canonical_name, o.status, n.name_type,
                   n.normalized_name, l.city, l.admin1, l.country_code, l.latitude,
                   l.longitude, l.geonames_id
            FROM organization_names n
            JOIN organizations o ON o.ror_id = n.ror_id
            LEFT JOIN organization_locations l ON l.ror_id = o.ror_id
            WHERE n.normalized_name = ?
              AND (l.country_code IS NULL OR l.country_code = ?)
              AND COALESCE(o.status, 'active') NOT IN ('withdrawn')
            """,
            (normalized, country_code.lower()),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT DISTINCT o.ror_id, o.canonical_name, o.status, n.name_type,
                   n.normalized_name, l.city, l.admin1, l.country_code, l.latitude,
                   l.longitude, l.geonames_id
            FROM organization_names n
            JOIN organizations o ON o.ror_id = n.ror_id
            LEFT JOIN organization_locations l ON l.ror_id = o.ror_id
            WHERE n.normalized_name = ?
              AND COALESCE(o.status, 'active') NOT IN ('withdrawn')
            """,
            (normalized,),
        ).fetchall()
    return list(rows)


def lookup_org_by_name_prefix(
    conn: sqlite3.Connection,
    normalized: str,
    country_code: Optional[str] = None,
    *,
    limit: int = 40,
) -> list[sqlite3.Row]:
    """
    Find organizations whose normalized name equals or extends ``normalized``.

    Uses GLOB ``normalized *`` so SQLite can leverage the name index. Intended for
    flagship→campus cases (e.g. ``purdue university`` → ``… west lafayette``).
    """
    if not normalized or len(normalized) < 10:
        return []
    glob = f"{normalized} *"
    if country_code:
        rows = conn.execute(
            """
            SELECT DISTINCT o.ror_id, o.canonical_name, o.status, n.name_type,
                   n.normalized_name, l.city, l.admin1, l.country_code, l.latitude,
                   l.longitude, l.geonames_id
            FROM organization_names n
            JOIN organizations o ON o.ror_id = n.ror_id
            LEFT JOIN organization_locations l ON l.ror_id = o.ror_id
            WHERE (n.normalized_name = ? OR n.normalized_name GLOB ?)
              AND (l.country_code IS NULL OR l.country_code = ?)
              AND COALESCE(o.status, 'active') NOT IN ('withdrawn')
              AND (n.name_type IS NULL OR n.name_type NOT LIKE '%acronym%')
            LIMIT ?
            """,
            (normalized, glob, country_code.lower(), limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT DISTINCT o.ror_id, o.canonical_name, o.status, n.name_type,
                   n.normalized_name, l.city, l.admin1, l.country_code, l.latitude,
                   l.longitude, l.geonames_id
            FROM organization_names n
            JOIN organizations o ON o.ror_id = n.ror_id
            LEFT JOIN organization_locations l ON l.ror_id = o.ror_id
            WHERE (n.normalized_name = ? OR n.normalized_name GLOB ?)
              AND COALESCE(o.status, 'active') NOT IN ('withdrawn')
              AND (n.name_type IS NULL OR n.name_type NOT LIKE '%acronym%')
            LIMIT ?
            """,
            (normalized, glob, limit),
        ).fetchall()
    return list(rows)


def lookup_city(
    conn: sqlite3.Connection,
    normalized_city: str,
    country_code: Optional[str] = None,
    admin1: Optional[str] = None,
) -> list[sqlite3.Row]:
    """
    Look up cities by normalized name, including alternate names.

    When an explicit admin1 constraint is supplied, never silently fall back to
    a different state/province (e.g. Wilmington, Delaware must not become NC).
    """
    cc = country_code.lower() if country_code else None
    # Prefer indexed canonical lookup first; only consult city_names if needed.
    if cc:
        rows = list(
            conn.execute(
                """
                SELECT c.* FROM cities c
                WHERE c.normalized_name = ? AND c.country_code = ?
                ORDER BY c.population DESC
                """,
                (normalized_city, cc),
            )
        )
    else:
        rows = list(
            conn.execute(
                """
                SELECT c.* FROM cities c
                WHERE c.normalized_name = ?
                ORDER BY c.population DESC
                """,
                (normalized_city,),
            )
        )

    if not rows:
        if cc:
            alt_ids = [
                r[0]
                for r in conn.execute(
                    """
                    SELECT DISTINCT cn.geonames_id
                    FROM city_names cn
                    JOIN cities c ON c.geonames_id = cn.geonames_id
                    WHERE cn.normalized_name = ? AND c.country_code = ?
                    """,
                    (normalized_city, cc),
                )
            ]
        else:
            alt_ids = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT geonames_id FROM city_names WHERE normalized_name = ?",
                    (normalized_city,),
                )
            ]
        if alt_ids:
            placeholders = ",".join("?" for _ in alt_ids)
            rows = list(
                conn.execute(
                    f"""
                    SELECT c.* FROM cities c
                    WHERE c.geonames_id IN ({placeholders})
                    ORDER BY c.population DESC
                    """,
                    alt_ids,
                )
            )

    if not admin1:
        return rows

    filtered = [r for r in rows if admin1_compatible(admin1, r["admin1"], cc)]
    # Explicit admin constraint: return only matches (possibly empty).
    # Do not discard the constraint when filtering yields zero.
    return filtered
