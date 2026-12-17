"""Build a static site bundle for GitHub Pages."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jobboards.db import connect, init_db, job_date_bounds, job_stats, list_jobs
from jobboards.config import ci_skip_geocode, is_github_actions
from jobboards.dates import days_until, format_display
from jobboards.preview import can_preview, preview_target
from jobboards.source_links import (
    discussion_siblings_for_job,
    source_discussion_links,
)
from jobboards.geocode import (
    get_job_geo,
    get_place_map_status,
    import_geo_cache,
    list_map_jobs,
    map_coverage_summary,
    run_geocode_all,
    run_job_geocode_all,
)
from jobboards.geo.store import GeoPublishSnapshot
from jobboards.notes import parse_notes_thread
from jobboards.scrape.runner import ScrapeState, scrape_all
from jobboards.subjects import subject_term_counts
from jobboards.search_suggest import search_suggest_index
from jobboards.rss_feeds import write_feeds

ROOT = Path(__file__).resolve().parent.parent
# Legacy seed path (untrusted; import is a no-op). Prefer archived copy.
GEO_CACHE_SEED = ROOT / "data" / "legacy" / "geo-cache.json"
if not GEO_CACHE_SEED.is_file():
    GEO_CACHE_SEED = ROOT / "data" / "geo-cache.json"


def pages_base_path() -> str:
    if os.environ.get("GITHUB_ACTIONS"):
        repo = os.environ.get("GITHUB_REPOSITORY", "calcharp/EcoEvoJobSearcher")
        name = repo.split("/", 1)[-1]
        return f"/{name}/"
    return "./"


def enrich_export_job(
    job: dict[str, Any],
    include_detail: bool = False,
    source_rows_by_url: dict[str, list[dict[str, Any]]] | None = None,
    geo_snap: GeoPublishSnapshot | None = None,
) -> dict[str, Any]:
    job = dict(job)
    if job.get("source") == "evoldir":
        from jobboards.scrape.evoldir import humanize_institution, humanize_slug_phrase

        inst = job.get("institution") or ""
        subject = job.get("subject_area") or ""
        if inst and (" " not in inst or re.search(r"[a-z][A-Z]", inst)):
            job["institution"] = humanize_institution(inst)
        if subject and re.search(r"[a-z][A-Z]|_", subject):
            job["subject_area"] = humanize_slug_phrase(subject)

    job["posted_display"] = format_display(job.get("posted_at"), include_time=True)
    job["apply_display"] = format_display(job.get("apply_by"))
    job["updated_display"] = format_display(job.get("updated_at"), include_time=True)
    job["days_until"] = days_until(job.get("apply_by"))

    notes_raw = job.get("notes_raw") or ""
    thread_json = job.get("notes_thread_json")
    if thread_json:
        try:
            job["notes_thread"] = json.loads(thread_json)
        except json.JSONDecodeError:
            job["notes_thread"] = parse_notes_thread(notes_raw)
    else:
        job["notes_thread"] = parse_notes_thread(notes_raw)
    job["has_notes_thread"] = len(job["notes_thread"]) > 1

    if geo_snap is not None:
        geo = geo_snap.geo_for_job(job)
        job["map_status"] = geo_snap.map_status_for_job(job)
    else:
        geo = get_job_geo(job.get("institution", ""), job.get("location"))
        job["map_status"] = get_place_map_status(
            job.get("institution", ""), job.get("location")
        )
    if geo:
        job["map_geo"] = {
            "id": job["id"],
            "institution": job.get("institution"),
            "location": job.get("location"),
            "subject_area": job.get("subject_area"),
            "lat": geo["lat"],
            "lon": geo["lon"],
            "geo_precision": geo["geo_precision"],
        }

    if include_detail:
        _, open_url = preview_target(job)
        job["preview_open_url"] = open_url
        job["has_preview"] = can_preview(job)
        siblings = discussion_siblings_for_job(job, source_rows_by_url)
        job["discussion_links"] = source_discussion_links(siblings)
        if job["discussion_links"]:
            job["discussion_url"] = job["discussion_links"][0]["url"]
            job["discussion_label"] = job["discussion_links"][0]["label"]
        else:
            job["discussion_url"] = None
            job["discussion_label"] = None
    else:
        job.pop("description_raw", None)
        job.pop("notes_raw", None)
        job.pop("notes_thread_json", None)

    return job


def geocode_pending_loop(max_places: int | None = None) -> int:
    return run_geocode_all(max_total=max_places)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def copy_static_assets(out_dir: Path) -> None:
    src = ROOT / "static"
    dst = out_dir / "static"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def write_webmanifest(out_dir: Path, base_path: str) -> None:
    """Write site.webmanifest with project-relative icon URLs."""
    import json

    path = (base_path or "./").rstrip("/") + "/"
    if path == "/":
        path = "./"
    # Prefer relative paths that work under /EcoEvoJobSearcher/
    prefix = path if path not in ("./",) else "./"
    if prefix.startswith("http"):
        # Absolute origin should not appear in a portable manifest; fall back.
        prefix = "./"
    icons = [
        {
            "src": f"{prefix}static/img/icon-192.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": f"{prefix}static/img/icon-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": f"{prefix}static/img/icon-maskable-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ]
    manifest = {
        "name": "Eco & Evo Jobs",
        "short_name": "EcoEvo Jobs",
        "description": "Ecology and evolution academic job listings",
        "start_url": f"{prefix}index.html",
        "scope": prefix,
        "display": "standalone",
        "background_color": "#1B1B1C",
        "theme_color": "#1B1B1C",
        "icons": icons,
    }
    (out_dir / "site.webmanifest").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def render_site_pages(out_dir: Path, base_path: str, stats: dict[str, Any]) -> None:
  from jinja2 import Environment, FileSystemLoader, select_autoescape

  from jobboards.config import EVOLDIR_INDEX
  from jobboards.source_links import ecoevo_sheet_id

  sheet_id = ecoevo_sheet_id()
  ecoevo_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/htmlview"

  env = Environment(
      loader=FileSystemLoader(str(ROOT / "templates" / "static_site")),
      autoescape=select_autoescape(["html", "xml"]),
  )
  env.globals["base_path"] = base_path
  env.globals["stats"] = stats
  env.globals["source_urls"] = {
      "ecoevojobs": ecoevo_url,
      "evoldir": EVOLDIR_INDEX,
  }

  pages = {
      "index.html": env.get_template("index.html").render(active_page="index", stats=stats),
      "subjects.html": env.get_template("subjects.html").render(active_page="subjects", stats=stats),
      "job.html": env.get_template("job.html").render(active_page="job", stats=stats),
      "404.html": env.get_template("404.html").render(active_page="", stats=stats),
  }
  for name, html in pages.items():
      (out_dir / name).write_text(html, encoding="utf-8")
  write_webmanifest(out_dir, base_path)


def publish(
    out_dir: Path,
    *,
    base_path: str | None = None,
    scrape: bool = True,
    geocode_limit: int | None = None,
) -> dict[str, Any]:
    base_path = base_path if base_path is not None else pages_base_path()
    out_dir = out_dir.resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    init_db()
    t0 = time.monotonic()

    # Legacy data/geo-cache.json is untrusted and is no longer imported into
    # production (see jobboards.geocode.import_geo_cache). Coordinates come from
    # offline ROR/GeoNames resolutions already stored in jobs.db.
    if GEO_CACHE_SEED.is_file():
        skipped = import_geo_cache(GEO_CACHE_SEED)
        if skipped == 0:
            print(
                f"Skipping legacy seed import ({GEO_CACHE_SEED.name}); "
                "using offline geo_resolutions only"
            )

    scrape_warnings: list[str] = []
    if scrape:
        if is_github_actions():
            print("CI scrape mode: ecoevojobs + EvolDir")
        state = ScrapeState()
        started = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        state.update(phase="starting", message="Scraping sources…", started_at=started)
        scrape_all(state)
        scrape_warnings = list(state.warnings or [])
        if state.phase == "error" or job_stats().get("total", 0) == 0:
            raise RuntimeError(state.error or "Scrape failed with no jobs")
        print(f"Scrape finished in {time.monotonic() - t0:.1f}s")
    else:
        # Pages/preview may restore older snapshots; keep only active sources.
        with connect() as conn:
            conn.execute(
                "DELETE FROM jobs WHERE source NOT IN ('ecoevojobs', 'evoldir')"
            )

    if geocode_limit is None and ci_skip_geocode():
        geocode_limit = 0
    if geocode_limit != 0:
        geo_t0 = time.monotonic()
        geocode_pending_loop(geocode_limit)
        run_job_geocode_all(max_total=geocode_limit)
        print(f"Geocoded pending places/jobs in {time.monotonic() - geo_t0:.1f}s")
    elif is_github_actions():
        print("Skipping geocode on CI (offline resolutions already in jobs.db)")

    all_jobs = list_jobs(sort="posted_at", order="desc")
    from jobboards.db import source_rows_by_url

    siblings_map = source_rows_by_url()
    geo_snap = GeoPublishSnapshot.load()
    export_jobs = [
        enrich_export_job(
            job,
            include_detail=True,
            source_rows_by_url=siblings_map,
            geo_snap=geo_snap,
        )
        for job in all_jobs
    ]

    mapped = []
    missing = 0
    for job in export_jobs:
        geo = job.get("map_geo")
        if geo and geo.get("lat") is not None:
            mapped.append(
                {
                    "id": job["id"],
                    "institution": job.get("institution"),
                    "location": job.get("location"),
                    "subject_area": job.get("subject_area"),
                    "title": job.get("title"),
                    "lat": geo["lat"],
                    "lon": geo["lon"],
                    "geo_precision": geo.get("geo_precision"),
                    "posted_at": job.get("posted_at"),
                    "apply_by": job.get("apply_by"),
                    "source": job.get("source"),
                }
            )
        else:
            missing += 1
    geo_summary = geo_snap.coverage_summary(all_jobs)
    stats = job_stats()
    bounds = job_date_bounds()
    terms = subject_term_counts(min_count=2)
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    data_dir = out_dir / "data"
    write_json(data_dir / "meta.json", {
        "generated_at": generated_at,
        "last_fetched_at": stats.get("last_fetched_at"),
        "stats": stats,
        "map_summary": {
            "mapped": len(mapped),
            "missing": missing,
            "filtered_total": len(all_jobs),
            **geo_summary,
        },
        "scrape_warnings": scrape_warnings,
    })
    write_json(data_dir / "jobs.json", {"jobs": export_jobs, "stats": stats})
    jobs_dir = data_dir / "jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    for job in export_jobs:
        write_json(jobs_dir / f"{job['id']}.json", job)
    write_json(data_dir / "map-jobs.json", {
        "jobs": mapped,
        "mapped": len(mapped),
        "missing": missing,
        "filtered_total": len(all_jobs),
        "geo_summary": geo_summary,
    })
    write_json(data_dir / "date-bounds.json", bounds)
    write_json(data_dir / "subject-cloud.json", {
        "terms": terms,
        "total_jobs": stats.get("total", 0),
    })
    write_json(data_dir / "search-suggest.json", search_suggest_index(min_count=2))

    copy_static_assets(out_dir)
    render_site_pages(out_dir, base_path, stats)
    feed_counts = write_feeds(
        out_dir,
        export_jobs,
        base_path=base_path,
        built_at=stats.get("last_fetched_at") or generated_at,
    )
    print(f"Wrote RSS feeds: week={feed_counts['week']} all={feed_counts['all']}")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    print(f"Publish finished in {time.monotonic() - t0:.1f}s total")

    return {
        "out_dir": str(out_dir),
        "base_path": base_path,
        "jobs": len(export_jobs),
        "mapped": len(mapped),
        "generated_at": generated_at,
        "scrape_warnings": scrape_warnings,
    }
