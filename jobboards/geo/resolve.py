"""Deterministic offline geographic resolution."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from jobboards.geo.normalize import (
    admin1_compatible,
    distinctive_tokens,
    institution_candidates,
    is_generic_institution,
    normalize_admin1,
    normalize_name,
    parse_location,
    resolution_input_key,
    strip_department_prefix,
)
from jobboards.geo.overrides import (
    apply_alias,
    find_exclusion,
    find_override,
    load_overrides,
    overrides_fingerprint,
)
from jobboards.geo.reference import (
    connect_reference,
    default_reference_path,
    lookup_city,
    lookup_org_by_normalized_name,
)

ResolverVersion = "geo-resolver-v2"


@dataclass
class Resolution:
    resolution_key: str
    institution_original: str
    location_original: Optional[str]
    institution_normalized: str
    location_normalized: Optional[str]
    organization_id: Optional[str] = None
    geographic_id: Optional[str] = None
    matched_name: Optional[str] = None
    matched_city: Optional[str] = None
    matched_region: Optional[str] = None
    matched_country: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    precision: str = "unknown"
    resolution_method: str = "unresolved"
    resolution_status: str = "no_match"
    match_score: Optional[float] = None
    candidate_margin: Optional[float] = None
    reference_version: Optional[str] = None
    resolver_version: str = ResolverVersion
    overrides_version: Optional[str] = None
    resolved_at: Optional[str] = None
    diagnostic_reason: Optional[str] = None
    manually_verified: int = 0

    def ok(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    def as_legacy_geo(self) -> Optional[dict[str, Any]]:
        if not self.ok():
            return None
        return {
            "lat": self.latitude,
            "lon": self.longitude,
            "geo_precision": self.precision if self.precision in {"campus", "city", "region", "country"} else "city",
            "display_name": self.matched_name or self.matched_city,
        }


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ref_versions(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT dataset_name, dataset_version FROM reference_metadata ORDER BY dataset_name"
    ).fetchall()
    if not rows:
        return "unknown"
    return ";".join(f"{r['dataset_name']}={r['dataset_version']}" for r in rows)


def _pick_org_location(rows: list[sqlite3.Row], loc: dict[str, Any]) -> Optional[sqlite3.Row]:
    """
    Choose the best geographically compatible organization location.

    Filters incompatible country/admin1 first, then scores city/admin matches.
    Returns None when multiple cities remain equally plausible.
    """
    if not rows:
        return None
    with_coords = [r for r in rows if r["latitude"] is not None and r["longitude"] is not None]
    if not with_coords:
        return rows[0]

    city_n = normalize_name(loc.get("city") or "")
    admin_hint = loc.get("admin1")
    cc = (loc.get("country_code") or "").lower()

    candidates = list(with_coords)
    if cc:
        matching_cc = [r for r in candidates if (r["country_code"] or "").lower() == cc]
        if not matching_cc:
            return None
        candidates = matching_cc

    if admin_hint:
        matching_admin = [
            r for r in candidates if admin1_compatible(admin_hint, r["admin1"], cc or None)
        ]
        if matching_admin:
            candidates = matching_admin
        elif any(r["admin1"] for r in candidates):
            # Explicit admin conflict with reference metadata → no pick
            return None

    if city_n:
        matching_city = [
            r
            for r in candidates
            if normalize_name(r["city"] or "") == city_n
            or city_n in normalize_name(r["city"] or "")
        ]
        if matching_city:
            candidates = matching_city

    scored: list[tuple[tuple[int, float, str], sqlite3.Row]] = []
    for r in candidates:
        score = 0
        if cc and (r["country_code"] or "").lower() == cc:
            score += 5
        if city_n and normalize_name(r["city"] or "") == city_n:
            score += 4
        elif city_n and city_n in normalize_name(r["city"] or ""):
            score += 2
        if admin_hint and admin1_compatible(admin_hint, r["admin1"], cc or None):
            score += 3
        # Stable tie-break: prefer higher score, then lexicographic city (never row order)
        tie = (score, 0.0, normalize_name(r["city"] or ""), normalize_name(r["admin1"] or ""))
        scored.append((tie, r))

    if not scored:
        return None

    scored.sort(key=lambda t: t[0], reverse=True)
    best_tie, best = scored[0]
    best_score = best_tie[0]

    # Ambiguous multi-campus with no geographic hint
    distinct_coords = {(float(r["latitude"]), float(r["longitude"])) for r in candidates}
    if best_score == 0 and len(distinct_coords) > 1 and not city_n and not admin_hint:
        return None

    # Multiple equally scored cities → ambiguous
    top = [r for tie, r in scored if tie[0] == best_score]
    top_cities = {normalize_name(r["city"] or "") for r in top if r["city"]}
    top_coords = {(float(r["latitude"]), float(r["longitude"])) for r in top}
    if len(top_coords) > 1 and (city_n or admin_hint) and len(top_cities) > 1:
        return None
    if len(top_coords) > 1 and not city_n and not admin_hint:
        return None
    return best


def _geo_consistent(row: sqlite3.Row, loc: dict[str, Any]) -> bool:
    cc = (loc.get("country_code") or "").lower()
    if cc and row["country_code"] and row["country_code"].lower() != cc:
        return False

    admin_hint = loc.get("admin1")
    if admin_hint and row["admin1"]:
        if not admin1_compatible(admin_hint, row["admin1"], cc or None):
            return False

    city_n = normalize_name(loc.get("city") or "")
    if city_n and row["city"]:
        row_city = normalize_name(row["city"])
        if row_city != city_n and city_n not in row_city and row_city not in city_n:
            # Explicit city conflict — reject (prefer worksite over wrong HQ later)
            return False
    return True


def _name_type_is_weak(name_type: Optional[str]) -> bool:
    t = (name_type or "").lower()
    return "acronym" in t


def _accept_org_name_match(
    query_normalized: str,
    name_type: Optional[str],
    matched_normalized: Optional[str] = None,
) -> bool:
    """
    Reject weak acronym/alias hits for longer distinctive queries.

    Short queries that are themselves acronyms remain eligible.
    """
    if not _name_type_is_weak(name_type):
        return True
    q_toks = query_normalized.split()
    if len(q_toks) == 1 and len(query_normalized) <= 6:
        return True
    # Multi-word queries should not resolve solely via an unrelated acronym alias
    # unless the matched normalized name equals the query.
    if matched_normalized and matched_normalized == query_normalized:
        return True
    return False


def resolve_place(
    institution: str,
    location: Optional[str] = None,
    *,
    reference_path: Path | None = None,
    overrides_path: Path | None = None,
) -> Resolution:
    overrides = load_overrides(overrides_path)
    ov_fp = overrides_fingerprint(overrides_path)
    # Alias expands the institution for matching only. The resolution key must
    # stay keyed to the original job input so producers/consumers agree.
    aliased = apply_alias(institution, overrides)
    loc = parse_location(location)
    key = resolution_input_key(institution or "", location)
    base = Resolution(
        resolution_key=key,
        institution_original=institution or "",
        location_original=location,
        institution_normalized=normalize_name(strip_department_prefix(aliased)),
        location_normalized=normalize_name(loc["raw"] or "") if loc["raw"] else None,
        overrides_version=ov_fp,
        resolved_at=_now(),
    )

    ex = find_exclusion(aliased, location, overrides)
    if ex:
        base.resolution_status = "insufficient_information"
        base.resolution_method = "manual"
        base.diagnostic_reason = ex.get("reason") or "Excluded by manual rule"
        if loc.get("is_remote"):
            base.resolution_status = "remote"
        return base

    if loc.get("is_remote"):
        base.resolution_status = "remote"
        base.resolution_method = "unresolved"
        base.diagnostic_reason = "Remote / non-physical location"
        return base

    if is_generic_institution(aliased):
        # May still resolve city if explicit
        pass
    else:
        ov = find_override(aliased, location, overrides)
        if ov:
            base.organization_id = ov.get("organization_id")
            base.geographic_id = ov.get("geographic_id")
            base.latitude = float(ov["latitude"])
            base.longitude = float(ov["longitude"])
            base.precision = ov.get("precision") or "campus"
            base.resolution_method = "manual"
            base.resolution_status = "resolved"
            base.manually_verified = 1
            base.matched_name = aliased
            base.diagnostic_reason = ov.get("note")
            return base

    ref_path = reference_path or default_reference_path()
    if not ref_path.is_file():
        base.resolution_status = "transient_error"
        base.diagnostic_reason = f"Missing geographic reference database: {ref_path}"
        return base

    with connect_reference(ref_path, readonly=True) as conn:
        base.reference_version = _ref_versions(conn)

        if not is_generic_institution(aliased):
            # Exact / alias name matches via organization_names
            candidates_rows: list[sqlite3.Row] = []
            methods: list[str] = []
            query_norm = normalize_name(strip_department_prefix(aliased))
            for cand in institution_candidates(aliased):
                norm = normalize_name(cand)
                rows = lookup_org_by_normalized_name(conn, norm, loc.get("country_code"))
                if not rows:
                    continue
                # Prefer label/ror_display rows; filter weak acronym traps
                strong = [
                    r
                    for r in rows
                    if _accept_org_name_match(query_norm, r["name_type"], norm)
                    and not _name_type_is_weak(r["name_type"])
                ]
                weak = [
                    r
                    for r in rows
                    if _accept_org_name_match(query_norm, r["name_type"], norm)
                    and _name_type_is_weak(r["name_type"])
                ]
                chosen = strong or weak
                if not chosen:
                    continue
                candidates_rows = chosen
                name_types = {r["name_type"] or "" for r in chosen}
                if strong:
                    methods.append("ror_exact")
                elif any("acronym" in t.lower() for t in name_types):
                    methods.append("ror_alias")
                else:
                    methods.append("ror_exact")
                break

            if candidates_rows:
                # Group by ror_id
                by_ror: dict[str, list[sqlite3.Row]] = {}
                for r in candidates_rows:
                    by_ror.setdefault(r["ror_id"], []).append(r)
                if len(by_ror) > 1:
                    # Try country / admin disambiguation
                    cc = (loc.get("country_code") or "").lower()
                    filtered = by_ror
                    if cc:
                        filtered = {
                            rid: rs
                            for rid, rs in by_ror.items()
                            if any((x["country_code"] or "").lower() == cc for x in rs)
                        }
                    if loc.get("admin1") and filtered:
                        admin_filtered = {
                            rid: rs
                            for rid, rs in filtered.items()
                            if any(
                                admin1_compatible(loc.get("admin1"), x["admin1"], cc or None)
                                for x in rs
                            )
                        }
                        if admin_filtered:
                            filtered = admin_filtered
                    if len(filtered) == 1:
                        by_ror = filtered
                    elif len(filtered) > 1:
                        by_ror = filtered
                    if len(by_ror) > 1:
                        base.resolution_status = "ambiguous"
                        base.resolution_method = methods[0] if methods else "ror_exact"
                        base.diagnostic_reason = (
                            f"Multiple ROR organizations match ({len(by_ror)})"
                        )
                        return base

                # Deterministic org pick (sorted ror_id) — never depend on dict order
                rid = sorted(by_ror.keys())[0]
                rows = by_ror[rid]
                picked = _pick_org_location(rows, loc)
                if picked is None:
                    base.organization_id = f"ror:{rid}"
                    # Distinguish geo filter failure from multi-campus ambiguity
                    if loc.get("admin1") or loc.get("country_code") or loc.get("city"):
                        # Check whether any row exists but geo-incompatible
                        any_coords = [
                            r
                            for r in rows
                            if r["latitude"] is not None and r["longitude"] is not None
                        ]
                        if any_coords and (
                            loc.get("admin1")
                            and not any(
                                admin1_compatible(loc.get("admin1"), r["admin1"], loc.get("country_code"))
                                for r in any_coords
                            )
                        ):
                            base.resolution_status = "geographic_conflict"
                            base.resolution_method = methods[0] if methods else "ror_exact"
                            base.diagnostic_reason = (
                                "ROR match conflicts with supplied state/province"
                            )
                            return base
                    base.resolution_status = "ambiguous"
                    base.resolution_method = methods[0] if methods else "ror_exact"
                    base.diagnostic_reason = "Multiple campuses/locations; insufficient hint"
                    return base
                if (loc.get("country_code") or loc.get("admin1") or loc.get("city")) and not _geo_consistent(
                    picked, loc
                ):
                    base.resolution_status = "geographic_conflict"
                    base.resolution_method = methods[0] if methods else "ror_exact"
                    base.diagnostic_reason = "ROR match conflicts with supplied country/city"
                    return base

                base.organization_id = f"ror:{rid}"
                base.matched_name = picked["canonical_name"]
                base.matched_city = picked["city"]
                base.matched_region = picked["admin1"]
                base.matched_country = picked["country_code"]
                base.latitude = float(picked["latitude"])
                base.longitude = float(picked["longitude"])
                # ROR coords are typically locality-associated → city precision
                base.precision = "city"
                if picked["geonames_id"]:
                    base.geographic_id = f"ror:{rid}:geonames:{picked['geonames_id']}"
                else:
                    base.geographic_id = f"ror:{rid}"
                base.resolution_method = methods[0] if methods else "ror_exact"
                base.resolution_status = "resolved"
                base.match_score = 1.0
                return base

        # City fallback — only with explicit city, never country/state alone
        if loc.get("too_coarse"):
            base.resolution_status = "insufficient_information"
            base.diagnostic_reason = "Location too coarse (country/region only)"
            return base

        city = loc.get("city")
        if city and not is_generic_institution(city):
            city_n = normalize_name(city)
            cities = lookup_city(conn, city_n, loc.get("country_code"), loc.get("admin1"))
            if not cities:
                base.resolution_status = "no_match"
                reason = "No ROR org match; city not found in GeoNames subset"
                if loc.get("admin1"):
                    reason = (
                        "No ROR org match; city not found for supplied state/province "
                        "in GeoNames subset"
                    )
                base.diagnostic_reason = reason
                return base
            if not loc.get("country_code") and not loc.get("admin1") and len(cities) > 1:
                # Ambiguous city name without context (Cambridge, etc.)
                countries = {c["country_code"] for c in cities}
                if len(countries) > 1:
                    base.resolution_status = "ambiguous"
                    base.resolution_method = "geonames_city"
                    base.diagnostic_reason = (
                        f"Ambiguous city '{city}' across {len(countries)} countries"
                    )
                    return base
            top = cities[0]
            # If multiple in same country without admin disambiguation and close populations
            if len(cities) > 1 and not loc.get("admin1"):
                # Accept top population only when clearly dominant
                if cities[1]["population"] and top["population"]:
                    if cities[1]["population"] > 0.5 * top["population"]:
                        base.resolution_status = "ambiguous"
                        base.resolution_method = "geonames_city"
                        base.diagnostic_reason = f"Ambiguous city '{city}' within country"
                        return base
            base.latitude = float(top["latitude"])
            base.longitude = float(top["longitude"])
            base.precision = "city"
            base.geographic_id = f"geonames:{top['geonames_id']}"
            base.matched_city = top["canonical_name"]
            base.matched_region = top["admin1"]
            base.matched_country = top["country_code"]
            base.resolution_method = "geonames_city"
            base.resolution_status = "resolved"
            base.match_score = 0.8
            if is_generic_institution(aliased):
                base.diagnostic_reason = "Institution generic/unknown; city-level pin only"
            return base

        base.resolution_status = "no_match"
        base.diagnostic_reason = "No acceptable ROR or city match"
        return base


def resolution_to_row(res: Resolution) -> dict[str, Any]:
    return asdict(res)
