"""Conservative offline fuzzy organization matching (no network)."""

from __future__ import annotations

import re
import sqlite3
from difflib import SequenceMatcher
from typing import Optional

from jobboards.geo.normalize import (
    admin1_compatible,
    distinctive_tokens,
    normalize_name,
)


def _token_overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / max(len(a), len(b))


def score_name_pair(query_norm: str, candidate_norm: str) -> tuple[float, float]:
    """Return (fuzzy_ratio, token_overlap) for two normalized names."""
    if not query_norm or not candidate_norm:
        return 0.0, 0.0
    ratio = SequenceMatcher(None, query_norm, candidate_norm).ratio()
    overlap = _token_overlap(
        set(distinctive_tokens(query_norm)),
        set(distinctive_tokens(candidate_norm)),
    )
    return ratio, overlap


def lookup_org_fuzzy_candidates(
    conn: sqlite3.Connection,
    query_normalized: str,
    *,
    country_code: Optional[str] = None,
    admin1: Optional[str] = None,
    limit: int = 40,
) -> list[sqlite3.Row]:
    """
    Retrieve a small shortlist of ROR orgs via distinctive-token LIKE, then rank.

    Skips ultra-short / acronym-only queries.
    """
    toks = distinctive_tokens(query_normalized)
    words = query_normalized.split()
    institutional_suffix = bool(
        words
        and words[-1]
        in {
            "university",
            "college",
            "institute",
            "school",
            "laboratory",
            "lab",
            "polytechnic",
            "conservatory",
            "academy",
        }
    )
    # "Auburn University" has one distinctive token; still allow fuzzy when the
    # query is clearly an institutional form with a long enough proper token.
    if len(query_normalized) < 10:
        return []
    if len(toks) < 1:
        return []
    if len(toks) < 2 and not (institutional_suffix and toks and len(toks[0]) >= 5):
        return []
    # Avoid fuzzy for pure acronym queries
    if len(toks) == 1 and len(toks[0]) <= 4:
        return []

    # Prefer longer distinctive tokens for the index probe
    probe = sorted(toks, key=len, reverse=True)[0]
    if len(probe) < 4:
        return []

    like = f"%{probe}%"
    if country_code:
        rows = conn.execute(
            """
            SELECT DISTINCT o.ror_id, o.canonical_name, o.status, n.normalized_name, n.name_type,
                   l.city, l.admin1, l.country_code, l.latitude, l.longitude, l.geonames_id
            FROM organization_names n
            JOIN organizations o ON o.ror_id = n.ror_id
            LEFT JOIN organization_locations l ON l.ror_id = o.ror_id
            WHERE n.normalized_name LIKE ?
              AND (l.country_code IS NULL OR l.country_code = ?)
              AND COALESCE(o.status, 'active') NOT IN ('withdrawn')
              AND (n.name_type IS NULL OR n.name_type NOT LIKE '%acronym%')
            LIMIT 200
            """,
            (like, country_code.lower()),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT DISTINCT o.ror_id, o.canonical_name, o.status, n.normalized_name, n.name_type,
                   l.city, l.admin1, l.country_code, l.latitude, l.longitude, l.geonames_id
            FROM organization_names n
            JOIN organizations o ON o.ror_id = n.ror_id
            LEFT JOIN organization_locations l ON l.ror_id = o.ror_id
            WHERE n.normalized_name LIKE ?
              AND COALESCE(o.status, 'active') NOT IN ('withdrawn')
              AND (n.name_type IS NULL OR n.name_type NOT LIKE '%acronym%')
            LIMIT 200
            """,
            (like,),
        ).fetchall()

    scored: list[tuple[float, float, sqlite3.Row]] = []
    q_toks = set(toks)
    for r in rows:
        cand = r["normalized_name"] or normalize_name(r["canonical_name"] or "")
        # Skip acronym-sized candidates
        if len(cand) <= 4:
            continue
        if admin1 and r["admin1"] and not admin1_compatible(admin1, r["admin1"], country_code):
            continue
        if country_code and r["country_code"] and r["country_code"].lower() != country_code.lower():
            continue
        ratio, overlap = score_name_pair(query_normalized, cand)
        c_toks = set(distinctive_tokens(cand))
        if not (q_toks & c_toks):
            continue
        # Combined score favors both string similarity and token overlap
        combined = 0.55 * ratio + 0.45 * overlap
        if combined < 0.72:
            continue
        if overlap < 0.4 and ratio < 0.88:
            continue
        scored.append((combined, overlap, r))

    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    # Deduplicate by ror_id keeping best
    seen: set[str] = set()
    out: list[sqlite3.Row] = []
    for combined, _overlap, row in scored:
        if row["ror_id"] in seen:
            continue
        seen.add(row["ror_id"])
        out.append(row)
        if len(out) >= limit:
            break
    return out


def fuzzy_winner_margin(
    conn: sqlite3.Connection,
    query_normalized: str,
    *,
    country_code: Optional[str] = None,
    admin1: Optional[str] = None,
) -> tuple[Optional[sqlite3.Row], float, float]:
    """
    Return (best_row, score, margin_over_runner_up).

    Requires a strong winner margin before callers accept the match.
    """
    cands = lookup_org_fuzzy_candidates(
        conn, query_normalized, country_code=country_code, admin1=admin1, limit=12
    )
    if not cands:
        return None, 0.0, 0.0

    # Re-score by canonical name as well
    ranked: list[tuple[float, sqlite3.Row]] = []
    for r in cands:
        ratio_n, overlap_n = score_name_pair(query_normalized, r["normalized_name"] or "")
        ratio_c, overlap_c = score_name_pair(
            query_normalized, normalize_name(r["canonical_name"] or "")
        )
        combined = max(
            0.55 * ratio_n + 0.45 * overlap_n,
            0.55 * ratio_c + 0.45 * overlap_c,
        )
        ranked.append((combined, r))
    ranked.sort(key=lambda t: t[0], reverse=True)
    best_score, best = ranked[0]
    runner = ranked[1][0] if len(ranked) > 1 else 0.0
    # If top two are different orgs with close scores, reject
    if len(ranked) > 1 and ranked[0][1]["ror_id"] != ranked[1][1]["ror_id"]:
        margin = best_score - runner
    else:
        # Same org duplicated — solid
        margin = 1.0
    return best, best_score, margin
