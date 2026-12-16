"""RSS feed generation and validation regression tests."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from jobboards.rss_feeds import (
    RssValidationError,
    build_rss,
    job_detail_url,
    normalize_external_url,
    sanitize_xml_text,
    validate_rss_document,
    write_feeds,
)


BASE = "https://calebcharpentier.com/EcoEvoJobSearcher/"


def _job(**overrides):
    base = {
        "id": "abc123",
        "subject_area": "Ecology",
        "institution": "Example University",
        "location": "Somewhere",
        "url": "https://example.com/apply",
        "posted_at": "2026-12-15T12:00:00+00:00",
        "days_until": 30,
        "apply_by": "2027-01-15",
    }
    base.update(overrides)
    return base


def test_sanitize_strips_u0019_keeps_unicode():
    assert "\x19" not in sanitize_xml_text("ccId\x19foo")
    assert "Würzburg" in sanitize_xml_text("University of Würzburg")
    assert "\t" in sanitize_xml_text("a\tb")


def test_normalize_rejects_control_and_concat_and_schemeless():
    assert normalize_external_url("https://x.com/a?ccId\x19yy") is None
    assert (
        normalize_external_url(
            "https://academicjobsonline.org/ajo/jobs/33498https://academicjobsonline.org/ajo/jobs/33499"
        )
        is None
    )
    assert normalize_external_url("apply.interfolio.com/198367") == "https://apply.interfolio.com/198367"
    assert normalize_external_url("science.ubc.ca/blackscholars") == "https://science.ubc.ca/blackscholars"
    assert normalize_external_url("https://example.com/ok") == "https://example.com/ok"


def test_job_detail_url_is_internal():
    url = job_detail_url({"id": "80edc6ef5503349d"}, BASE)
    assert url.startswith(BASE)
    assert "job.html?id=80edc6ef5503349d" in url


def test_feed_survives_malformed_external_url(tmp_path):
    jobs = [
        _job(
            id="80edc6ef5503349d",
            institution="Natural History Museum Los Angeles County",
            url="https://recruit.ucsb.edu/?ccId\x19broken",
        ),
        _job(
            id="7c823a1190f7a229",
            url="https://academicjobsonline.org/ajo/jobs/33498https://academicjobsonline.org/ajo/jobs/33499",
        ),
        _job(id="b8f263079eef4bdb", url="apply.interfolio.com/198367"),
        _job(id="ok1", institution='A & B <C> "D"', url="https://example.com/x?a=1&b=2"),
        _job(id="uni", institution="University of Würzburg", url=None, days_until=None, apply_by=None, posted_at=None),
    ]
    counts = write_feeds(tmp_path, jobs, base_path="/EcoEvoJobSearcher/", built_at="2026-12-16T00:00:00+00:00")
    assert counts["all"] >= 4
    xml = (tmp_path / "feed-all.xml").read_text(encoding="utf-8")
    assert "\x19" not in xml
    root = ET.fromstring(xml)
    links = [i.findtext("link") for i in root.find("channel").findall("item")]
    assert all(link and link.startswith(BASE) for link in links)
    assert all("job.html?id=" in link for link in links)
    validate_rss_document(xml, label="feed-all")


def test_week_subset_of_all(tmp_path):
    today = date.today().isoformat()
    jobs = [
        _job(id="new1", posted_at=f"{today}T10:00:00+00:00", days_until=10),
        _job(id="old1", posted_at="2020-01-01T10:00:00+00:00", days_until=10),
        _job(id="closed", posted_at=f"{today}T10:00:00+00:00", days_until=-1),
    ]
    write_feeds(tmp_path, jobs, base_path="/EcoEvoJobSearcher/")
    all_xml = (tmp_path / "feed-all.xml").read_text(encoding="utf-8")
    week_xml = (tmp_path / "feed-week.xml").read_text(encoding="utf-8")
    all_info = validate_rss_document(all_xml, label="all")
    week_info = validate_rss_document(week_xml, label="week", expect_subset_of=all_info["guids"])
    assert "new1" in week_info["guids"]
    assert "old1" not in week_info["guids"]
    assert "closed" not in all_info["guids"]


def test_stable_guids():
    jobs = [_job(id="stable-id")]
    a = build_rss(
        jobs,
        title="t",
        description="d",
        channel_link=BASE,
        feed_self_url=BASE + "feed-all.xml",
        base=BASE,
        built_at="2026-01-01T00:00:00+00:00",
    )
    b = build_rss(
        jobs,
        title="t",
        description="d",
        channel_link=BASE,
        feed_self_url=BASE + "feed-all.xml",
        base=BASE,
        built_at="2026-06-01T00:00:00+00:00",
    )
    ga = ET.fromstring(a).find("channel").find("item").findtext("guid")
    gb = ET.fromstring(b).find("channel").find("item").findtext("guid")
    assert ga == gb == "stable-id"


def test_empty_feed_valid(tmp_path):
    write_feeds(tmp_path, [], base_path="/EcoEvoJobSearcher/")
    validate_rss_document((tmp_path / "feed-all.xml").read_text(encoding="utf-8"), label="empty")
