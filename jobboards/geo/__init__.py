"""Offline geographic resolution (ROR + GeoNames + manual overrides)."""

from jobboards.geo.resolve import resolve_place, ResolverVersion
from jobboards.geo.store import init_resolution_schema, get_job_geo, list_map_jobs

__all__ = [
    "resolve_place",
    "ResolverVersion",
    "init_resolution_schema",
    "get_job_geo",
    "list_map_jobs",
]
