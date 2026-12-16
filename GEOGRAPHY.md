# Geographic resolution (offline)

EcoEvo Job Searcher resolves job coordinates **offline** from:

1. **Manual overrides** — `data/geo-overrides.json`
2. **Research Organization Registry (ROR)** — local index in `geo-reference.sqlite`
3. **GeoNames** (`cities5000`) — city fallback when institution match fails

Production builds must **not** call Photon, Nominatim, or other public geocoders.

## Precision

| Value | Meaning |
|-------|---------|
| `campus` | Manually verified campus / site coordinates |
| `city` | ROR locality or GeoNames city centroid |
| `unknown` | No publishable coordinates |

Institutional match confidence and coordinate precision are separate. A perfect ROR match still publishes as **city** unless a manual campus override exists.

## Local commands

```bash
# Build / refresh the offline reference DB (downloads ROR + GeoNames; rare)
python scripts/build_geo_reference.py

# Resolve pending places into jobs.db
python scripts/geocode.py

# Re-try unresolved after a reference or algorithm change
python scripts/geocode.py --retry-unresolved

# Force rebuild all resolutions
python scripts/geocode.py --rebuild

# Benchmark vs legacy cache
python scripts/benchmark_geography.py

# Scrape + geocode (data refresh)
python scripts/update_jobs.py

# Frontend-only static build (no scrape / no geocode)
python scripts/publish_static.py --out _site --no-scrape --skip-geocode

# Pull a validated jobs.db for local UI work (requires gh + published release)
python scripts/download_jobs_snapshot.py

python -m pytest
```

Set `JOBBOARDS_GEO_REFERENCE` to point at a reference SQLite file if it is not in the app data directory.

## Manual corrections

Edit `data/geo-overrides.json`:

- **aliases** — map short institution strings to canonical names (e.g. `LundU` → `Lund University`)
- **overrides** — verified lat/lon (optionally scoped by country/city); always win over automation
- **exclusions** — force unresolved (e.g. bare `Job`, remote-only locations)

Keep this file small. Do not recreate a giant hand-maintained geo cache.

## Legacy cache

`data/legacy/geo-cache.json` is an **untrusted** historical dump kept only for local benchmarks and diagnostics. `import_geo_cache()` is a no-op so it cannot overwrite validated resolutions. Do not recommit a root-level `data/geo-cache.json`.

## Attribution

- [ROR](https://ror.org/) — Research Organization Registry (CC0)
- [GeoNames](https://www.geonames.org/) — geographic names (CC BY 4.0); attribute GeoNames on the site and in docs

## GitHub Actions

| Workflow | Role |
|----------|------|
| `update-geo-reference.yml` | Monthly / manual: build + release `geo-reference.sqlite` |
| `update-jobs.yml` | Every 4h: scrape, offline geocode, release `jobs.db` snapshot, trigger Pages |
| `pages.yml` | Static assemble + deploy only (`--no-scrape --skip-geocode`) |

CSS/JS/template changes deploy without scraping or rebuilding geographic references.
