"""Check proposed registry rows before a human approves them (roadmap rule 8).

A proposed row has handling `needs_review`. For each one we read the host's robots.txt (cached
per host by the `Fetcher`) and send one HEAD request, then print a Markdown table for the pull
request. Nothing is parsed, stored or indexed: approval comes first, ingestion after.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlparse

from campuspilot.ingestion.fetcher import Fetcher
from campuspilot.ingestion.registry import SourceRow

PROPOSED = "needs_review"
ALLOWED_HANDLING = frozenset({"ingest", "link_only", "blocked", PROPOSED})


@dataclass
class ProposalCheck:
    row: SourceRow
    robots: str  # "allowed", "allowed (no robots.txt)", "disallowed", "unknown: ..." or "skipped"
    http_status: int  # 0 when the HEAD request did not complete
    error: str = ""
    final_url: str = ""


def proposed_rows(rows: Iterable[SourceRow]) -> list[SourceRow]:
    return [r for r in rows if r.handling == PROPOSED]


def check_row(row: SourceRow, fetcher: Fetcher) -> ProposalCheck:
    """robots.txt for the row's host, then one HEAD request if robots allows the URL."""
    if urlparse(row.url).scheme not in ("http", "https"):
        return ProposalCheck(row, "skipped: not http(s)", 0, "unsupported scheme")
    if not fetcher.robots_allowed(row.url):
        return ProposalCheck(row, "disallowed", 0, "robots.txt disallows this URL")
    robots_status = fetcher.robots_status(row.url)
    if robots_status == 200:
        robots = "allowed"
    elif robots_status == 0:
        # The Fetcher treats an unreadable robots.txt as "allowed"; a reviewer must not.
        robots = "unknown: robots.txt not reachable"
    else:
        robots = f"allowed (no robots.txt, HTTP {robots_status})"
    head = fetcher.head(row.url)
    return ProposalCheck(row, robots, head.status, head.error, head.final_url)


def check_rows(rows: Iterable[SourceRow], fetcher: Fetcher) -> list[ProposalCheck]:
    return [check_row(r, fetcher) for r in rows]


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(checks: list[ProposalCheck]) -> str:
    """The proposal table for a pull request: id, URL, issuer, tier, robots, HTTP status."""
    lines = [
        "| ID | URL | Issuer | Tier | robots.txt | HTTP (HEAD) |",
        "|---|---|---|---|---|---|",
    ]
    for c in checks:
        status = str(c.http_status) if c.http_status else "no response"
        if c.error and not c.error.startswith("http "):
            status += f" ({_cell(c.error)[:80]})"
        lines.append(
            f"| {c.row.id} | {_cell(c.row.url)} | {_cell(c.row.issuer)} | "
            f"{c.row.authority_tier} | {c.robots} | {status} |"
        )
    return "\n".join(lines)


def validate_registry(rows: list[SourceRow]) -> list[str]:
    """Problems that would make the registry unsafe to load. An empty list means it is valid."""
    problems: list[str] = []
    seen: set[str] = set()
    for r in rows:
        if r.id in seen:
            problems.append(f"{r.id}: duplicate id")
        seen.add(r.id)
        if r.handling not in ALLOWED_HANDLING:
            problems.append(f"{r.id}: unknown handling {r.handling!r}")
        if r.authority_tier not in (1, 2):
            problems.append(f"{r.id}: tier must be 1 or 2, got {r.authority_tier}")
        parsed = urlparse(r.url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            problems.append(f"{r.id}: URL is not http(s): {r.url!r}")
    return problems
