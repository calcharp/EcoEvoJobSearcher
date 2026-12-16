# Geographic & deployment redesign — local report

**Status:** Implemented locally. **Not pushed, not deployed, and GitHub Actions workflows have not been executed on GitHub.** Verify before authorizing any push or release.

## 1. Architectural summary

| Area | Before | After |
|------|--------|-------|
| Geocoding | Photon / Nominatim + location fallbacks | Offline ROR + GeoNames + `geo-overrides.json` |
| Cache | Contaminated `geo-cache` / seed import | `geo_resolutions` + `geo_place_links` in `jobs.db` |
| Precision | Mixed / misleading | Explicit `campus` / `city` / `unknown` + provenance |
| CI Pages | Scrape + geocode every deploy | Static assemble only (`--no-scrape --skip-geocode`) |
| Reference data | N/A (live APIs) | `geo-reference.sqlite` via monthly workflow + Release asset |
| Job durability | Actions cache only | Cache + `jobs-snapshot-latest` Release |

## 2. Files added / modified / removed

### Added
- `jobboards/geo/` — normalize, reference, resolve, store, overrides, haversine
- `data/geo-overrides.json`, `data/legacy/geo-cache.json`
- `scripts/build_geo_reference.py`, `update_jobs.py`, `benchmark_geography.py`, `download_jobs_snapshot.py`
- `.github/workflows/update-geo-reference.yml`, `update-jobs.yml` (rewritten)
- `tests/test_geo_*.py`, `tests/fixtures/geo/*`
- `GEOGRAPHY.md`, `GEO_MIGRATION_REPORT.md`

### Modified
- `jobboards/geocode.py` — offline facade; seed import no-op; contamination APIs raise
- `jobboards/static_publish.py` — no legacy seed import; honest CI skip message
- `.github/workflows/pages.yml` — frontend / publish-only path
- `static/js/app.js`, `job-map.js` — coverage copy + city precision popup label
- `templates/static_site/base.html`, `static/css/style.css` — GeoNames/ROR credit
- `requirements.txt` — `pytest`
- `README.md`, `.gitignore`

### Removed (behavior)
- `_cached_location_fallback` / `repair_geo_cache_location_fallbacks` (raise if called)
- Production Photon/Nominatim path
- Unconditional `import_geo_cache` overwrites

## 3. New dependencies

| Package | Why |
|---------|-----|
| `pytest` | Regression tests |

RapidFuzz was **not** added: fuzzy matching stays opt-in/diagnostic until a reviewed benchmark justifies auto-publish. stdlib `sqlite3` only for the reference DB.

## 4–7. Reference datasets / sizes

| Dataset | Version / notes |
|---------|-----------------|
| ROR | Zenodo concept DOI [10.5281/zenodo.6347574](https://doi.org/10.5281/zenodo.6347574) (latest dump at build time) |
| GeoNames | `cities5000.zip` + admin1 codes |

**Measured locally (2026-12-16):**

| Item | Value |
|------|-------|
| ROR | v2.17 (Zenodo dump 2026-12-14) |
| GeoNames | cities5000 |
| Organizations | 153,858 |
| Cities | 70,244 |
| Raw `geo-reference.sqlite` | **116.85 MB** |
| Compressed `.tar.gz` | **49.6 MB** |
| Reference build wall time | ~**90 s** (download + import on this machine) |

## 8–11. Coverage / accuracy / benchmarks

Fixture regression suite covers known contamination cases (Würzburg/GEOMAR ≠ Senckenberg, Cornell ≠ RPI, UCLA ≠ USF, California/Germany-only unresolved, Seattle city pin, Job/France, Cambridge ambiguity, Remote, mojibake, LundU/ColumbiaU aliases).

**Local resolution on current `jobs.db` (1,258 distinct place keys):**

| Method / status | Count |
|-----------------|------:|
| `ror_exact` | 845 |
| `ror_alias` | 25 |
| `geonames_city` | 86 |
| `manual` | 3 |
| unresolved / no coords | 324 |
| **with coordinates** | **934** |

**Job-weighted published coverage** (`publish_static --no-scrape --skip-geocode`):

- **1,987 of 2,474** listings mapped (5 campus / 1,982 city precision)
- 487 unmapped

Full Haversine disagreement vs legacy cache: run `python scripts/benchmark_geography.py` (reference already built).

## 12. Automated tests

```text
27 passed (tests/test_geo_*.py) against fixtures, no network
```

## 13–15. Timings / Actions overhead

| Metric | Measured locally |
|--------|------------------|
| Fixture resolution | Sub-second in pytest |
| Full offline resolve (~1.3k places, `--rebuild`) | **~76 s** |
| Static build (`--no-scrape --skip-geocode`) | **~203 s** |
| GitHub Actions wall time | **Not run on GitHub** |

## 16. Workflows

| Workflow | Triggers | Responsibility |
|----------|----------|----------------|
| `update-geo-reference.yml` | Monthly, manual, reference-code paths | Build DB → artifact + `geo-reference-latest` release |
| `update-jobs.yml` | Every 4h, manual, scrape/geo paths | Scrape + offline geocode → `jobs-snapshot-latest` → trigger Pages |
| `pages.yml` | Frontend paths, manual, `workflow_call` / dispatch | Restore snapshot → `--no-scrape --skip-geocode` → Pages |

## 17. Durable storage / recovery

1. Prefer Actions cache for `jobs.db` and `data/geo-raw`.
2. On cache miss, download `jobs-snapshot-latest` / `geo-reference-latest` Release assets.
3. Failed reference builds leave the previous release untouched (`--clobber` only after a successful build).
4. Do not commit generated SQLite files to `main`.

## 18. Local development

See [GEOGRAPHY.md](./GEOGRAPHY.md). For CSS-only work: restore/copy `jobs.db`, then publish with `--no-scrape --skip-geocode`.

## 19. Manual corrections

Edit `data/geo-overrides.json` (`aliases`, `overrides`, `exclusions`). Re-run `python scripts/geocode.py --retry-unresolved` or `--rebuild` for affected keys.

## 20. Remaining limitations

- Full ROR import + production coverage not yet measured on this machine.
- Fuzzy matching not auto-publishing.
- Meaningful change detection / skip-identical-Pages upload is only partially addressed (Pages always deploys when triggered; job workflow always publishes snapshot).
- Root `data/geo-cache.json` removed from the tree and git history; production never imported it. `data/legacy/geo-cache.json` remains for optional local benchmarks only.
- Release permissions / `gh release` from `GITHUB_TOKEN` should be verified on first Actions run.
- Concurrent workflow locking is best-effort via `concurrency` groups.

## Comparison table (original vs redesigned)

| Concern | Original | Redesigned |
|---------|----------|------------|
| API geocoding in routine CI | Yes | No |
| Location-string coordinate sharing | Yes (bug) | Removed |
| First Photon hit accepted | Yes | N/A |
| Seed can overwrite newer geo | Yes | No-op import |
| Frontend change triggers scrape | Yes | No |
| Reference rebuild frequency | Continuous APIs | Monthly / manual |
| Paid infra | None | None |
| Static production site | Yes | Yes |
