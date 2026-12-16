"""Centralized institution / location normalization for geographic matching."""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

# Words that alone must never establish an institutional identity.
GENERIC_INSTITUTION_TOKENS = frozenset(
    {
        "job",
        "jobs",
        "university",
        "college",
        "institute",
        "institution",
        "department",
        "school",
        "center",
        "centre",
        "research",
        "laboratory",
        "lab",
        "faculty",
        "various",
        "multiple",
        "remote",
        "hybrid",
        "worldwide",
        "tbd",
        "n/a",
        "na",
        "unknown",
        "none",
        "null",
        "the",
        "and",
        "of",
        "for",
        "in",
        "at",
        "de",
        "la",
        "le",
        "der",
        "die",
        "das",
        "und",
    }
)

NON_PLACE_LOCATION_TOKENS = frozenset(
    {
        "remote",
        "hybrid",
        "worldwide",
        "global",
        "various",
        "multiple",
        "tbd",
        "n/a",
        "na",
        "online",
        "anywhere",
        "flexible",
    }
)

US_STATE_ABBREV = {
    "AL": "alabama",
    "AK": "alaska",
    "AZ": "arizona",
    "AR": "arkansas",
    "CA": "california",
    "CO": "colorado",
    "CT": "connecticut",
    "DE": "delaware",
    "DC": "district of columbia",
    "FL": "florida",
    "GA": "georgia",
    "HI": "hawaii",
    "ID": "idaho",
    "IL": "illinois",
    "IN": "indiana",
    "IA": "iowa",
    "KS": "kansas",
    "KY": "kentucky",
    "LA": "louisiana",
    "ME": "maine",
    "MD": "maryland",
    "MA": "massachusetts",
    "MI": "michigan",
    "MN": "minnesota",
    "MS": "mississippi",
    "MO": "missouri",
    "MT": "montana",
    "NE": "nebraska",
    "NV": "nevada",
    "NH": "new hampshire",
    "NJ": "new jersey",
    "NM": "new mexico",
    "NY": "new york",
    "NC": "north carolina",
    "ND": "north dakota",
    "OH": "ohio",
    "OK": "oklahoma",
    "OR": "oregon",
    "PA": "pennsylvania",
    "RI": "rhode island",
    "SC": "south carolina",
    "SD": "south dakota",
    "TN": "tennessee",
    "TX": "texas",
    "UT": "utah",
    "VT": "vermont",
    "VA": "virginia",
    "WA": "washington",
    "WV": "west virginia",
    "WI": "wisconsin",
    "WY": "wyoming",
}

COUNTRY_ALIASES = {
    "usa": "us",
    "u.s.a.": "us",
    "u.s.": "us",
    "united states": "us",
    "united states of america": "us",
    "uk": "gb",
    "u.k.": "gb",
    "united kingdom": "gb",
    "great britain": "gb",
    "england": "gb",
    "scotland": "gb",
    "wales": "gb",
    "deutschland": "de",
    "germany": "de",
    "france": "fr",
    "canada": "ca",
    "australia": "au",
    "sweden": "se",
    "norway": "no",
    "denmark": "dk",
    "finland": "fi",
    "netherlands": "nl",
    "the netherlands": "nl",
    "belgium": "be",
    "austria": "at",
    "switzerland": "ch",
    "spain": "es",
    "italy": "it",
    "portugal": "pt",
    "ireland": "ie",
    "poland": "pl",
    "japan": "jp",
    "china": "cn",
    "taiwan": "tw",
    "india": "in",
    "brazil": "br",
    "mexico": "mx",
    "chile": "cl",
    "argentina": "ar",
    "israel": "il",
    "singapore": "sg",
    "new zealand": "nz",
    "south korea": "kr",
    "korea": "kr",
    "hong kong": "hk",
    "saudi arabia": "sa",
}

# Common latin transliteration repairs for umlauts etc.
_TRANSLIT = str.maketrans(
    {
        "ä": "ae",
        "ö": "oe",
        "ü": "ue",
        "ß": "ss",
        "æ": "ae",
        "ø": "oe",
        "å": "aa",
    }
)


def fix_mojibake(text: str) -> str:
    """Best-effort repair of UTF-8 misread as latin-1 (e.g. SÃ£o → São)."""
    if not text or "Ã" not in text and "Â" not in text:
        return text
    try:
        repaired = text.encode("latin-1").decode("utf-8")
        if repaired and repaired != text:
            return repaired
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    return text


