#!/usr/bin/env python3
"""Download a release SQLite snapshot using its manifest (exact archive + checksums)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _gh_download(repo: str, tag: str, pattern: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [
        "gh",
        "release",
        "download",
        tag,
        "-R",
        repo,
        "-p",
        pattern,
        "-D",
        str(dest),
        "--clobber",
    ]
    print(" ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--tag", required=True, help="Release tag, e.g. jobs-snapshot-latest")
    parser.add_argument(
        "--manifest-pattern",
        default="*-manifest.json",
        help="Manifest asset glob within the release",
    )
    parser.add_argument(
        "--sqlite-name",
        default="jobs.db",
        help="Archive member / destination filename",
    )
    parser.add_argument("--out", type=Path, required=True, help="Destination sqlite path")
    parser.add_argument("--min-jobs", type=int, default=0)
    parser.add_argument("--require-tables", nargs="*", default=[])
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        _gh_download(args.repo, args.tag, args.manifest_pattern, tmp_path)
        manifests = list(tmp_path.glob("*.json"))
        if not manifests:
            print("ERROR: no manifest downloaded", file=sys.stderr)
            return 1
        # Prefer explicit *-manifest.json
        manifest_path = next(
            (p for p in manifests if "manifest" in p.name.lower()), manifests[0]
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        archive_name = manifest.get("archive")
        if not archive_name:
            print("ERROR: manifest missing 'archive' field", file=sys.stderr)
            return 1
        print(f"Manifest archive: {archive_name}", flush=True)
        _gh_download(args.repo, args.tag, archive_name, tmp_path)
        archive = tmp_path / archive_name
        if not archive.is_file():
            print(f"ERROR: archive not found after download: {archive}", file=sys.stderr)
            return 1
        expected_arch = (manifest.get("archive_sha256") or "").lower()
        got_arch = _sha256(archive).lower()
        if expected_arch and got_arch != expected_arch:
            print(
                f"ERROR: archive checksum mismatch: expected {expected_arch}, got {got_arch}",
                file=sys.stderr,
            )
            return 1
        extract_dir = tmp_path / "extract"
        extract_dir.mkdir()
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(extract_dir)
        extracted = extract_dir / args.sqlite_name
        if not extracted.is_file():
            # tolerate nested path
            matches = list(extract_dir.rglob(args.sqlite_name))
            if not matches:
                print(f"ERROR: {args.sqlite_name} missing from archive", file=sys.stderr)
                return 1
            extracted = matches[0]
        expected_db = (manifest.get("sqlite_sha256") or "").lower()
        got_db = _sha256(extracted).lower()
        if expected_db and got_db != expected_db:
            print(
                f"ERROR: sqlite checksum mismatch: expected {expected_db}, got {got_db}",
                file=sys.stderr,
            )
            return 1
        conn = sqlite3.connect(extracted)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                print(f"ERROR: integrity_check={ok}", file=sys.stderr)
                return 1
            for table in args.require_tables:
                n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                print(f"table {table}: {n}", flush=True)
            if args.min_jobs:
                n = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
                if n < args.min_jobs:
                    print(f"ERROR: jobs count {n} < min {args.min_jobs}", file=sys.stderr)
                    return 1
                print(f"jobs: {n}", flush=True)
        finally:
            conn.close()

        args.out.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = args.out.with_suffix(args.out.suffix + ".tmp")
        tmp_out.write_bytes(extracted.read_bytes())
        tmp_out.replace(args.out)
        # write sidecar manifest for Pages cache verification
        side = args.out.with_suffix(args.out.suffix + ".manifest.json")
        side.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"Restored {args.out} ({args.out.stat().st_size:,} bytes)", flush=True)
        print(f"sqlite_sha256={got_db}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
