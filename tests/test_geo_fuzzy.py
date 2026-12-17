"""Conservative fuzzy ROR matching."""

from __future__ import annotations

import pytest

from jobboards.geo.fuzzy import score_name_pair
from jobboards.geo.reference import default_reference_path
from jobboards.geo.resolve import resolve_place


@pytest.fixture(scope="module")
def prod_ref():
    path = default_reference_path()
    if not path.is_file():
        pytest.skip(f"Production reference DB missing: {path}")
    return path


def test_score_name_pair_close_variants():
    ratio, overlap = score_name_pair(
        "florida international university",
        "florida intl university",
    )
    assert ratio > 0.7 or overlap > 0.5


def test_unc_charlotte_fuzzy_or_alias(prod_ref):
    res = resolve_place("UNC Charlotte", "North Carolina", reference_path=prod_ref)
    assert res.ok()
    assert "charlotte" in (res.matched_city or "").lower() or "north carolina" in (
        res.matched_name or ""
    ).lower()


def test_tennessee_tech_fuzzy(prod_ref):
    res = resolve_place("Tennessee Tech University", "Tennessee", reference_path=prod_ref)
    assert res.ok()
    assert "tennessee" in (res.matched_name or "").lower() or res.matched_region


def test_purdue_state_only_resolves_main_campus(prod_ref):
    res = resolve_place("Purdue University", "Indiana", reference_path=prod_ref)
    assert res.ok()
    assert "lafayette" in (res.matched_city or "").lower()


def test_slash_joint_employer_resolves(prod_ref):
    res = resolve_place("Auburn University / USFWS", "Alabama", reference_path=prod_ref)
    assert res.ok()
    assert "auburn" in (res.matched_city or "").lower()


def test_centre_college_not_skipped_as_generic(prod_ref):
    res = resolve_place("Centre College", "Kentucky", reference_path=prod_ref)
    assert res.ok()
    assert "danville" in (res.matched_city or "").lower()


def test_mercer_prefers_main_display_over_alias(prod_ref):
    res = resolve_place("Mercer University", "Georgia", reference_path=prod_ref)
    assert res.ok()
    assert "mercer" in (res.matched_name or "").lower()
    assert "health sciences" not in (res.matched_name or "").lower()
