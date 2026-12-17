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
        "biology",
        "biological",
        "ecology",
        "evolution",
        "sciences",
        "science",
        "life",
        "natural",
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
        "u",
        "usa",
        "uk",
        "au",
        "eu",
        "east",
        "west",
        "north",
        "south",
        "royal",
        "national",
        "state",
        "federal",
        "assistant",
        "professor",
        "lecturer",
        "postdoc",
        "postdoctoral",
        "technician",
        "curator",
        "position",
        "positions",
        "app",
        "iff",
        "nhm",
        "vu",
        "uc",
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
    "PR": "puerto rico",
    "GU": "guam",
    "VI": "us virgin islands",
    "AS": "american samoa",
    "MP": "northern mariana islands",
}
US_STATE_NAME_TO_CODE = {v: k for k, v in US_STATE_ABBREV.items()}
# Extra display forms → code
US_STATE_NAME_TO_CODE.update(
    {
        "district of columbia": "DC",
        "washington dc": "DC",
        "washington d c": "DC",
    }
)

CA_PROVINCE_ABBREV = {
    "AB": "alberta",
    "BC": "british columbia",
    "MB": "manitoba",
    "NB": "new brunswick",
    "NL": "newfoundland and labrador",
    "NS": "nova scotia",
    "NT": "northwest territories",
    "NU": "nunavut",
    "ON": "ontario",
    "PE": "prince edward island",
    "QC": "quebec",
    "SK": "saskatchewan",
    "YT": "yukon",
}
CA_PROVINCE_NAME_TO_CODE = {v: k for k, v in CA_PROVINCE_ABBREV.items()}
CA_PROVINCE_NAME_TO_CODE["québec"] = "QC"
CA_PROVINCE_NAME_TO_CODE["quebec"] = "QC"

COUNTRY_ALIASES = {
    "usa": "us",
    "u.s.a.": "us",
    "u.s.": "us",
    "united states": "us",
    "united states of america": "us",
    "america": "us",
    "uk": "gb",
    "u.k.": "gb",
    "united kingdom": "gb",
    "great britain": "gb",
    "england": "gb",
    "scotland": "gb",
    "wales": "gb",
    "northern ireland": "gb",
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
    "holland": "nl",
    "belgium": "be",
    "austria": "at",
    "switzerland": "ch",
    "spain": "es",
    "italy": "it",
    "portugal": "pt",
    "ireland": "ie",
    "republic of ireland": "ie",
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
    "uae": "ae",
    "u.a.e.": "ae",
    "united arab emirates": "ae",
    "emirates": "ae",
    "czech republic": "cz",
    "czechia": "cz",
    "south africa": "za",
    "kenya": "ke",
    "ghana": "gh",
    "nigeria": "ng",
    "peru": "pe",
    "colombia": "co",
    "ecuador": "ec",
    "costa rica": "cr",
    "panama": "pa",
    "uruguay": "uy",
    "hungary": "hu",
    "greece": "gr",
    "turkey": "tr",
    "turkiye": "tr",
    "iceland": "is",
    "luxembourg": "lu",
    "puerto rico": "pr",
}

COARSE_REGION_TOKENS = frozenset(
    {
        "europe",
        "europe other",
        "north america",
        "south america",
        "africa",
        "asia",
        "oceania",
        "other",
        "worldwide",
        "global",
        "various",
        "multiple",
        "international",
    }
)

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
    # Normalize curly apostrophes / quotes before stripping.
    text = text.replace("'", "'").replace("'", "'").replace("`", "'")
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")
    text = re.sub(r"[\"'`´]", "", text)
    text = re.sub(r"[/\\|]+", " ", text)
    text = re.sub(r"[^\w\s\-]", " ", text, flags=re.UNICODE)
    text = re.sub(r"[-_]+", " ", text)
    text = normalize_whitespace(text)
    return text


