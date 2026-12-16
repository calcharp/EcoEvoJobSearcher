#!/usr/bin/env python3
"""Build and serve a local preview of the static site for interactive review.

Copies static assets + renders Jinja templates into _preview/, then serves
on http://127.0.0.1:PORT/. Re-renders when templates/ or static/ change.

Usage:
  python scripts/serve_preview.py
  python scripts/serve_preview.py --port 8765 --data-from live
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "_preview"
TEMPLATES = ROOT / "templates" / "static_site"
STATIC = ROOT / "static"

LIVE_DATA = "https://calebcharpentier.com/EcoEvoJobSearcher/data/"
DATA_FILES = [
    "jobs.json",
    "map-jobs.json",
    "meta.json",
    "date-bounds.json",
    "subject-cloud.json",
    "search-suggest.json",
]


def ensure_jinja():
    try:
        from jinja2 import Environment, FileSystemLoader, select_autoescape  # noqa: F401
    except ImportError:
        import subprocess

        subprocess.check_call([sys.executable, "-m", "pip", "install", "jinja2", "-q"])


def fetch_live_data() -> None:
    data_dir = OUT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in DATA_FILES:
        dest = data_dir / name
        if dest.exists() and dest.stat().st_size > 100:
            continue
        print(f"Fetching {name}…")
        urllib.request.urlretrieve(LIVE_DATA + name, dest)


def _rmtree_retry(path: Path, attempts: int = 6) -> None:
    """Windows often locks files under _preview/static while the browser holds them."""
    last: Exception | None = None
    for i in range(attempts):
        try:
            if path.exists():
                shutil.rmtree(path)
            return
        except OSError as exc:
            last = exc
            time.sleep(0.05 * (2**i))
    if last:
        raise last


def copy_static() -> None:
    """Copy static assets; fall back to overlay copy if rmtree is locked on Windows."""
    dst = OUT / "static"
    try:
        _rmtree_retry(dst)
        shutil.copytree(STATIC, dst)
        return
    except OSError:
        # Overlay update keeps the server usable when a full replace fails.
        dst.mkdir(parents=True, exist_ok=True)
        for src in STATIC.rglob("*"):
            if not src.is_file():
                continue
            target = dst / src.relative_to(STATIC)
            target.parent.mkdir(parents=True, exist_ok=True)
            for i in range(5):
                try:
                    shutil.copy2(src, target)
                    break
                except OSError:
                    time.sleep(0.05 * (2**i))
            else:
                shutil.copy2(src, target)


def render_pages() -> None:
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    from jobboards.static_publish import write_webmanifest

    meta_path = OUT / "data" / "meta.json"
    stats = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        stats = meta.get("stats") or {}

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals["base_path"] = "./"
    env.globals["stats"] = stats
    env.globals["source_urls"] = {
        "ecoevojobs": "https://ecoevojobs.net/",
        "evoldir": "https://www.evoldir.net/brian/Jobs.html",
    }
    pages = [
        ("index.html", "index"),
        ("subjects.html", "subjects"),
        ("job.html", "job"),
        ("404.html", ""),
    ]
    for name, active in pages:
        html = env.get_template(name).render(active_page=active, stats=stats)
        (OUT / name).write_text(html, encoding="utf-8")
    write_webmanifest(OUT, "./")


def write_preview_feeds() -> None:
    from jobboards.rss_feeds import write_feeds

    jobs_path = OUT / "data" / "jobs.json"
    if not jobs_path.exists():
        return
    payload = json.loads(jobs_path.read_text(encoding="utf-8"))
    jobs = payload.get("jobs") or []
    counts = write_feeds(OUT, jobs, base_path="./")
    print(f"Wrote RSS feeds: week={counts['week']} all={counts['all']}")


def build(*, fetch_data: bool) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if fetch_data or not (OUT / "data" / "jobs.json").exists():
        fetch_live_data()
    copy_static()
    render_pages()
    write_preview_feeds()
    print(f"Preview built → {OUT}")


def watch_loop(stop: threading.Event, interval: float = 0.75) -> None:
    tracked = [TEMPLATES, STATIC]
    stamp: dict[str, float] = {}

    def snapshot() -> dict[str, float]:
        out: dict[str, float] = {}
        for root in tracked:
            if not root.exists():
                continue
            for p in root.rglob("*"):
                if p.is_file() and p.suffix.lower() in {
                    ".html",
                    ".css",
                    ".js",
                    ".svg",
                    ".woff2",
                    ".geojson",
                    ".jpg",
                    ".png",
                    ".md",
                }:
                    try:
                        out[str(p)] = p.stat().st_mtime
                    except OSError:
                        pass
        return out

    stamp = snapshot()
    print("Watching templates/ and static/ for changes (save a file, then refresh the browser)…")
    while not stop.wait(interval):
        now = snapshot()
        if now != stamp:
            changed = [k for k in now if now.get(k) != stamp.get(k)]
            stamp = now
            print(f"Change detected ({len(changed)} file(s)) — rebuilding…")
            try:
                copy_static()
                render_pages()
                print("Rebuild complete. Refresh the browser.")
            except Exception as exc:  # noqa: BLE001
                print(f"Rebuild failed: {exc}")


class QuietHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUT), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        # Keep noise low; still show errors
        if args and str(args[1]).startswith("4"):
            super().log_message(fmt, *args)

    def end_headers(self) -> None:
        # Avoid stale CSS/JS while iterating
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve interactive local preview")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--data-from",
        choices=("live", "cache"),
        default="cache",
        help="live = fetch jobs from production if missing; cache = reuse _preview/data",
    )
    parser.add_argument("--no-watch", action="store_true")
    args = parser.parse_args()

    ensure_jinja()
    build(fetch_data=args.data_from == "live")

    stop = threading.Event()
    if not args.no_watch:
        t = threading.Thread(target=watch_loop, args=(stop,), daemon=True)
        t.start()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), QuietHandler)
    url = f"http://127.0.0.1:{args.port}/index.html"
    print()
    print(f"Serving preview at {url}")
    print("Edit files under templates/ or static/, save, then refresh the browser.")
    print("Ctrl+C to stop.")
    print()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping…")
    finally:
        stop.set()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
