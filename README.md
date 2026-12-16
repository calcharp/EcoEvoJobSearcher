# EcoEvo Job Searcher

A job board for ecology and evolution positions, combining listings from **[ecoevojobs](https://ecoevojobs.net/)** and **[EvolDir](https://www.evoldir.net/brian/Jobs.html)**.

**https://calcharp.github.io/EcoEvoJobSearcher/**

Filter by phrase, source, map area, and dates; sort and export results; subscribe to RSS for new or all open jobs. Listings refresh automatically every few hours.

Job map coordinates are resolved **offline** from [ROR](https://ror.org/) and [GeoNames](https://www.geonames.org/) (see [GEOGRAPHY.md](GEOGRAPHY.md)). Frontend-only deploys use `python scripts/publish_static.py --out _site --no-scrape --skip-geocode`.

Released under the [MIT License](LICENSE).
