"""Proposed sources (roadmap rule 8): registry checks, robots + HEAD report, never served early."""

from __future__ import annotations

import csv
from pathlib import Path

from campuspilot.ingestion import db
from campuspilot.ingestion.fetcher import Fetcher, FetchResult
from campuspilot.ingestion.pipeline import ingest_source
from campuspilot.ingestion.proposals import (
    check_row,
    check_rows,
    proposed_rows,
    render_markdown,
    validate_registry,
)
from campuspilot.ingestion.registry import load_registry
from campuspilot.retrieval.tools import get_official_link
from campuspilot.schemas.tools import GetOfficialLinkInput
from tests.data_helpers import add_source, make_source


class _ScriptedFetcher(Fetcher):
    """Answers requests from a table (method, url) -> (status, body). No network."""

    def __init__(self, table: dict[tuple[str, str], tuple[int, bytes]]) -> None:
        super().__init__(sleep=lambda _s: None)
        self.table = table
        self.calls: list[tuple[str, str]] = []

    def _open(self, url: str, method: str = "GET") -> FetchResult:
        self.calls.append((method, url))
        if (method, url) not in self.table:
            return FetchResult(url, 0, error="network: unreachable", final_url=url)
        status, body = self.table[(method, url)]
        error = "" if status == 200 else f"http {status}"
        return FetchResult(url, status, body, "text/plain", url, error=error)


# Batch 1 (C1), approved by Saanvi on 12 Dec 2026 with the handling suggested in the PR.
BATCH1_HANDLING = {
    "SRC-ACAD-RULES": "ingest",
    "SRC-ACAD-RULES-PG": "ingest",
    "SRC-FEES-ONROLL": "ingest",
    "SRC-FEES-NEW": "ingest",
    "SRC-SCHOLARSHIPS": "ingest",
    "SRC-DOSA-RULES-PAGE": "ingest",
    "SRC-IEOR-HOME": "ingest",
    "SRC-IEOR-ACAD": "ingest",
    "SRC-IEOR-COURSES": "ingest",
    "SRC-IEOR-TIMETABLE": "ingest",
    "SRC-LIBRARY": "link_only",  # not reachable from the cloud session: link only
    "SRC-HOSPITAL": "ingest",
    "SRC-HOSPITAL-RULES": "ingest",
}


def _row(source_id: str, url: str, handling: str = "needs_review"):
    return make_source(source_id, handling=handling).model_copy(update={"url": url})


def _write_registry(path: Path, rows) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].model_dump()))
        writer.writeheader()
        writer.writerows(r.model_dump() for r in rows)
    return path


# ---------- robots + HEAD report ----------


def test_allowed_row_gets_robots_then_one_head() -> None:
    fetcher = _ScriptedFetcher(
        {
            ("GET", "https://a.test/robots.txt"): (200, b"User-agent: *\nDisallow: /private\n"),
            ("HEAD", "https://a.test/page"): (200, b""),
        }
    )
    check = check_row(_row("SRC-A", "https://a.test/page"), fetcher)
    assert (check.robots, check.http_status) == ("allowed", 200)
    assert fetcher.calls == [("GET", "https://a.test/robots.txt"), ("HEAD", "https://a.test/page")]


def test_disallowed_row_sends_no_head() -> None:
    fetcher = _ScriptedFetcher(
        {("GET", "https://a.test/robots.txt"): (200, b"User-agent: *\nDisallow: /private\n")}
    )
    check = check_row(_row("SRC-P", "https://a.test/private/x"), fetcher)
    assert check.robots == "disallowed" and check.http_status == 0
    assert ("HEAD", "https://a.test/private/x") not in fetcher.calls


def test_robots_403_counts_as_disallowed() -> None:
    fetcher = _ScriptedFetcher({("GET", "https://a.test/robots.txt"): (403, b"")})
    check = check_row(_row("SRC-A", "https://a.test/page"), fetcher)
    assert check.robots == "disallowed"
    assert [m for m, _ in fetcher.calls] == ["GET"]


def test_missing_robots_is_reported_as_such() -> None:
    fetcher = _ScriptedFetcher(
        {
            ("GET", "https://a.test/robots.txt"): (404, b""),
            ("HEAD", "https://a.test/page"): (200, b""),
        }
    )
    check = check_row(_row("SRC-A", "https://a.test/page"), fetcher)
    assert check.robots == "allowed (no robots.txt, HTTP 404)" and check.http_status == 200


def test_unreachable_robots_is_unknown_not_allowed() -> None:
    """The Fetcher lets an unreadable robots.txt through; the proposal table must not hide it."""
    fetcher = _ScriptedFetcher({})
    check = check_row(_row("SRC-A", "https://a.test/page"), fetcher)
    assert check.robots == "unknown: robots.txt not reachable"
    assert check.http_status == 0 and check.error.startswith("network")


