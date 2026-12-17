"""Extract geographic evidence from EvolDir source_slug and description_raw."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from jobboards.geo.normalize import (
    COUNTRY_ALIASES,
    US_STATE_ABBREV,
    US_STATE_NAME_TO_CODE,
    fold_unicode,
    normalize_name,
    normalize_whitespace,
    parse_location,
)

INSTITUTION_ANCHORS = (
    "university",
    "universitat",
    "universiteit",
    "universite",
    "universidad",
    "universidade",
    "college",
    "institute",
    "institut",
    "museum",
    "academy",
    "laboratory",
    "laboratories",
    "arboretum",
    "zoo",
    "centre",
    "center",
    "school",
    "conservatory",
    "observatory",
    "station",
)

HIRING_CUES = (
    "position at",
    "based in",
    "based at",
    "located in",
    "located at",
    "will be based at",
    "will be based in",
    "applications are invited by",
    "applications are invited for a position at",
    "department of",
    "hosted by",
    "employer",
    "hiring",
)

# Tokens that often appear as institution in broken slug parses
WEAK_SLUG_INSTITUTIONS = frozenset(
    {
        "u",
        "usa",
        "uk",
        "job",
        "east",
        "west",
        "north",
        "south",
        "royal",
        "natural",
        "national",
        "iff",
        "nhm",
        "vu",
        "uc",
        "au",
        "app",
        "i",
        "icatch",
        "hamburg",
        "bonn",
        "omaha",
        "phoenix",
        "abu",
        "abudhabi",
    }
)

_CAMEL_SPLIT = re.compile(
    r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=\bU)(?=[A-Z][a-z])|(?<=[a-z])(?=U\b)"
)


@dataclass
class EvolDirEvidence:
    institution_candidates: list[str] = field(default_factory=list)
    location_hint: Optional[str] = None
    city: Optional[str] = None
    admin1: Optional[str] = None
    country_code: Optional[str] = None
    is_remote: bool = False
    evidence_notes: list[str] = field(default_factory=list)
    fingerprint_parts: list[str] = field(default_factory=list)

    def as_location_string(self) -> Optional[str]:
        if self.is_remote:
            return "Remote"
        bits = [b for b in (self.city, self.admin1, (self.country_code or "").upper()) if b]
        if bits:
            return ", ".join(bits)
        return self.location_hint


def _split_slug_tokens(slug: str) -> list[str]:
    raw = (slug or "").strip()
    if not raw:
        return []
    # Normalize separators then CamelCase-split residual chunks
    pieces = re.split(r"[._\-/]+", raw)
    out: list[str] = []
    for p in pieces:
        if not p:
            continue
        parts = _CAMEL_SPLIT.sub(" ", p).split()
        out.extend(parts or [p])
    return out


def _token_country(tok: str) -> Optional[str]:
    n = normalize_name(tok)
    if n in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[n]
    if re.fullmatch(r"[A-Za-z]{2}", tok or ""):
        up = tok.upper()
        if up in US_STATE_ABBREV:
            return None
        if n in COUNTRY_ALIASES:
            return COUNTRY_ALIASES[n]
        # Common 2-letter country codes appearing in slugs
        if up in {"US", "UK", "DE", "FR", "CA", "AU", "SE", "NO", "DK", "FI", "NL", "BE", "AT", "CH", "ES", "IT", "IE", "PL", "JP", "CN", "NZ", "AE", "MX", "BR"}:
            return {"UK": "gb", "US": "us"}.get(up, up.lower())
    return None


# Two-letter tokens that are common English words — only accept as US states
# when they appear as uppercase codes in the original slug (e.g. ".IN." / "_IN_").
_AMBIGUOUS_STATE_CODES = frozenset(
    {"IN", "OR", "ME", "HI", "OK", "DE", "PA", "LA", "MT", "CO", "OH", "ID", "AL", "MA"}
)


def _token_admin(tok: str, *, allow_ambiguous_code: bool = False) -> Optional[tuple[str, str]]:
    """Return (code, country) for US state / CA province tokens."""
    up = tok.upper().replace(".", "")
    if len(tok) == 2 and tok.isupper() and up in US_STATE_ABBREV:
        return up, "us"
    if up in US_STATE_ABBREV:
        if up in _AMBIGUOUS_STATE_CODES and not allow_ambiguous_code and not tok.isupper():
            return None
        if len(tok) == 2 and not tok.isupper() and up in _AMBIGUOUS_STATE_CODES:
            return None
        if len(tok) == 2 and tok.islower():
            return None
        return up, "us"
    n = normalize_name(tok)
    if n in US_STATE_NAME_TO_CODE:
        return US_STATE_NAME_TO_CODE[n], "us"
    return None


def _uppercase_codes_in_slug(slug: str) -> set[str]:
    return {m.group(1) for m in re.finditer(r"(?:^|[._\-/])([A-Z]{2})(?:[._\-/]|$)", slug or "")}


def parse_evoldir_slug(slug: str) -> EvolDirEvidence:
    """
    Extract city / region / country / institution hints from EvolDir slugs.

    Examples:
      East_Carolina_U.NC_USA_Tenure-track_position
      IFF.Wilmington.DE.USA
      Hamburg.Germany.LIB
      VU_Amsterdam
    """
    ev = EvolDirEvidence()
    tokens = _split_slug_tokens(slug)
    if not tokens:
        return ev

    upper_codes = _uppercase_codes_in_slug(slug)
    geo_idxs: set[int] = set()
    admin_from_fullname: Optional[str] = None
    admin_from_code: Optional[str] = None
    # Scan for country / state tokens from the right
    for i, tok in enumerate(tokens):
        cc = _token_country(tok)
        if cc:
            ev.country_code = cc
            geo_idxs.add(i)
            ev.evidence_notes.append(f"slug_country:{tok}")
            continue
        allow = tok.upper() in upper_codes
        admin = _token_admin(tok, allow_ambiguous_code=allow)
        if admin:
            code, cc = admin
            name = US_STATE_ABBREV.get(code, code.lower())
            if len(tok) > 2:
                admin_from_fullname = name
            else:
                admin_from_code = name
            ev.country_code = ev.country_code or cc
            geo_idxs.add(i)
            ev.evidence_notes.append(f"slug_admin:{tok}")
    # Prefer full state names (Wisconsin) over ambiguous two-letter codes (in→IN)
    ev.admin1 = admin_from_fullname or admin_from_code

    # City: token immediately before state/country, if not a job-type word
    jobish = {
        "tenure",
        "track",
        "position",
        "postdoc",
        "phd",
        "faculty",
        "assistant",
        "professor",
        "lecturer",
        "course",
        "workshop",
        "conference",
        "lib",
        "reneco",
    }
    for i, tok in enumerate(tokens):
        if i in geo_idxs:
            continue
        low = tok.lower()
        if low in jobish or any(j in low for j in jobish):
            continue
        # Likely city if next token is geo
        if i + 1 < len(tokens) and (i + 1) in geo_idxs:
            if not ev.city and len(tok) > 2:
                ev.city = tok
                geo_idxs.add(i)
                ev.evidence_notes.append(f"slug_city:{tok}")

    # Institution: leading non-geo tokens joined until first geo/job token
    inst_parts: list[str] = []
    for i, tok in enumerate(tokens):
        if i in geo_idxs:
            break
        low = tok.lower()
        if low in jobish or any(j in normalize_name(tok).split() for j in jobish):
            break
        # Numeric count words often start the job-title section
        if low in {"two", "three", "four", "five", "one"}:
            break
        inst_parts.append(tok)
    if inst_parts:
        # Expand U → University; "Emory U" / leading U + Name → University of Name
        cleaned: list[str] = []
        i = 0
        while i < len(inst_parts):
            t = inst_parts[i]
            if t.upper() == "U" and i + 1 < len(inst_parts) and inst_parts[i + 1][:1].isupper():
                cleaned.append("University of")
                cleaned.append(inst_parts[i + 1])
                i += 2
                continue
            if t.upper() == "U" and cleaned:
                cleaned.append("University")
                i += 1
                continue
            cleaned.append(t)
            i += 1
        inst = " ".join(cleaned)
        inst = re.sub(r"\bU\b", "University", inst)
        if normalize_name(inst) not in WEAK_SLUG_INSTITUTIONS:
            ev.institution_candidates.append(inst)
            ev.evidence_notes.append(f"slug_institution:{inst}")
            # Also try without trailing fragments like "Two"
            simplified = re.sub(
                r"\b(University of [A-Za-z ]+?)(?:\s+University)?$",
                r"\1",
                inst,
            ).strip()
            if simplified and simplified != inst:
                ev.institution_candidates.append(simplified)
        else:
            ev.evidence_notes.append(f"slug_weak_institution:{inst}")

    # Known compact patterns: VU_Amsterdam, NHM_Copenhagen
    if len(tokens) >= 2 and not ev.city:
        if tokens[0].upper() in {"VU", "NHM", "UCL", "ETH", "MIT", "MPI"} and tokens[1][0].isupper():
            ev.city = tokens[1]
            ev.evidence_notes.append(f"slug_compact_city:{tokens[1]}")
            if tokens[0].upper() == "VU":
                ev.institution_candidates.insert(0, "Vrije Universiteit Amsterdam")
            elif tokens[0].upper() == "NHM":
                ev.institution_candidates.insert(0, f"Natural History Museum {tokens[1]}")

    # EmoryU / NameU trailing university markers inside institution candidates
    extra: list[str] = []
    for cand in list(ev.institution_candidates):
        if re.search(r"\bEmory\b", cand, re.I):
            extra.append("Emory University")
            extra.append("Oxford College of Emory University")
        if re.search(r"\b(Wayne State|NC State|Penn State)\b", cand, re.I):
            pass
    for e in extra:
        if e not in ev.institution_candidates:
            ev.institution_candidates.append(e)

    if ev.city or ev.admin1 or ev.country_code:
        ev.location_hint = ev.as_location_string()
    ev.fingerprint_parts = [
        f"slug:{normalize_name(slug)}",
        f"city:{normalize_name(ev.city or '')}",
        f"admin:{normalize_name(ev.admin1 or '')}",
        f"cc:{ev.country_code or ''}",
        f"inst:{normalize_name(ev.institution_candidates[0] if ev.institution_candidates else '')}",
    ]
    return ev


def _description_window(text: str, limit: int = 1800) -> str:
    t = fold_unicode(text or "")
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    # Prefer content after common headers
    return t[:limit]


def extract_institutions_from_description(
    text: str,
    *,
    lookup_normalized_name=None,
    limit_chars: int = 1800,
) -> list[dict[str, Any]]:
    """
    Find institution-like phrases in the description head.

    ``lookup_normalized_name(norm)`` if provided should return a truthy hit when
    the normalized phrase exists in ROR organization_names.
    """
    window = _description_window(text, limit_chars)
    if not window:
        return []

    # Normalize whitespace; keep sentence boundaries
    flat = normalize_whitespace(window.replace("\n", " "))
    # Tokenize on whitespace / light punctuation
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9'''\-]{0,40}", flat)
    if not tokens:
        return []

    lower_flat = flat.lower()
    cue_bonus = any(c in lower_flat for c in HIRING_CUES)

    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    # Longest phrases first (10 → 2 tokens)
    for width in range(min(10, len(tokens)), 1, -1):
        for i in range(0, len(tokens) - width + 1):
            chunk = tokens[i : i + width]
            joined = " ".join(chunk)
            norm = normalize_name(joined)
            if not norm or norm in seen:
                continue
            # Must include an institutional anchor word
            if not any(a in norm.split() for a in INSTITUTION_ANCHORS):
                continue
            # Skip generic phrases
            if norm in {
                "institute of biology",
                "center for life sciences",
                "centre for life sciences",
                "department of biology",
                "school of biology",
                "faculty of science",
            }:
                continue
            if lookup_normalized_name is not None:
                if not lookup_normalized_name(norm):
                    continue
            else:
                # Without a DB callback, only keep phrases near hiring cues / early text
                start = flat.lower().find(joined.lower())
                if start > 900 and not cue_bonus:
                    continue
            seen.add(norm)
            hits.append(
                {
                    "name": joined,
                    "normalized": norm,
                    "token_width": width,
                    "near_cue": cue_bonus,
                }
            )
            if len(hits) >= 12:
                return hits
    return hits


def extract_evoldir_evidence(
    *,
    source_slug: Optional[str] = None,
    description_raw: Optional[str] = None,
    institution: Optional[str] = None,
    location: Optional[str] = None,
    lookup_normalized_name=None,
) -> EvolDirEvidence:
    """Combine slug + description evidence for a single EvolDir job."""
    ev = parse_evoldir_slug(source_slug or "")

    # Merge existing structured location if richer
    loc = parse_location(location)
    if loc.get("is_remote"):
        ev.is_remote = True
    if loc.get("city") and not ev.city:
        ev.city = loc["city"]
    if loc.get("admin1") and not ev.admin1:
        ev.admin1 = loc["admin1"]
    if loc.get("country_code") and not ev.country_code:
        ev.country_code = loc["country_code"]

    # Description institutions
    for hit in extract_institutions_from_description(
        description_raw or "",
        lookup_normalized_name=lookup_normalized_name,
    ):
        name = hit["name"]
        if name not in ev.institution_candidates:
            ev.institution_candidates.append(name)
            ev.evidence_notes.append(f"desc_institution:{name}")

    # If original institution is weak, keep it last
    if institution and normalize_name(institution) not in WEAK_SLUG_INSTITUTIONS:
        if institution not in ev.institution_candidates:
            ev.institution_candidates.append(institution)

    ev.location_hint = ev.as_location_string() or location
    ev.fingerprint_parts = [
        f"slug:{normalize_name(source_slug or '')}",
        f"inst0:{normalize_name(ev.institution_candidates[0] if ev.institution_candidates else '')}",
        f"city:{normalize_name(ev.city or '')}",
        f"admin:{normalize_name(ev.admin1 or '')}",
        f"cc:{ev.country_code or ''}",
        f"desc_insts:{','.join(normalize_name(x) for x in ev.institution_candidates[:3])}",
    ]
    return ev


def evidence_fingerprint(ev: EvolDirEvidence) -> str:
    payload = "|".join(ev.fingerprint_parts)
    return normalize_name(payload)[:240]
