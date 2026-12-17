"""Manual geographic corrections (aliases, overrides, exclusions)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from jobboards.geo.normalize import normalize_admin1, normalize_name, parse_location

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OVERRIDES_PATH = ROOT / "data" / "geo-overrides.json"


def load_overrides(path: Path | None = None) -> dict[str, Any]:
    path = path or DEFAULT_OVERRIDES_PATH
    if not path.is_file():
        return {"version": 1, "aliases": {}, "overrides": [], "exclusions": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Overrides file must be a JSON object: {path}")
    data.setdefault("aliases", {})
    data.setdefault("overrides", [])
    data.setdefault("exclusions", [])
    if not isinstance(data["aliases"], dict):
        raise ValueError("overrides.aliases must be an object")
    if not isinstance(data["overrides"], list):
        raise ValueError("overrides.overrides must be a list")
    if not isinstance(data["exclusions"], list):
        raise ValueError("overrides.exclusions must be a list")
    return data


def overrides_fingerprint(path: Path | None = None) -> str:
    path = path or DEFAULT_OVERRIDES_PATH
    if not path.is_file():
        return "missing"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return digest


def apply_alias(institution: str, overrides: dict[str, Any] | None = None) -> str:
    data = overrides or load_overrides()
    aliases = data.get("aliases") or {}
    # Exact raw, then normalized key match
    if institution in aliases:
        return str(aliases[institution])
    norm = normalize_name(institution)
    for src, dest in aliases.items():
        if normalize_name(src) == norm:
            return str(dest)
    return institution


def find_exclusion(
    institution: str,
    location: Optional[str],
    overrides: dict[str, Any] | None = None,
) -> Optional[dict[str, Any]]:
    data = overrides or load_overrides()
    inst_n = normalize_name(institution)
    loc = parse_location(location)
    loc_n = normalize_name(loc["raw"] or "")
    for ex in data.get("exclusions") or []:
        match = ex.get("match") or {}
        if match.get("institution_normalized") and match["institution_normalized"] != inst_n:
            continue
        if match.get("location_normalized") and match["location_normalized"] != loc_n:
            continue
        if match.get("country_code") and match["country_code"] != (loc["country_code"] or ""):
            continue
        return ex
    return None


def find_override(
    institution: str,
    location: Optional[str],
    overrides: dict[str, Any] | None = None,
) -> Optional[dict[str, Any]]:
    data = overrides or load_overrides()
    inst_n = normalize_name(institution)
    loc = parse_location(location)
    admin = normalize_admin1(loc.get("admin1"), loc.get("country_code"))
    for ov in data.get("overrides") or []:
        match = ov.get("match") or {}
        if match.get("institution_normalized") and match["institution_normalized"] != inst_n:
            continue
        if match.get("country_code") and match["country_code"] != (loc["country_code"] or ""):
            continue
        if match.get("city_normalized") and match["city_normalized"] != normalize_name(
            loc["city"] or ""
        ):
            continue
        if match.get("admin1_code"):
            want = str(match["admin1_code"]).upper()
            have = (admin.get("code") or "").upper()
            if have != want:
                continue
        lat, lon = ov.get("latitude"), ov.get("longitude")
        if lat is None or lon is None:
            continue
        return ov
    return None
