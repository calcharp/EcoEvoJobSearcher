"""Regression tests for known geographic contamination bugs."""

from __future__ import annotations

from jobboards.geo.haversine import haversine_km
from jobboards.geo.resolve import resolve_place

SENCKENBERG = (50.117, 8.652)
RPI = (42.7302, -73.6784)
USF = (37.779, -122.451)


def test_wurzburg_not_senckenberg(fixture_ref_db):
    res = resolve_place(
        "Julius Maximilian University of Würzburg",
        "Germany",
        reference_path=fixture_ref_db,
    )
    assert res.ok()
    assert haversine_km(res.latitude, res.longitude, *SENCKENBERG) > 50
    assert res.matched_country == "de"
    assert "würzburg" in (res.matched_city or "").lower() or "wurzburg" in (
        res.matched_name or ""
    ).lower()


def test_geomar_not_senckenberg(fixture_ref_db):
    res = resolve_place(
        "GEOMAR Helmholtz Centre for Ocean Research Kiel",
        "Germany",
        reference_path=fixture_ref_db,
    )
    assert res.ok()
    assert haversine_km(res.latitude, res.longitude, *SENCKENBERG) > 50
    assert (res.matched_city or "").lower() == "kiel"


def test_cornell_not_rpi(fixture_ref_db):
    res = resolve_place("Cornell University", "New York", reference_path=fixture_ref_db)
    assert res.ok()
    assert haversine_km(res.latitude, res.longitude, *RPI) > 10
    assert "cornell" in (res.matched_name or "").lower()


def test_ucla_not_usf(fixture_ref_db):
    res = resolve_place("UCLA", "California", reference_path=fixture_ref_db)
    # Alias maps UCLA → University of California, Los Angeles via overrides
    assert res.ok()
    assert haversine_km(res.latitude, res.longitude, *USF) > 50


def test_unknown_california_unresolved(fixture_ref_db):
    res = resolve_place(
        "Unknown Research Collective XYZ",
        "California",
        reference_path=fixture_ref_db,
    )
    assert not res.ok()
    assert res.resolution_status in {
        "insufficient_information",
        "no_match",
        "ambiguous",
    }


def test_unknown_germany_unresolved(fixture_ref_db):
    res = resolve_place("Completely Unknown Institut", "Germany", reference_path=fixture_ref_db)
    assert not res.ok()


def test_unknown_seattle_city_precision(fixture_ref_db):
    res = resolve_place(
        "Unknown Org Seattle Branch",
        "Seattle, Washington",
        reference_path=fixture_ref_db,
    )
    assert res.ok()
    assert res.precision == "city"
    assert res.resolution_method == "geonames_city"
    assert abs(res.latitude - 47.6062) < 0.1


def test_bare_job_token_not_french_town(fixture_ref_db):
    res = resolve_place("Job", "France", reference_path=fixture_ref_db)
    assert not res.ok()


def test_lundu_alias(fixture_ref_db):
    res = resolve_place("LundU", "Sweden", reference_path=fixture_ref_db)
    assert res.ok()
    assert "lund" in (res.matched_name or "").lower() or res.manually_verified


def test_columbiau_alias(fixture_ref_db):
    res = resolve_place("ColumbiaU", "", reference_path=fixture_ref_db)
    assert res.ok()
    assert "columbia" in (res.matched_name or "").lower()


def test_cambridge_ambiguous_without_context(fixture_ref_db):
    res = resolve_place("Some Lab", "Cambridge", reference_path=fixture_ref_db)
    assert not res.ok()
    assert res.resolution_status == "ambiguous"


def test_remote_unresolved(fixture_ref_db):
    res = resolve_place("Acme Research", "Remote", reference_path=fixture_ref_db)
    assert not res.ok()
    assert res.resolution_status == "remote"


def test_mojibake_wurzburg(fixture_ref_db):
    res = resolve_place(
        "Julius Maximilian University of WÃ¼rzburg",
        "Germany",
        reference_path=fixture_ref_db,
    )
    assert res.ok()
    assert haversine_km(res.latitude, res.longitude, *SENCKENBERG) > 50
