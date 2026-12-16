"""Build and validate static RSS feeds for GitHub Pages."""

from __future__ import annotations

import html
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET

# XML 1.0 disallows most C0 controls (keep tab/LF/CR).
_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]")


def site_origin() -> str:
    return (
        os.environ.get("SITE_ORIGIN")
        or "https://calebcharpentier.com"
    ).rstrip("/")


def absolute_base(base_path: str) -> str:
    path = base_path or "/"
    if path in (".", "./"):
        path = "/EcoEvoJobSearcher/"
    if not path.startswith("/"):
        path = "/" + path
    if not path.endswith("/"):
        path += "/"
    return f"{site_origin()}{path}"


def sanitize_xml_text(text: Any) -> str:
    """Strip XML-illegal control characters; keep Unicode and whitespace tabs/LF/CR."""
    if text is None:
        return ""
    return _XML_ILLEGAL.sub("", str(text))


def job_detail_url(job: dict[str, Any], base: str) -> str:
    job_id = str(job.get("id") or "").strip()
    return f"{base}job.html?id={html.escape(job_id, quote=True)}"


def _looks_like_url(value: str) -> bool:
    v = value.strip()
    if not v or " " in v and "://" not in v:
        return False
    # Reject concatenated URLs
    if v.count("://") > 1:
        return False
    if re.search(r"https?://\S+\s*https?://", v):
        return False
    return True


def normalize_external_url(raw: Any) -> str | None:
    """Return a single absolute http(s) URL, or None if unsafe/malformed."""
    if raw is None:
        return None
    original = str(raw)
    # Control characters mean corruption — do not "repair" by stripping.
    if _XML_ILLEGAL.search(original):
        return None
    text = sanitize_xml_text(original).strip()
    if not text or not _looks_like_url(text):
        return None
    # Split accidental concatenations defensively
    if text.count("://") > 1:
        return None
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", text):
        # Missing scheme — only accept host-like paths we can upgrade
        if text.startswith("//"):
            text = "https:" + text
        elif re.match(r"^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(/|$)", text):
            text = "https://" + text
        else:
            return None
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"}:
        return None
    if not parsed.netloc:
        return None
    # Residual control characters or spaces
    if _XML_ILLEGAL.search(text) or "\n" in text or "\r" in text:
        return None
    return text


