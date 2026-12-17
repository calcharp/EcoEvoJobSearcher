#!/usr/bin/env python3
"""Export jobs lacking publishable coordinates for geo-improvement handoffs."""

from __future__ import annotations

import html
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path.home() / "AppData/Local/JobBoards/jobs.db"
OUT = ROOT / "data" / "geo-reports"


def main() -> int:
    if not DB.is_file():
        raise SystemExit(f"Missing {DB}; run scripts/download_jobs_snapshot.py first")

    OUT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    res_by_key = {r["resolution_key"]: dict(r) for r in conn.execute("SELECT * FROM geo_resolutions")}
    link_by_place = {
        (r["institution"] or "", r["location"] or ""): r["resolution_key"]
        for r in conn.execute("SELECT * FROM geo_place_links")
    }
    res_by_inst_loc = {
        (r["institution_original"] or "", r["location_original"] or ""): r
        for r in res_by_key.values()
    }

    jobs = conn.execute(
        """
        SELECT id, source, title, subject_area, institution, location,
               posted_at, apply_by, updated_at, urls_json
        FROM jobs
        ORDER BY institution COLLATE NOCASE, location COLLATE NOCASE, posted_at DESC
        """
    ).fetchall()

    def get_res(inst: str, loc: str):
        key = link_by_place.get((inst or "", loc or ""))
        if key and key in res_by_key:
            return res_by_key[key]
        return res_by_inst_loc.get((inst or "", loc or ""))

    unmapped = []
    status_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    place_jobs: dict[tuple[str, str], list] = defaultdict(list)

    for j in jobs:
        inst = j["institution"] or ""
        loc = j["location"] or ""
        if not inst.strip():
            entry = {
                "id": j["id"],
                "source": j["source"],
                "title": j["title"] or "",
                "subject_area": j["subject_area"] or "",
                "institution": inst,
                "location": loc,
                "posted_at": j["posted_at"],
                "resolution_status": "no_institution",
                "diagnostic_reason": "Missing institution",
                "resolution_method": None,
                "institution_normalized": None,
                "location_normalized": None,
                "resolution_key": None,
            }
            unmapped.append(entry)
            status_counts["no_institution"] += 1
            reason_counts["Missing institution"] += 1
            place_jobs[("(no institution)", loc)].append(entry)
            continue

        res = get_res(inst, loc)
        if res and res.get("latitude") is not None and res.get("longitude") is not None:
            continue

        status = (res or {}).get("resolution_status") or "pending"
        reason = (res or {}).get("diagnostic_reason") or (
            "No resolution row yet" if not res else ""
        )
        entry = {
            "id": j["id"],
            "source": j["source"],
            "title": j["title"] or "",
            "subject_area": j["subject_area"] or "",
            "institution": inst,
            "location": loc,
            "posted_at": j["posted_at"],
            "resolution_status": status,
            "diagnostic_reason": reason,
            "resolution_method": (res or {}).get("resolution_method"),
            "institution_normalized": (res or {}).get("institution_normalized"),
            "location_normalized": (res or {}).get("location_normalized"),
            "resolution_key": (res or {}).get("resolution_key"),
        }
        unmapped.append(entry)
        status_counts[status] += 1
        reason_counts[reason or "(blank)"] += 1
        place_jobs[(inst, loc)].append(entry)

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    places_sorted = sorted(
        place_jobs.items(),
        key=lambda kv: (-len(kv[1]), kv[0][0].lower(), kv[0][1].lower()),
    )

    lines: list[str] = []
    lines.append(f"# Unmapped jobs handoff ({now})")
    lines.append("")
    lines.append(
        f"Source: `jobs-snapshot-latest` → local `jobs.db` ({len(jobs)} jobs total)."
    )
    lines.append(
        f"**{len(unmapped)} jobs** lack publishable coordinates across "
        f"**{len(place_jobs)}** distinct institution+location places."
    )
    lines.append("")
    lines.append("## Counts by resolution_status")
    lines.append("")
    for s, c in status_counts.most_common():
        lines.append(f"- `{s}`: {c}")
    lines.append("")
    lines.append("## Counts by diagnostic_reason")
    lines.append("")
    for r, c in reason_counts.most_common():
        lines.append(f"- {c}: {r}")
    lines.append("")
    lines.append("## Current geographic system (for improvement)")
    lines.append("")
    lines.append(
        "Repo: calcharp/EcoEvoJobSearcher. Canonical docs: `GEOGRAPHY.md`, "
        "`GEO_MIGRATION_REPORT.md`."
    )
    lines.append("")
    lines.append(
        "### Architecture (offline only — no Nominatim/Photon in production)"
    )
    lines.append("")
    lines.append(
        "1. **Manual overrides** — `data/geo-overrides.json` "
        "(`aliases`, `overrides` with lat/lon, `exclusions`). Always win; keep small."
    )
    lines.append(
        "2. **ROR** — Research Organization Registry indexed in `geo-reference.sqlite` "
        "(exact/alias name match → city-precision coords unless campus override)."
    )
    lines.append(
        "3. **GeoNames cities5000** — city fallback only when an explicit city is "
        "present; never country/state alone."
    )
    lines.append("")
    lines.append(
        "Resolver: `jobboards/geo/resolve.py` (`geo-resolver-v1`). "
        "Persist: `geo_resolutions` + `geo_place_links` in `jobs.db`. "
        "Entry: `jobboards/geocode.py` / `scripts/geocode.py`."
    )
    lines.append("")
    lines.append("### Resolution pipeline order")
    lines.append("")
    lines.append("1. Apply institution alias from overrides.")
    lines.append(
        "2. Parse location (`jobboards/geo/normalize.py`: city/admin/country, "
        "remote, too_coarse)."
    )
    lines.append("3. Exclusions → `insufficient_information` / remote.")
    lines.append("4. Remote location → `remote` (no pin).")
    lines.append(
        "5. Manual override match → `campus` (or configured) precision, "
        "`manually_verified`."
    )
    lines.append(
        "6. ROR exact/alias name match; disambiguate by country/city; "
        "multi-campus without hint → `ambiguous`; country conflict → "
        "`geographic_conflict`. ROR hits publish as **city** precision."
    )
    lines.append(
        "7. If location is country/region only (`too_coarse`) → "
        "`insufficient_information`."
    )
    lines.append(
        "8. Else if explicit city → GeoNames lookup; ambiguous cities → `ambiguous`."
    )
    lines.append("9. Else → `no_match`.")
    lines.append("")
    lines.append("### Precision")
    lines.append("")
    lines.append("- `campus` — verified override only")
    lines.append("- `city` — ROR locality or GeoNames city centroid")
    lines.append("- `unknown` / null coords — not published on map")
    lines.append("")
    lines.append("### How to iterate locally")
    lines.append("")
    lines.append("```bash")
    lines.append("python scripts/download_jobs_snapshot.py")
    lines.append("python scripts/geocode.py --retry-unresolved")
    lines.append("python scripts/geocode.py --rebuild   # force all")
    lines.append("# edit data/geo-overrides.json then retry")
    lines.append("python scripts/benchmark_geography.py")
    lines.append("```")
    lines.append("")
    lines.append(
        "CI: `update-jobs.yml` scrapes + offline geocode every 4h; "
        "`pages.yml` is `--no-scrape --skip-geocode` only; "
        "`update-geo-reference.yml` rebuilds ROR+GeoNames monthly."
    )
    lines.append("")
    lines.append("### Known failure modes in this dump")
    lines.append("")
    lines.append(
        "- Many US state-only locations (e.g. \"Pennsylvania\") are intentionally "
        "rejected as too coarse."
    )
    lines.append(
        "- Acronyms / department-heavy institution strings often miss ROR (`no_match`)."
    )
    lines.append("- Multi-campus orgs without city hints → `ambiguous`.")
    lines.append(
        "- Country mismatch between job location and ROR record → "
        "`geographic_conflict`."
    )
    lines.append("- Generic tokens excluded (e.g. institution \"Job\").")
    lines.append("")
    lines.append("### Suggested improvement levers")
    lines.append("")
    lines.append(
        "- Better institution normalization / department stripping / acronym "
        "expansion beyond the tiny alias list."
    )
    lines.append(
        "- Safer state→city inference only when ROR uniquely identifies a campus "
        "in that state."
    )
    lines.append(
        "- Fuzzy ROR matching with high confidence margins (currently exact/alias "
        "normalized names)."
    )
    lines.append(
        "- More curated `overrides`/`aliases` for high-frequency misses."
    )
    lines.append(
        "- Do **not** reinstate live public geocoders for routine CI "
        "(policy in GEOGRAPHY.md)."
    )
    lines.append("")
    lines.append(
        "## Distinct unmapped places "
        "(institution | location | status | reason | job_count)"
    )
    lines.append("")
    lines.append("| institution | location | status | reason | jobs |")
    lines.append("|---|---|---|---|---:|")
    for (inst, loc), js in places_sorted:
        st = js[0]["resolution_status"]
        reason = (js[0]["diagnostic_reason"] or "").replace("|", "\\|").replace("\n", " ")
        inst_s = (inst or "").replace("|", "\\|")
        loc_s = (loc or "").replace("|", "\\|")
        lines.append(f"| {inst_s} | {loc_s} | `{st}` | {reason} | {len(js)} |")

    lines.append("")
    lines.append("## Per-job listing")
    lines.append("")
    for e in unmapped:
        title = e["subject_area"] or e["title"] or "(untitled)"
        lines.append(f"- **{title}**")
        lines.append(f"  - id: `{e['id']}`")
        lines.append(f"  - source: {e['source']}")
        lines.append(f"  - institution: {e['institution'] or '(none)'}")
        lines.append(f"  - location: {e['location'] or '(none)'}")
        lines.append(
            f"  - status: `{e['resolution_status']}` — {e['diagnostic_reason'] or ''}"
        )
        if e.get("resolution_key"):
            lines.append(f"  - resolution_key: `{e['resolution_key']}`")
        if e.get("posted_at"):
            lines.append(f"  - posted: {e['posted_at']}")
        lines.append("")

    md_path = OUT / "unmapped-jobs-handoff.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")

    rss: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<rss version=\"2.0\"><channel>",
        "<title>EcoEvo unmapped jobs</title>",
        "<description>Jobs lacking publishable geographic coordinates</description>",
        f"<lastBuildDate>{html.escape(now)}</lastBuildDate>",
    ]
    for e in unmapped:
        title = e["subject_area"] or e["title"] or "(untitled)"
        desc = (
            f"institution={e['institution'] or ''}; location={e['location'] or ''}; "
            f"status={e['resolution_status']}; reason={e['diagnostic_reason'] or ''}"
        )
        rss.append("<item>")
        rss.append(f"<title>{html.escape(title)}</title>")
        rss.append(f'<guid isPermaLink="false">{html.escape(e["id"])}</guid>')
        rss.append(f"<category>{html.escape(e['source'] or '')}</category>")
        rss.append(f"<description>{html.escape(desc)}</description>")
        if e.get("posted_at"):
            rss.append(f"<pubDate>{html.escape(str(e['posted_at']))}</pubDate>")
        rss.append("</item>")
    rss.append("</channel></rss>")
    rss_path = OUT / "unmapped-jobs.rss.xml"
    rss_path.write_text("\n".join(rss), encoding="utf-8")

    tsv_path = OUT / "unmapped-places.tsv"
    with tsv_path.open("w", encoding="utf-8") as f:
        f.write(
            "institution\tlocation\tresolution_status\tdiagnostic_reason\t"
            "job_count\tresolution_key\tinstitution_normalized\tlocation_normalized\n"
        )
        for (inst, loc), js in places_sorted:
            e = js[0]

            def clean(x: object) -> str:
                return str(x or "").replace("\t", " ").replace("\n", " ")

            f.write(
                "\t".join(
                    [
                        clean(inst),
                        clean(loc),
                        clean(e["resolution_status"]),
                        clean(e["diagnostic_reason"]),
                        str(len(js)),
                        clean(e.get("resolution_key")),
                        clean(e.get("institution_normalized")),
                        clean(e.get("location_normalized")),
                    ]
                )
                + "\n"
            )

    print(f"total_jobs={len(jobs)} unmapped_jobs={len(unmapped)} places={len(place_jobs)}")
    print(f"status={dict(status_counts)}")
    print(f"wrote {md_path}")
    print(f"wrote {rss_path}")
    print(f"wrote {tsv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