def normalize_admin1(
    admin: Optional[str],
    country_code: Optional[str] = None,
) -> dict[str, Optional[str]]:
    """
    Canonicalize an administrative region for comparison.

    GeoNames US/CA admin1 codes are two-letter (NC, ON). ROR often stores
    full names (North Carolina). Return both code and normalized name forms.
    """
    raw = normalize_whitespace(fix_mojibake(admin or ""))
    if not raw:
        return {"raw": None, "code": None, "name": None, "country_code": country_code}
    cc = (country_code or "").lower() or None
    upper = raw.upper().replace(".", "")
    name_n = normalize_name(raw)

    code = None
    name = name_n

    if len(upper) == 2 and upper.isalpha():
        if upper in US_STATE_ABBREV:
            code = upper
            name = US_STATE_ABBREV[upper]
            cc = cc or "us"
        elif upper in CA_PROVINCE_ABBREV:
            code = upper
            name = CA_PROVINCE_ABBREV[upper]
            cc = cc or "ca"
    else:
        if name_n in US_STATE_NAME_TO_CODE:
            code = US_STATE_NAME_TO_CODE[name_n]
            name = US_STATE_ABBREV[code]
            cc = cc or "us"
        elif name_n in CA_PROVINCE_NAME_TO_CODE:
            code = CA_PROVINCE_NAME_TO_CODE[name_n]
            name = CA_PROVINCE_ABBREV.get(code, name_n)
            cc = cc or "ca"

    return {"raw": raw, "code": code, "name": name, "country_code": cc}


def admin1_compatible(a: Optional[str], b: Optional[str], country_code: Optional[str] = None) -> bool:
    """True when two admin1 strings refer to the same region (or either missing)."""
    if not a or not b:
        return True
    left = normalize_admin1(a, country_code)
    right = normalize_admin1(b, country_code)
    if left["code"] and right["code"]:
        return left["code"] == right["code"]
    if left["name"] and right["name"]:
        if left["name"] == right["name"]:
            return True
        # Soft containment for longer subdivision names
        return left["name"] in right["name"] or right["name"] in left["name"]
    return normalize_name(a) == normalize_name(b)


def distinctive_tokens(normalized_name: str) -> list[str]:
    tokens = []
    for tok in normalized_name.split():
        if len(tok) < 2 and tok not in {"u"}:
            continue
        if tok in GENERIC_INSTITUTION_TOKENS:
            continue
        tokens.append(tok)
    return tokens


_INSTITUTIONAL_FORM_SUFFIXES = frozenset(
    {
        "university",
        "college",
        "institute",
        "institution",
        "school",
        "laboratory",
        "lab",
        "academy",
        "conservatory",
        "polytechnic",
        "universitat",
        "universidad",
        "universite",
    }
)


def is_generic_institution(institution: str) -> bool:
    norm = normalize_name(institution)
    if not norm:
        return True
    # Single ultra-short token or only generics
    toks = distinctive_tokens(norm)
    if len(toks) == 0:
        # "Centre College" / similar: institutional form whose only content words are
        # also generic tokens alone (centre/center). Still treat as a real name so
        # exact ROR matching can run.
        words = [w for w in norm.split() if w not in {"the", "of", "and", "for", "at"}]
        if len(words) >= 2 and words[-1] in _INSTITUTIONAL_FORM_SUFFIXES:
            return False
        return True
    # Bare acronyms of length <= 3 without further context are too weak alone
    if len(norm.split()) == 1 and len(norm) <= 3 and norm.isalpha():
        return True
    return False


