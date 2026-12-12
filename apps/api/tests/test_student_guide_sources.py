"""UG Wiki (UGAC) and the Student Support Services Minor Info Guide, added 12 Dec 2026.

Tier 2 (student-body guidance): they must never outrank tier 1 office links, and they are
offered for registration, minor and NPTEL questions. Offline: the registry only, no network.
"""

from __future__ import annotations

from urllib.parse import urlparse

import pytest

from campuspilot.ingestion.registry import load_registry
from campuspilot.retrieval.tools import get_official_link
from campuspilot.schemas.tools import GetOfficialLinkInput

EXPECTED = {
    "SRC-UGWIKI-HOME": ("link_only", "ugac.gymkhana.iitb.ac.in"),
    "SRC-UGWIKI-BOOKLET": ("ingest", "ugac.gymkhana.iitb.ac.in"),
    "SRC-UGWIKI-NPTEL": ("ingest", "ugac.gymkhana.iitb.ac.in"),
    "SRC-SSS-MINOR-GUIDE": ("ingest", "docs.google.com"),
}


def _rows():
    return {r.id: r for r in load_registry() if r.id in EXPECTED}


def _top(topic: str) -> str | None:
    links = get_official_link(GetOfficialLinkInput(topic=topic)).links
    return links[0].source_id if links else None


def test_rows_present_with_handling_host_and_tier_2() -> None:
    rows = _rows()
    assert set(rows) == set(EXPECTED)
    for rid, (handling, host) in EXPECTED.items():
        r = rows[rid]
        assert r.handling == handling, rid
        assert urlparse(r.url).scheme == "https", rid
        assert urlparse(r.url).netloc == host, rid
        assert r.authority_tier == 2, rid  # student-body guidance, below the offices
        assert r.audience == "all", rid  # an audience filter must never hide them
        assert r.issuer, rid


def test_minor_guide_uses_the_plain_document_view() -> None:
    """The Google Doc is read through /mobilebasic (server-rendered, robots.txt allows
    /document), never through Drive download URLs, which robots.txt disallows."""
    url = _rows()["SRC-SSS-MINOR-GUIDE"].url
    path = urlparse(url).path
    assert path.startswith("/document/d/") and path.endswith("/mobilebasic")
    assert not any(r.url.startswith("https://drive.google.com/") for r in load_registry())


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ("UG Wiki", "SRC-UGWIKI-HOME"),
        ("minor info guide", "SRC-SSS-MINOR-GUIDE"),
        ("department-wise minor documents", "SRC-SSS-MINOR-GUIDE"),
        ("NPTEL registration", "SRC-UGWIKI-NPTEL"),
        ("SWAYAM course credit", "SRC-UGWIKI-NPTEL"),
        ("course booklet tagging rules", "SRC-UGWIKI-BOOKLET"),
    ],
)
def test_guides_found_by_topic(topic, expected) -> None:
    assert _top(topic) == expected


def test_tier_1_office_links_still_win() -> None:
    assert _top("academic calendar") == "SRC-ACAD-CAL"
    assert _top("code of conduct") in {"SRC-DOSA-RULES", "SRC-DOSA-CODE-PDF"}
    assert _top("Moodle") == "SRC-MOODLE"
