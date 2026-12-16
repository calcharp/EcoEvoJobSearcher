#!/usr/bin/env python3
"""Download the latest validated jobs.db snapshot for local frontend work."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobboards.config import app_data_dir  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download jobs-snapshot-latest release asset into the local app data dir"
    )
    parser.add_argument(
        "--repo",
        default="calcharp/EcoEvoJobSearcher",
        help="GitHub owner/repo hosting the release",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Destination jobs.db path (default: app data dir)",
    )
    args = parser.parse_args()
    dest = args.out or (app_data_dir() / "jobs.db")
    dest.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cmd = [
            "gh",
            "release",
            "download",
            "jobs-snapshot-latest",
            "-R",
            args.repo,
            "-p",
            "jobs-*.tar.gz",
            "-D",
            str(tmp_path),
        ]
        print(" ".join(cmd))
        try:
            subprocess.run(cmd, check=True)
        except FileNotFoundError:
            print("gh CLI not found. Install GitHub CLI or copy jobs.db manually.", file=sys.stderr)
            return 1
        except subprocess.CalledProcessError as exc:
            print(
                "Failed to download release. Ensure the Update jobs workflow has published "
                "jobs-snapshot-latest, or copy an existing jobs.db into "
                f"{dest.parent}",
                file=sys.stderr,
            )
            return exc.returncode or 1

        archives = list(tmp_path.glob("jobs-*.tar.gz"))
        if not archives:
            print("No archive found in download", file=sys.stderr)
            return 1
        with tarfile.open(archives[0], "r:gz") as tar:
            tar.extractall(tmp_path)
        extracted = tmp_path / "jobs.db"
        if not extracted.is_file():
            print("Archive did not contain jobs.db", file=sys.stderr)
            return 1
        shutil.copy2(extracted, dest)
        print(f"Wrote {dest} ({dest.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