def strip_department_prefix(institution: str) -> str:
    inst = normalize_whitespace(fix_mojibake(institution or ""))
    patterns = [
        r"^Department of [^,]+,\s*(.+)$",
        r"^Dept\.?\s+of [^,]+,\s*(.+)$",
        r"^(.+?),\s*(?:Department|Dept\.?|School) of .+$",
        r"^(.+?)\s+School of Medicine$",
        r"^(.+?)\s+Health Sciences Center\b.*$",
        r"^(?:Department|Dept\.?|School|Faculty|Institute|Center|Centre) of .+?\s+at\s+(.+)$",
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


def _expand_institution_variants(raw: str) -> list[str]:
    """Generate permissive display variants without dropping campus/geo qualifiers."""
    variants = [raw]
    # Leading The
    if re.match(r"^The\s+", raw, re.I):
        variants.append(re.sub(r"^The\s+", "", raw, flags=re.I).strip())
    else:
        variants.append(f"The {raw}")

    replacements = [
        (r"\bUniv\.?\b", "University"),
        (r"\bUniversity\b", "Univ"),
        (r"\bIntl\.?\b", "International"),
        (r"\bInternational\b", "Intl"),
        (r"\bInst\.?\b", "Institute"),
        (r"\bInstitute\b", "Inst"),
        (r"\bLab\.?\b", "Laboratory"),
        (r"\bLaboratory\b", "Lab"),
        (r"\bSt\.?\b", "Saint"),
        (r"\bSaint\b", "St"),
        (r"\bDept\.?\b", "Department"),
    ]
    base = re.sub(r"^The\s+", "", raw, flags=re.I).strip()
    variants.append(base)
    for pat, repl in replacements:
        swapped = re.sub(pat, repl, base, flags=re.I)
        if swapped != base:
            variants.append(swapped)

    # Penn State ↔ Pennsylvania State
    if re.search(r"\bPenn State\b", base, re.I):
        variants.append(re.sub(r"\bPenn State\b", "Pennsylvania State", base, flags=re.I))
    if re.search(r"\bPennsylvania State\b", base, re.I):
        variants.append(re.sub(r"\bPennsylvania State\b", "Penn State", base, flags=re.I))

    # UNC / CSU shorthand expansions are handled via curated aliases; keep campus tokens.
    return variants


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
        # Never emit ultra-generic single tokens as candidates
        if is_generic_institution(value) and len(key.split()) <= 2:
            # Still allow the original raw once for override/exclusion matching
            if value != raw:
                return
        seen.add(key)
        out.append(value)

    add(raw)
    stripped = strip_department_prefix(raw)
    add(stripped)
    for v in _expand_institution_variants(stripped or raw):
        add(v)

    # Split joint employers / paired orgs: "Auburn University / USFWS"
    for piece in re.split(r"\s*(?:/|;|&|\band\b)\s*", stripped or raw, flags=re.I):
        piece = piece.strip(" -\t")
        if len(normalize_name(piece)) >= 8:
            add(piece)
            for v in _expand_institution_variants(piece):
                add(v)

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


def _country_from_token(token: str) -> Optional[str]:
    n = normalize_name(token)
    if n in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[n]
    if re.fullmatch(r"[A-Za-z]{2}", token or ""):
        up = token.upper()
        # Avoid treating US state codes as countries
        if up in US_STATE_ABBREV or up in CA_PROVINCE_ABBREV:
            return None
        alias = COUNTRY_ALIASES.get(token.lower())
        if alias:
            return alias
        if len(up) == 2:
            return up.lower()
    return None


def parse_location(location: Optional[str]) -> dict[str, Optional[str]]:
    """
    Parse free-text location into structured hints.

    Returns keys: raw, city, admin1, country_code, is_remote, too_coarse,
    has_physical_worksite
    """
    raw = normalize_whitespace(fix_mojibake(location or ""))
    result: dict[str, Optional[str] | bool] = {
        "raw": raw or None,
        "city": None,
        "admin1": None,
        "country_code": None,
        "is_remote": False,
        "too_coarse": False,
        "has_physical_worksite": False,
    }
    if not raw:
        return result  # type: ignore[return-value]

    lower = raw.lower()
    norm = normalize_name(raw)

    # Fully remote / remote-only
    remote_only = {
        "remote",
        "hybrid",
        "worldwide",
        "global",
        "online",
        "fully remote",
        "remote only",
    }
    if norm in remote_only or lower in remote_only:
        result["is_remote"] = True
        return result  # type: ignore[return-value]

    # "Remote, USA" / "Fully remote, United States" → remote (no pin)
    if re.match(r"^(fully\s+)?remote\b", lower) and not re.search(
        r"\b(?:in|at|based)\b.+\b(?:university|college|institute|lab)\b",
        lower,
    ):
        # If the remainder is only a country/state, treat as remote
        remainder = re.sub(r"^(fully\s+)?remote[,\s]*", "", raw, flags=re.I).strip(" ,")
        if not remainder or _country_from_token(remainder) or normalize_name(remainder) in US_STATE_ABBREV.values():
            result["is_remote"] = True
            result["country_code"] = _country_from_token(remainder) if remainder else None
            return result  # type: ignore[return-value]
        # Hybrid with a physical worksite after remote marker — continue parsing remainder
        raw = remainder
        result["raw"] = raw
        result["has_physical_worksite"] = True

    # Strip trailing (US) / (DE) country codes.
    paren = re.match(r"^(.+?)\s*\(([A-Za-z .]{2,24})\)\s*$", raw)
    if paren:
        raw_core = paren.group(1).strip()
        hint = paren.group(2).strip()
        cc = _country_from_token(hint)
        if cc:
            result["country_code"] = cc
            raw = raw_core
            result["raw"] = raw
        else:
            # Parenthetical may be a state: (NC)
            admin = normalize_admin1(hint)
            if admin["code"]:
                result["admin1"] = admin["name"]
                result["country_code"] = admin["country_code"] or result["country_code"]
                raw = raw_core
                result["raw"] = raw

    parts = [normalize_whitespace(p) for p in re.split(r"[,;/]", raw) if normalize_whitespace(p)]
    if not parts:
        return result  # type: ignore[return-value]

    # Trailing country
    cc = _country_from_token(parts[-1])
    if cc:
        result["country_code"] = cc
        parts = parts[:-1]

    if not parts:
        result["too_coarse"] = True
        return result  # type: ignore[return-value]

    # Trailing US/CA admin code or name
    last = parts[-1]
    last_admin = normalize_admin1(last, result.get("country_code"))  # type: ignore[arg-type]
    if last_admin["code"] or (
        normalize_name(last) in US_STATE_ABBREV.values()
        or normalize_name(last) in CA_PROVINCE_ABBREV.values()
    ):
        result["admin1"] = last_admin["name"] or normalize_name(last)
        result["country_code"] = last_admin["country_code"] or result["country_code"]
        if last_admin["code"] and last_admin["code"] in US_STATE_ABBREV:
            result["country_code"] = result["country_code"] or "us"
        parts = parts[:-1]

    if not parts:
        # Only admin/country → too coarse (no city)
        result["too_coarse"] = True
        return result  # type: ignore[return-value]

    if len(parts) == 1:
        only = normalize_name(parts[0])
        if only in COARSE_REGION_TOKENS or only in COUNTRY_ALIASES or only in US_STATE_ABBREV.values() or only in CA_PROVINCE_ABBREV.values():
            if only in US_STATE_ABBREV.values() or only in CA_PROVINCE_ABBREV.values():
                result["admin1"] = only
                result["country_code"] = result["country_code"] or (
                    "us" if only in US_STATE_ABBREV.values() else "ca"
                )
            elif only in COUNTRY_ALIASES:
                result["country_code"] = COUNTRY_ALIASES[only]
            result["too_coarse"] = True
            return result  # type: ignore[return-value]
        result["city"] = parts[0]
        result["has_physical_worksite"] = True
        return result  # type: ignore[return-value]

    # city, [admin already stripped], extras → city is first token
    result["city"] = parts[0]
    if len(parts) >= 2 and not result["admin1"]:
        maybe_admin = normalize_admin1(parts[1], result.get("country_code"))  # type: ignore[arg-type]
        if maybe_admin["code"] or normalize_name(parts[1]) in US_STATE_ABBREV.values():
            result["admin1"] = maybe_admin["name"] or normalize_name(parts[1])
            result["country_code"] = maybe_admin["country_code"] or result["country_code"]
        else:
            # Unusual multi-part — keep second as admin1 hint
            result["admin1"] = parts[1]
    result["has_physical_worksite"] = True
    result["too_coarse"] = False
    return result  # type: ignore[return-value]


def resolution_input_key(institution: str, location: Optional[str]) -> str:
    """Versioned normalized input key for unresolved / pending queries."""
    inst = normalize_name(strip_department_prefix(institution or ""))
    loc = parse_location(location)
    admin = normalize_admin1(loc.get("admin1"), loc.get("country_code"))  # type: ignore[arg-type]
    loc_bits = [
        normalize_name(loc["city"] or ""),
        admin["code"] or admin["name"] or "",
        (loc["country_code"] or ""),
        "remote" if loc["is_remote"] else "",
    ]
    payload = "|".join([inst, *[b for b in loc_bits if b]])
    return f"v2:{payload}"
