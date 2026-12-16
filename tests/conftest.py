from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobboards.geo.reference import build_reference_from_fixtures


@pytest.fixture(scope="session")
def fixture_ref_db(tmp_path_factory):
    dest = tmp_path_factory.mktemp("geo") / "geo-reference.sqlite"
    build_reference_from_fixtures(ROOT / "tests" / "fixtures" / "geo", dest)
    return dest
