"""Command-line entry point for the analyzer."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .core import analyze_data, render_report
from .github import GitHubClient, RateLimitExhausted, collect, resolve_token


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python3 -m analyze",
        description="Analyze GitHub Actions use without changing any workflow run.",
    )
    p.add_argument("owner", nargs="?", help="GitHub user or organization")
    p.add_argument("--days", type=int, default=30, help="window in days (default: 30)")
    p.add_argument("--from-dir", type=Path, help="read dataset.json from this directory")
    p.add_argument("--save-dir", type=Path, help="save collected JSON for offline analysis")
    p.add_argument("--output", type=Path, default=Path("gha-minutes-report.md"))
    return p


def _load(directory: Path) -> dict:
    path = directory / "dataset.json"
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _save(directory: Path, data: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "dataset.json"
    temporary = directory / "dataset.json.tmp"
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.days < 1:
        raise SystemExit("--days must be at least 1")

    if args.from_dir:
        data = _load(args.from_dir)
        if args.owner and args.owner.casefold() != str(data.get("owner", "")).casefold():
            raise SystemExit("owner does not match the saved dataset")
    else:
        if not args.owner:
            raise SystemExit("owner is required unless --from-dir is used")
        token = resolve_token()
        client = GitHubClient(token)
        try:
            data = collect(client, args.owner, args.days)
        except RateLimitExhausted as exc:
            raise SystemExit(str(exc)) from None
        for skipped in data.get("skipped_repositories") or []:
            print(
                f"Skipped {skipped['full_name']} (HTTP {skipped['http_status']}).",
                file=sys.stderr,
            )
        if args.save_dir:
            _save(args.save_dir, data)

    metrics = analyze_data(data)
    report = render_report(metrics)
    args.output.write_text(report, encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0