def test_robots_read_once_per_host_and_one_head_per_row() -> None:
    fetcher = _ScriptedFetcher(
        {
            ("GET", "https://a.test/robots.txt"): (200, b"User-agent: *\nAllow: /\n"),
            ("HEAD", "https://a.test/one"): (200, b""),
            ("HEAD", "https://a.test/two"): (405, b""),
        }
    )
    rows = [_row("SRC-1", "https://a.test/one"), _row("SRC-2", "https://a.test/two")]
    checks = check_rows(rows, fetcher)
    assert [c.http_status for c in checks] == [200, 405]
    assert fetcher.calls.count(("GET", "https://a.test/robots.txt")) == 1
    assert [c for c in fetcher.calls if c[0] == "HEAD"] == [
        ("HEAD", "https://a.test/one"),
        ("HEAD", "https://a.test/two"),
    ]


def test_non_http_row_is_skipped_without_requests() -> None:
    fetcher = _ScriptedFetcher({})
    check = check_row(_row("SRC-F", "ftp://a.test/x"), fetcher)
    assert check.robots.startswith("skipped") and fetcher.calls == []


def test_markdown_table_has_the_rule_8_columns() -> None:
    fetcher = _ScriptedFetcher(
        {
            ("GET", "https://a.test/robots.txt"): (200, b"User-agent: *\nAllow: /\n"),
            ("HEAD", "https://a.test/ok"): (200, b""),
        }
    )
    row = _row("SRC-OK", "https://a.test/ok").model_copy(update={"issuer": "Office | A"})
    checks = check_rows([row, _row("SRC-DOWN", "https://b.test/down")], fetcher)
    lines = render_markdown(checks).splitlines()
    assert lines[0] == "| ID | URL | Issuer | Tier | robots.txt | HTTP (HEAD) |"
    assert lines[2] == "| SRC-OK | https://a.test/ok | Office \\| A | 1 | allowed | 200 |"
    assert lines[3].startswith("| SRC-DOWN | https://b.test/down | Test Office | 1 | unknown")
    assert "no response (network: unreachable)" in lines[3]


# ---------- registry validation ----------


def test_validate_registry_flags_bad_rows() -> None:
    rows = [
        make_source("SRC-A"),
        make_source("SRC-A"),
        make_source("SRC-B", handling="approved"),
        make_source("SRC-C", tier=3),
        make_source("SRC-D").model_copy(update={"url": "not a url"}),
    ]
    problems = validate_registry(rows)
    assert problems == [
        "SRC-A: duplicate id",
        "SRC-B: unknown handling 'approved'",
        "SRC-C: tier must be 1 or 2, got 3",
        "SRC-D: URL is not http(s): 'not a url'",
    ]


def test_real_registry_is_valid_and_new_rows_are_https_iitb() -> None:
    rows = load_registry()
    assert validate_registry(rows) == []
    by_id = {r.id: r for r in rows}
    checked = [by_id[i] for i in BATCH1_HANDLING] + proposed_rows(rows)
    for r in checked:
        assert r.url.startswith("https://"), r.id
        host = r.url.split("/")[2]
        assert host == "iitb.ac.in" or host.endswith(".iitb.ac.in"), r.id


def test_batch1_rows_have_the_approved_handling() -> None:
    by_id = {r.id: r for r in load_registry()}
    assert {i: by_id[i].handling for i in BATCH1_HANDLING} == BATCH1_HANDLING


def test_real_registry_offers_approved_batch1_links() -> None:
    expected = {
        "fee structure": {"SRC-FEES-ONROLL", "SRC-FEES-NEW"},
        "scholarship": {"SRC-SCHOLARSHIPS"},
        "UG rule book": {"SRC-ACAD-RULES"},
        "IEOR courses": {"SRC-IEOR-COURSES"},
        "hospital": {"SRC-HOSPITAL", "SRC-HOSPITAL-RULES"},
        "central library": {"SRC-LIBRARY"},
    }
    for topic, ids in expected.items():
        links = get_official_link(GetOfficialLinkInput(topic=topic)).links
        assert links and links[0].source_id in ids, topic


# ---------- proposed rows are never used before approval ----------


def test_official_link_never_offers_a_proposed_row(tmp_path) -> None:
    rows = [
        make_source("SRC-OLD", category="fees", title="Old Fees Page", notes="fee"),
        make_source(
            "SRC-NEW",
            handling="needs_review",
            category="fees",
            title="Fee Structure",
            notes="fee structure, fees, hostel fees",
        ),
    ]
    registry = _write_registry(tmp_path / "registry.csv", rows)
    links = get_official_link(GetOfficialLinkInput(topic="fee structure"), registry).links
    assert [link.source_id for link in links] == ["SRC-OLD"]


def test_real_registry_links_skip_proposed_rows() -> None:
    proposed = {r.id for r in proposed_rows(load_registry())}
    for topic in ("fee structure", "scholarship", "UG rule book", "IEOR courses", "hospital"):
        links = get_official_link(GetOfficialLinkInput(topic=topic)).links
        assert not {link.source_id for link in links} & proposed, topic


def test_ingest_never_fetches_a_proposed_row(tmp_path) -> None:
    conn = db.connect(create=True)
    src = make_source("SRC-NEW", handling="needs_review")
    add_source(conn, src)
    fetcher = _ScriptedFetcher({})
    report = ingest_source(conn, src, fetcher, tmp_path / "raw", fallback=None)
    assert fetcher.calls == []
    assert report.documents == 0
    status = conn.execute("SELECT status FROM sources WHERE id='SRC-NEW'").fetchone()[0]
    assert status == "needs_review"
    conn.close()
