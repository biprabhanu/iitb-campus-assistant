"""Roadmap C4: department, centre and school websites proposed as registry rows.

The rows come from the official IIT Bombay list of academic units
(https://www.iitb.ac.in/academic-units, checked 12 Dec 2026). They are proposals
(`needs_review`): never fetched, indexed or offered as links until a human approves them.
The lookup tests approve them in a temporary copy of the real registry, so they check the real
rows' titles and notes, not synthetic ones.
"""

from __future__ import annotations

import csv
from pathlib import Path
from urllib.parse import urlparse

import pytest

from campuspilot.config import get_settings
from campuspilot.ingestion.registry import load_registry
from campuspilot.retrieval.tools import get_official_link, link_topic_tokens
from campuspilot.schemas.tools import GetOfficialLinkInput

C4_PREFIXES = ("SRC-DEPT-", "SRC-CENTRE-", "SRC-SCHOOL-")

# Departments, academic centres and schools on the official list (IEOR is proposed in C1).
EXPECTED_IDS = {
    "SRC-DEPT-AERO", "SRC-DEPT-BIO", "SRC-DEPT-CHE", "SRC-DEPT-CHEM", "SRC-DEPT-CIVIL",
    "SRC-DEPT-CSE", "SRC-DEPT-GEOS", "SRC-DEPT-ECO", "SRC-DEPT-EE", "SRC-DEPT-ESE",
    "SRC-DEPT-ESED", "SRC-DEPT-HSS", "SRC-DEPT-MATH", "SRC-DEPT-ME", "SRC-DEPT-MEMS",
    "SRC-DEPT-PHY",
    "SRC-CENTRE-ADCPS", "SRC-CENTRE-CLIMATE", "SRC-CENTRE-CDTIS", "SRC-CENTRE-CET",
    "SRC-CENTRE-CMINDS", "SRC-CENTRE-SEMIX", "SRC-CENTRE-SYSCON", "SRC-CENTRE-CTARA",
    "SRC-CENTRE-CTIKS", "SRC-CENTRE-CSRE", "SRC-CENTRE-KCDH", "SRC-CENTRE-MEDTRIC",
    "SRC-CENTRE-MOCCM",
    "SRC-SCHOOL-DSSE", "SRC-SCHOOL-IDC", "SRC-SCHOOL-SJMSOM",
}  # fmt: skip


def _c4_rows():
    return [r for r in load_registry() if r.id.startswith(C4_PREFIXES)]


