"""Phase 1 geographic correctness regressions (production reference DB)."""

from __future__ import annotations

import pytest

from jobboards.geo.evoldir_evidence import parse_evoldir_slug
from jobboards.geo.normalize import admin1_compatible, parse_location
from jobboards.geo.reference import default_reference_path
from jobboards.geo.resolve import resolve_place


@pytest.fixture(scope="module")
def prod_ref():
    path = default_reference_path()
    if not path.is_file():
        pytest.skip(f"Production reference DB missing: {path}")
    return path


def test_wilmington_delaware_not_north_carolina(prod_ref):
    res = resolve_place("Some Lab", "Wilmington, Delaware", reference_path=prod_ref)
    assert res.ok()
    assert (res.matched_region or "").upper() in {"DE", "DELAWARE"} or admin1_compatible(
        res.matched_region, "DE", "us"
    )


def test_wilmington_nc_stays_nc(prod_ref):
    res = resolve_place("Some Lab", "Wilmington, NC", reference_path=prod_ref)
    assert res.ok()
    assert admin1_compatible(res.matched_region, "NC", "us")


def test_nc_state_not_mansfield_ohio(prod_ref):
    res = resolve_place("NC State", "North Carolina", reference_path=prod_ref)
    assert res.ok() or res.resolution_status == "geographic_conflict"
    if res.ok():
        assert "raleigh" in (res.matched_city or "").lower() or "north carolina state" in (
            res.matched_name or ""
        ).lower()
        assert not admin1_compatible(res.matched_region, "OH", "us")


def test_ohio_state_resolves(prod_ref):
    res = resolve_place("Ohio State University", "Ohio", reference_path=prod_ref)
    assert res.ok()
    assert "columbus" in (res.matched_city or "").lower()


def test_penn_state_resolves(prod_ref):
    res = resolve_place("Penn State University", "Pennsylvania", reference_path=prod_ref)
    assert res.ok()


def test_remote_usa_is_remote():
    loc = parse_location("Remote, USA")
    assert loc["is_remote"] is True


def test_evoldir_slug_iff_wilmington():
    ev = parse_evoldir_slug("IFF.Wilmington.DE.USA")
    assert ev.city and "wilmington" in ev.city.lower()
    assert ev.country_code == "us"
    assert ev.admin1 and admin1_compatible(ev.admin1, "DE", "us")


def test_evoldir_slug_east_carolina():
    ev = parse_evoldir_slug("East_Carolina_U.NC_USA_Tenure-track_position")
    assert ev.country_code == "us"
    assert any("carolina" in (c or "").lower() for c in ev.institution_candidates) or ev.admin1
