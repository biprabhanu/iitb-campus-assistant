"""Check proposed sources: python scripts/check_proposed_sources.py [--id ID ...].

For every registry row with handling `needs_review` (or only the ids given), read the host's
robots.txt and send one HEAD request through the polite Fetcher (1 request per 2 s per host).
Prints the Markdown proposal table for the pull request. Nothing is parsed or indexed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from campuspilot.ingestion.fetcher import Fetcher  # noqa: E402
from campuspilot.ingestion.proposals import (  # noqa: E402
    check_rows,
    proposed_rows,
    render_markdown,
    validate_registry,
)
from campuspilot.ingestion.registry import load_registry  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", action="append", default=[], help="check only this row id")
    args = parser.parse_args()

    rows = load_registry()
    if problems := validate_registry(rows):
        print("Registry problems:\n" + "\n".join(f"- {p}" for p in problems))
        return 1
    selected = proposed_rows(rows)
    if args.id:
        unknown = set(args.id) - {r.id for r in selected}
        if unknown:
            print(f"Not a needs_review row: {', '.join(sorted(unknown))}")
            return 1
        selected = [r for r in selected if r.id in set(args.id)]
    if not selected:
        print("No rows with handling needs_review.")
        return 0
    print(render_markdown(check_rows(selected, Fetcher())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