def _approved_registry(tmp_path: Path) -> Path:
    """A copy of the real registry in which every C4 row is approved (handling `ingest`)."""
    src = get_settings().campuspilot_registry_csv
    with open(src, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fields = list(reader.fieldnames or [])
        rows = list(reader)
    for row in rows:
        if row["id"].startswith(C4_PREFIXES):
            row["handling"] = "ingest"
    out = tmp_path / "registry.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return out


def _top(topic: str, registry: Path | None = None) -> str | None:
    links = get_official_link(GetOfficialLinkInput(topic=topic), registry).links
    return links[0].source_id if links else None


# ---------- the rows themselves ----------


def test_c4_rows_match_the_official_list() -> None:
    ids = [r.id for r in _c4_rows()]
    assert len(ids) == len(set(ids)) == 32
    assert set(ids) == EXPECTED_IDS
    assert not any("IEOR" in i for i in ids)  # IEOR is proposed in C1, not here


def test_c4_rows_are_proposals_on_iitb_hosts() -> None:
    for r in _c4_rows():
        url = urlparse(r.url)
        assert r.handling == "needs_review", r.id
        assert r.authority_tier == 1, r.id
        assert url.scheme == "https", r.id
        assert url.netloc.endswith(".iitb.ac.in"), r.id
        assert r.category in {"department", "academic_centre", "school"}, r.id
        assert r.issuer and r.notes, r.id


def test_each_unit_has_its_own_host_except_mems() -> None:
    """One row per unit, on the unit's own host. MEMS has no own host on the official list."""
    hosts = {r.id: urlparse(r.url).netloc for r in _c4_rows()}
    assert hosts["SRC-DEPT-MEMS"] == "www.iitb.ac.in"
    own = [h for i, h in hosts.items() if i != "SRC-DEPT-MEMS"]
    assert len(own) == len(set(own))
    assert "www.iitb.ac.in" not in own


def test_registry_ids_stay_unique() -> None:
    ids = [r.id for r in load_registry()]
    assert len(ids) == len(set(ids))


# ---------- approval gate ----------


def test_unapproved_department_rows_are_never_offered() -> None:
    for topic in ("Mechanical", "ME", "Computer Science and Engineering", "IDC School of Design"):
        links = get_official_link(GetOfficialLinkInput(topic=topic)).links
        assert not any(link.source_id.startswith(C4_PREFIXES) for link in links), topic


# ---------- lookup by name and by short name (after approval) ----------


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ("Mechanical", "SRC-DEPT-ME"),
        ("ME", "SRC-DEPT-ME"),
        ("ME department", "SRC-DEPT-ME"),
        ("Mechanical Engineering department website", "SRC-DEPT-ME"),
        ("MEMS", "SRC-DEPT-MEMS"),
        ("metallurgy", "SRC-DEPT-MEMS"),
        ("Computer Science", "SRC-DEPT-CSE"),
        ("CSE", "SRC-DEPT-CSE"),
        ("EE", "SRC-DEPT-EE"),
        ("Electrical Engineering", "SRC-DEPT-EE"),
        ("Chemical Engineering", "SRC-DEPT-CHE"),
        ("Chemistry", "SRC-DEPT-CHEM"),
        ("Civil Engineering", "SRC-DEPT-CIVIL"),
        ("Aerospace", "SRC-DEPT-AERO"),
        ("Physics", "SRC-DEPT-PHY"),
        ("Mathematics", "SRC-DEPT-MATH"),
        ("maths department", "SRC-DEPT-MATH"),
        ("HSS", "SRC-DEPT-HSS"),
        ("Earth Sciences", "SRC-DEPT-GEOS"),
        ("Energy Science and Engineering", "SRC-DEPT-ESE"),
        ("ESED", "SRC-DEPT-ESED"),
        ("Economics department", "SRC-DEPT-ECO"),
        ("C-MInDS", "SRC-CENTRE-CMINDS"),
        ("data science centre", "SRC-CENTRE-CMINDS"),
        ("CTARA", "SRC-CENTRE-CTARA"),
        ("Systems and Control", "SRC-CENTRE-SYSCON"),
        ("KCDH", "SRC-CENTRE-KCDH"),
        ("IDC", "SRC-SCHOOL-IDC"),
        ("School of Management", "SRC-SCHOOL-SJMSOM"),
        ("SJMSOM", "SRC-SCHOOL-SJMSOM"),
        ("entrepreneurship", "SRC-SCHOOL-DSSE"),
    ],
)
def test_approved_unit_found_by_name_and_short_name(tmp_path, topic, expected) -> None:
    assert _top(topic, _approved_registry(tmp_path)) == expected


def test_existing_links_unchanged_after_approval(tmp_path) -> None:
    """Approving the C4 rows must not take over lookups for the existing offices and portals."""
    registry = _approved_registry(tmp_path)
    assert _top("academic calendar", registry) == "SRC-ACAD-CAL"
    assert _top("hostel maintenance complaint", registry) == "SRC-SUPPORT"
    assert _top("Moodle", registry) == "SRC-MOODLE"
    assert _top("code of conduct", registry) in {"SRC-DOSA-RULES", "SRC-DOSA-CODE-PDF"}


# ---------- short all-caps codes ----------


def test_link_tokens_keep_short_capital_codes() -> None:
    assert link_topic_tokens("ME") == ["me"]
    assert link_topic_tokens("the ME office") == ["me", "office"]
    assert link_topic_tokens("IT support") == ["it", "support"]
    # Lower case "me" is still a stopword.
    assert link_topic_tokens("tell me about mechanical") == ["tell", "mechanical"]
    # A topic written entirely in capitals keeps no stopwords.
    assert link_topic_tokens("WHERE IS THE ME OFFICE") == ["office"]
    # Same as tokenize for ordinary topics.
    assert link_topic_tokens("Hostel maintenance, complaints!") == [
        "hostel",
        "maintenance",
        "complaints",
    ]
    assert link_topic_tokens("") == []
