"""Store, override, and production-policy regression tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobboards.geocode import (
    _cached_location_fallback,
    import_geo_cache,
    repair_geo_cache_location_fallbacks,
)
from jobboards.geo.normalize import normalize_name, resolution_input_key
from jobboards.geo.resolve import resolve_place


ROOT = Path(__file__).resolve().parent.parent


def test_formatting_variants_share_resolution_key():
    a = resolution_input_key("University of California, Los Angeles", "California")
    b = resolution_input_key("University of California Los Angeles", "California")
    assert a == b


def test_distinct_uc_campuses_have_distinct_keys():
    berk = resolution_input_key("University of California, Berkeley", "California")
    davis = resolution_input_key("University of California, Davis", "California")
    assert berk != davis


def test_manual_lund_override_campus_precision(fixture_ref_db):
    res = resolve_place("LundU", "Sweden", reference_path=fixture_ref_db)
    assert res.ok()
    assert res.manually_verified == 1
    assert res.precision == "campus"
    assert res.resolution_method == "manual"


def test_legacy_seed_import_is_noop(tmp_path):
    seed = tmp_path / "geo-cache.json"
    seed.write_text(
        '{"version":1,"entries":[{"place_key":"x","institution":"X","lat":1,"lon":2}]}',
        encoding="utf-8",
    )
    assert import_geo_cache(seed) == 0
    assert import_geo_cache(ROOT / "data" / "legacy" / "geo-cache.json") == 0


def test_contamination_apis_removed():
    with pytest.raises(RuntimeError):
        _cached_location_fallback("Germany")
    with pytest.raises(RuntimeError):
        repair_geo_cache_location_fallbacks()


def test_mojibake_normalize_sao():
    assert "sao" in normalize_name("SÃ£o Paulo") or "são" in normalize_name("São Paulo")
    assert normalize_name("SÃ£o Paulo") == normalize_name("São Paulo")


def test_uc_berkeley_vs_ucla_distinct(fixture_ref_db):
    # Fixture only has UCLA; Berkeley should not inherit UCLA coords via California
    res = resolve_place(
        "University of California, Berkeley",
        "California",
        reference_path=fixture_ref_db,
    )
    assert not res.ok() or "los angeles" not in (res.matched_city or "").lower()