def fold_unicode(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.translate(_TRANSLIT)
    # Strip combining marks after NFKD for ascii-ish matching keys.
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def normalize_name(text: str) -> str:
    """Canonical matching key for institution / city names."""
    text = fix_mojibake(text)
    text = fold_unicode(text).lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[\"'`´]", "", text)
    text = re.sub(r"[/\\|]+", " ", text)
    text = re.sub(r"[^\w\s\-]", " ", text, flags=re.UNICODE)
    text = re.sub(r"[-_]+", " ", text)
    text = normalize_whitespace(text)
    return text


def distinctive_tokens(normalized_name: str) -> list[str]:
    tokens = []
    for tok in normalized_name.split():
        if len(tok) < 2:
            continue
        if tok in GENERIC_INSTITUTION_TOKENS:
            continue
        tokens.append(tok)
    return tokens


def is_generic_institution(institution: str) -> bool:
    norm = normalize_name(institution)
    if not norm:
        return True
    toks = distinctive_tokens(norm)
    return len(toks) == 0


def strip_department_prefix(institution: str) -> str:
    inst = normalize_whitespace(fix_mojibake(institution or ""))
    patterns = [
        r"^Department of [^,]+,\s*(.+)$",
        r"^Dept\.?\s+of [^,]+,\s*(.+)$",
        r"^(.+?),\s*(?:Department|Dept\.?|School) of .+$",
        r"^(.+?)\s+School of Medicine$",
        r"^(.+?)\s+Health Sciences Center\b.*$",
    ]
    for pat in patterns:
        m = re.match(pat, inst, re.I)
        if m:
            return m.group(1).strip()
    return inst


def extract_acronym(institution: str) -> Optional[str]:
    """Return parenthetical acronym if present and plausible (2–8 letters)."""
    m = re.search(r"\(([A-Za-z][A-Za-z0-9&\-]{1,7})\)\s*$", institution or "")
    if not m:
        return None
    ac = re.sub(r"[^A-Za-z0-9]", "", m.group(1)).upper()
    if 2 <= len(ac) <= 8:
        return ac
    return None


def institution_candidates(institution: str) -> list[str]:
    """Ordered unique display-ish candidates for matching (original variants)."""
    raw = normalize_whitespace(fix_mojibake(institution or ""))
    out: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        value = normalize_whitespace(value)
        key = normalize_name(value)
        if not value or not key or key in seen:
            return
        seen.add(key)
        out.append(value)

    add(raw)
    stripped = strip_department_prefix(raw)
    add(stripped)

    m = re.match(r"^(University of [^,/]+)", raw, re.I)
    if m:
        add(m.group(1))

    m = re.match(r"^([^,]*University[^,]*)", raw, re.I)
    if m:
        add(m.group(1))

    # Drop trailing parenthetical acronym for a cleaner name try.
    no_ac = re.sub(r"\s*\([^)]{2,12}\)\s*$", "", raw).strip()
    add(no_ac)
    return out


def parse_location(location: Optional[str]) -> dict[str, Optional[str]]:
    """
    Parse free-text location into structured hints.

    Returns keys: raw, city, admin1, country_code, is_remote, too_coarse
    """
    raw = normalize_whitespace(fix_mojibake(location or ""))
    result = {
        "raw": raw or None,
        "city": None,
        "admin1": None,
        "country_code": None,
        "is_remote": False,
        "too_coarse": False,
    }
    if not raw:
        return result

    lower = raw.lower()
    if lower in NON_PLACE_LOCATION_TOKENS or any(
        tok in NON_PLACE_LOCATION_TOKENS for tok in normalize_name(raw).split()
    ):
        if normalize_name(raw) in NON_PLACE_LOCATION_TOKENS or lower in {
            "remote",
            "hybrid",
            "worldwide",
            "global",
            "online",
        }:
            result["is_remote"] = True
            return result

    # Strip trailing (US) / (DE) country codes.
    paren = re.match(r"^(.+?)\s*\(([A-Za-z]{2,3})\)\s*$", raw)
    if paren:
        raw_core = paren.group(1).strip()
        cc = paren.group(2).upper()
        alias = COUNTRY_ALIASES.get(cc.lower()) or COUNTRY_ALIASES.get(paren.group(2).lower())
        if len(cc) == 2:
            result["country_code"] = (alias or cc).lower()[:2] if alias else cc.lower()
        elif alias:
            result["country_code"] = alias
        raw = raw_core
        result["raw"] = raw

    parts = [normalize_whitespace(p) for p in raw.split(",") if normalize_whitespace(p)]
    if not parts:
        return result

    # Expand trailing US state abbrev: "City, NY"
    if len(parts) >= 2 and re.fullmatch(r"[A-Z]{2}", parts[-1]):
        state = US_STATE_ABBREV.get(parts[-1])
        if state:
            parts[-1] = state.title()
            if not result["country_code"]:
                result["country_code"] = "us"

    # Country detection on last token
    last_norm = normalize_name(parts[-1])
    if last_norm in COUNTRY_ALIASES:
        result["country_code"] = COUNTRY_ALIASES[last_norm]
        parts = parts[:-1]

    if not parts:
        # Only a country / coarse region was provided.
        result["too_coarse"] = True
        return result

    # Single token that is a US state / known coarse region
    if len(parts) == 1:
        only = normalize_name(parts[0])
        if only in US_STATE_ABBREV.values() or only in {
            "california",
            "texas",
            "new york",
            "germany",
            "france",
            "united kingdom",
            "england",
            "scotland",
            "wales",
            "europe",
            "north america",
        }:
            if only in US_STATE_ABBREV.values() or only in {
                "california",
                "texas",
                "new york",
            }:
                result["admin1"] = parts[0]
                result["country_code"] = result["country_code"] or "us"
            result["too_coarse"] = True
            return result
        result["city"] = parts[0]
        return result

    # city, admin1 [, country already stripped]
    result["city"] = parts[0]
    if len(parts) >= 2:
        result["admin1"] = parts[1]
    return result


def resolution_input_key(institution: str, location: Optional[str]) -> str:
    """Versioned normalized input key for unresolved / pending queries."""
    inst = normalize_name(strip_department_prefix(institution or ""))
    loc = parse_location(location)
    loc_bits = [
        normalize_name(loc["city"] or ""),
        normalize_name(loc["admin1"] or ""),
        (loc["country_code"] or ""),
        "remote" if loc["is_remote"] else "",
    ]
    payload = "|".join([inst, *[b for b in loc_bits if b]])
    return f"v1:{payload}"