def _rfc822(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        if "T" in iso:
            dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = datetime.fromisoformat(iso[:10]).replace(tzinfo=timezone.utc)
        return format_datetime(dt)
    except ValueError:
        return ""


def _posted_day(job: dict[str, Any]) -> str | None:
    raw = job.get("posted_at") or ""
    if not raw:
        return None
    return raw[:10]


def is_open_job(job: dict[str, Any]) -> bool:
    days = job.get("days_until")
    return days is None or days >= 0


def within_last_week(job: dict[str, Any], today: date | None = None) -> bool:
    day = _posted_day(job)
    if not day:
        return False
    today = today or date.today()
    cutoff = (today - timedelta(days=6)).isoformat()
    return cutoff <= day <= today.isoformat()


def _job_title(job: dict[str, Any]) -> str:
    return job.get("subject_area") or job.get("title") or job.get("institution") or "Job listing"


def _job_summary(job: dict[str, Any], *, detail_url: str, apply_url: str | None) -> str:
    bits = [
        job.get("institution"),
        job.get("location"),
        job.get("rank_or_pi") or job.get("position_type"),
    ]
    apply = job.get("apply_display") or job.get("apply_by")
    if apply and apply != "—":
        bits.append(f"Apply by {apply}")
    posted = job.get("posted_display")
    if posted and posted != "—":
        bits.append(f"Posted {posted}")
    summary = " · ".join(str(b) for b in bits if b)
    extras = [f"Details: {detail_url}"]
    if apply_url:
        extras.append(f"Application: {apply_url}")
    return summary + ("\n" + "\n".join(extras) if extras else "")


def _el(tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    node = ET.Element(tag, {k: v for k, v in attrs.items() if v is not None})
    if text is not None:
        node.text = sanitize_xml_text(text)
    return node


def build_rss(
    jobs: list[dict[str, Any]],
    *,
    title: str,
    description: str,
    channel_link: str,
    feed_self_url: str,
    base: str,
    built_at: str | None = None,
) -> str:
    last_build = _rfc822(built_at) or format_datetime(datetime.now(timezone.utc))
    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    channel.append(_el("title", title))
    channel.append(_el("link", channel_link))
    channel.append(_el("description", description))
    channel.append(_el("language", "en-us"))
    channel.append(_el("lastBuildDate", last_build))
    channel.append(_el("docs", "https://www.rssboard.org/rss-specification"))
    ET.SubElement(
        channel,
        "{http://www.w3.org/2005/Atom}link",
        {"href": sanitize_xml_text(feed_self_url), "rel": "self", "type": "application/rss+xml"},
    )

    seen_guids: set[str] = set()
    for job in jobs:
        job_id = str(job.get("id") or "").strip()
        if not job_id or job_id in seen_guids:
            continue
        seen_guids.add(job_id)
        detail = job_detail_url(job, base)
        apply_url = normalize_external_url(job.get("url"))
        item = ET.SubElement(channel, "item")
        item.append(_el("title", _job_title(job)))
        item.append(_el("link", detail))
        item.append(_el("guid", job_id, isPermaLink="false"))
        pub = _rfc822(job.get("posted_at") or job.get("updated_at"))
        if pub:
            item.append(_el("pubDate", pub))
        item.append(_el("description", _job_summary(job, detail_url=detail, apply_url=apply_url)))
        if job.get("institution"):
            item.append(_el("category", str(job["institution"])))

    # Serialize with declaration
    rough = ET.tostring(rss, encoding="unicode")
    # Ensure atom namespace present on rss root for atom:link
    if 'xmlns:atom=' not in rough:
        rough = rough.replace(
            '<rss version="2.0">',
            '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
            1,
        )
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + rough + "\n"


class RssValidationError(RuntimeError):
    pass


def validate_rss_document(
    xml_text: str,
    *,
    label: str,
    expect_subset_of: set[str] | None = None,
) -> dict[str, Any]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise RssValidationError(f"{label}: not well-formed XML: {exc}") from exc
    if root.tag != "rss":
        raise RssValidationError(f"{label}: root element must be rss")
    channel = root.find("channel")
    if channel is None:
        raise RssValidationError(f"{label}: missing channel")
    for req in ("title", "link", "description"):
        if channel.findtext(req) is None:
            raise RssValidationError(f"{label}: missing channel/{req}")
    guids: list[str] = []
    links: list[str] = []
    for item in channel.findall("item"):
        guid = (item.findtext("guid") or "").strip()
        link = (item.findtext("link") or "").strip()
        title = item.findtext("title")
        if not guid:
            raise RssValidationError(f"{label}: item missing guid")
        if guid in guids:
            raise RssValidationError(f"{label}: duplicate guid {guid}")
        guids.append(guid)
        if not title:
            raise RssValidationError(f"{label}: item {guid} missing title")
        if not link:
            raise RssValidationError(f"{label}: item {guid} missing link")
        parsed = urlparse(link)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise RssValidationError(f"{label}: item {guid} link is not absolute http(s): {link}")
        if link.count("://") > 1:
            raise RssValidationError(f"{label}: item {guid} concatenated URLs in link")
        if _XML_ILLEGAL.search(xml_text[xml_text.find(guid) : xml_text.find(guid) + 500] if False else ""):
            pass
        links.append(link)
        blob = ET.tostring(item, encoding="unicode")
        if _XML_ILLEGAL.search(blob):
            raise RssValidationError(f"{label}: illegal XML characters in item {guid}")
    if _XML_ILLEGAL.search(xml_text):
        raise RssValidationError(f"{label}: illegal XML characters remain in document")
    guid_set = set(guids)
    if expect_subset_of is not None and not guid_set.issubset(expect_subset_of):
        raise RssValidationError(f"{label}: items are not a subset of the open-jobs feed")
    return {"count": len(guids), "guids": guid_set, "links": links}


def write_feeds(
    out_dir: Path,
    jobs: list[dict[str, Any]],
    *,
    base_path: str,
    built_at: str | None = None,
    validate: bool = True,
) -> dict[str, int]:
    base = absolute_base(base_path)
    open_jobs = [j for j in jobs if is_open_job(j)]
    week_jobs = [j for j in open_jobs if within_last_week(j)]

    week_path = out_dir / "feed-week.xml"
    all_path = out_dir / "feed-all.xml"
    week_url = urljoin(base, "feed-week.xml")
    all_url = urljoin(base, "feed-all.xml")

    week_xml = build_rss(
        week_jobs,
        title="Eco & Evo Jobs — New this Week",
        description="Open ecology & evolution jobs posted in the last 7 days.",
        channel_link=f"{base}index.html?open=1&recent=1&sort=posted_at&order=desc",
        feed_self_url=week_url,
        base=base,
        built_at=built_at,
    )
    all_xml = build_rss(
        open_jobs,
        title="Eco & Evo Jobs — All open jobs",
        description="All open ecology & evolution job listings.",
        channel_link=f"{base}index.html?open=1&sort=posted_at&order=desc",
        feed_self_url=all_url,
        base=base,
        built_at=built_at,
    )

    if validate:
        all_info = validate_rss_document(all_xml, label="feed-all.xml")
        validate_rss_document(
            week_xml,
            label="feed-week.xml",
            expect_subset_of=all_info["guids"],
        )

    week_path.write_text(week_xml, encoding="utf-8")
    all_path.write_text(all_xml, encoding="utf-8")
    return {"week": len(week_jobs), "all": len(open_jobs)}
