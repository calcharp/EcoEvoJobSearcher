"""Regression: alias resolution keys and finite geocode loops."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from jobboards.db import connect, init_db
from jobboards.geocode import (
    get_pending_places,
    run_geocode_all,
    run_geocode_retry_all,
)
from jobboards.geo.normalize import resolution_input_key
from jobboards.geo.overrides import apply_alias, load_overrides
from jobboards.geo.resolve import resolve_place
from jobboards.geo.store import get_resolution, resolve_and_store


ALIASES = {
    "LundU": ("Sweden", "Lund University"),
    "ColumbiaU": ("", "Columbia University"),
    "UCLA": ("California", "University of California, Los Angeles"),
    "UIowa": ("Iowa", "University of Iowa"),
}


@pytest.fixture()
def jobs_db(tmp_path, monkeypatch, fixture_ref_db):
    db = tmp_path / "jobs.db"
    import jobboards.db as dbmod
    from jobboards.geo import reference as refmod

    monkeypatch.setattr(dbmod, "db_path", lambda: db)
    monkeypatch.setattr(refmod, "default_reference_path", lambda: fixture_ref_db)
    monkeypatch.setenv("JOBBOARDS_GEO_REFERENCE", str(fixture_ref_db))
    init_db()
    return db, fixture_ref_db


def _insert_job(institution: str, location: str, job_id: str = "j1") -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO jobs(
                id, source, title, institution, location, url, scraped_at
            ) VALUES (?, 'test', 'T', ?, ?, 'http://example.test', '2026-01-01T00:00:00+00:00')
            """,
            (job_id, institution, location),
        )


def test_alias_resolution_key_matches_original_input(fixture_ref_db):
    for raw, (loc, expanded) in ALIASES.items():
        assert apply_alias(raw, load_overrides()) == expanded
        queue_key = resolution_input_key(raw, loc or None)
        res = resolve_place(raw, loc or None, reference_path=fixture_ref_db)
        assert res.resolution_key == queue_key, (raw, res.resolution_key, queue_key)
        assert res.ok(), (raw, res.resolution_status, res.diagnostic_reason)


def test_lundu_stores_under_original_key_and_leaves_no_pending(jobs_db):
    _db, ref = jobs_db
    _insert_job("LundU", "Sweden")
    key = resolution_input_key("LundU", "Sweden")
    assert key == "v2:lundu|se"

    pending = get_pending_places()
    assert any(p[1] == "LundU" for p in pending)

    res = resolve_and_store("LundU", "Sweden", reference_path=ref)
    assert res.ok()
    assert res.resolution_key == key
    assert get_resolution(key) is not None
    assert get_resolution(resolution_input_key("Lund University", "Sweden")) is None or (
        resolution_input_key("Lund University", "Sweden") == key
    )

    pending_after = get_pending_places()
    assert not any(p[1] == "LundU" for p in pending_after)

    n = run_geocode_all()
    assert n == 0


def test_all_aliases_finite_and_idempotent(jobs_db):
    _db, ref = jobs_db
    for i, (raw, (loc, _exp)) in enumerate(ALIASES.items()):
        _insert_job(raw, loc, job_id=f"alias-{i}")

    first = run_geocode_all()
    assert first == len(ALIASES)
    second = run_geocode_all()
    assert second == 0
    assert get_pending_places() == []


def test_max_total_zero_processes_nothing(jobs_db):
    _insert_job("Cornell University", "New York")
    assert run_geocode_all(max_total=0) == 0
    assert get_pending_places()


def test_persistent_failure_terminates(jobs_db):
    _db, ref = jobs_db
    _insert_job("Completely Unknown Institut XYZ", "Germany")
    n = run_geocode_all()
    assert n == 1
    assert run_geocode_all() == 0
    # Still unresolved, but not pending (terminal status)
    pending = get_pending_places()
    assert not any("Unknown Institut" in p[1] for p in pending)


def test_missing_reference_transient_still_finite(jobs_db, tmp_path, monkeypatch):
    _db, _ref = jobs_db
    missing = tmp_path / "missing-ref.sqlite"
    monkeypatch.setenv("JOBBOARDS_GEO_REFERENCE", str(missing))
    from jobboards.geo import reference as refmod

    monkeypatch.setattr(refmod, "default_reference_path", lambda: missing)
    _insert_job("Cornell University", "New York", job_id="miss1")
    # One finite pass stores transient_error under original key; second pass
    # still sees it as pending (transient), but process-once snapshot must end.
    # get_pending_places treats transient as pending — so run_geocode_all would
    # pick it again on a LATER invocation. Within one invocation, snapshot is once.
    n1 = run_geocode_all()
    assert n1 == 1
    # Second invocation may retry transient — that is intentional — but must be finite
    n2 = run_geocode_all()
    assert n2 == 1
    n3 = run_geocode_retry_all(max_total=5)
    assert n3 <= 5


def test_retry_loop_cannot_run_forever(jobs_db):
    _insert_job("Completely Unknown Institut XYZ", "Germany")
    run_geocode_all()
    # Force many retries with a hard limit
    n = run_geocode_retry_all(max_total=3)
    assert n <= 3
