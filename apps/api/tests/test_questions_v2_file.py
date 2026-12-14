"""data/eval/questions_v2.jsonl and its evidence file (ROADMAP A2).

The schema here mirrors the v2 question model of the evaluation script (ROADMAP A3): the same
fields, `extra` fields forbidden, `answer` questions need a source and a fact. Quotes are looked
up in a real index by `scripts/check_eval_evidence.py --db`; here the lookup runs on a tiny
in-memory index so CI needs no index release.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
QUESTIONS = ROOT / "data" / "eval" / "questions_v2.jsonl"
EVIDENCE = ROOT / "data" / "eval" / "questions_v2_evidence.jsonl"
REGISTRY = ROOT / "data" / "sources" / "registry.csv"

FIELDS = {
    "id",
    "question",
    "expect",
    "expected_source_ids",
    "expected_fact",
    "split",
    "author",
    "review_status",
}
REQUIRED = {"id", "question", "expect", "split"}


def load_script():
    path = ROOT / "scripts" / "check_eval_evidence.py"
    spec = importlib.util.spec_from_file_location("check_eval_evidence_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture(scope="module")
def questions() -> list[dict]:
    return rows(QUESTIONS)


@pytest.fixture(scope="module")
def registry_ids() -> set[str]:
    with open(REGISTRY, newline="", encoding="utf-8") as f:
        return {row["id"] for row in csv.DictReader(f)}


def test_every_question_matches_the_v2_schema(questions: list[dict]) -> None:
    for q in questions:
        assert REQUIRED <= set(q) <= FIELDS, q.get("id")
        assert 1 <= len(q["id"]) <= 40
        assert 3 <= len(q["question"]) <= 600
        assert q["expect"] in {"answer", "clarify", "abstain", "moodle"}
        assert q["split"] in {"dev", "test"}
        assert q.get("review_status", "draft") in {"draft", "reviewed"}
        sources = q.get("expected_source_ids", [])
        assert len(sources) == len(set(sources)), q["id"]
        if q["expect"] == "answer":
            assert sources, f"{q['id']}: an answer question needs a source"
            assert q.get("expected_fact", "").strip(), f"{q['id']}: needs an expected_fact"
        else:
            assert not sources, f"{q['id']}: only answer questions name sources"


def test_ids_are_unique(questions: list[dict]) -> None:
    ids = [q["id"] for q in questions]
    assert len(ids) == len(set(ids))


def test_every_source_id_is_in_the_registry(questions: list[dict], registry_ids) -> None:
    for q in questions:
        unknown = set(q.get("expected_source_ids", [])) - registry_ids
        assert not unknown, f"{q['id']}: unknown source ids {sorted(unknown)}"


def test_every_behaviour_is_covered(questions: list[dict]) -> None:
    kinds = {q["expect"] for q in questions if q["split"] == "dev"}
    assert kinds == {"answer", "clarify", "abstain", "moodle"}


def test_questions_by_prompt_tuners_stay_in_dev(questions: list[dict]) -> None:
    script = load_script()
    for q in questions:
        if q.get("author") in script.TUNER_AUTHORS:
            assert q["split"] == "dev", q["id"]


def test_evidence_links_are_complete() -> None:
    script = load_script()
    assert script.check_links(rows(QUESTIONS), rows(EVIDENCE)) == []


# ---------- scripts/check_eval_evidence.py on small inputs ----------


def q(i: str, sources: list[str], expect: str = "answer", author: str = "x", split: str = "dev"):
    return {
        "id": i,
        "question": "When?",
        "expect": expect,
        "expected_source_ids": sources,
        "expected_fact": "fact",
        "split": split,
        "author": author,
    }


def ev(i: str, source: str, url: str | None, quote: str) -> dict:
    return {"id": i, "source_id": source, "document_url": url, "quote": quote}


def test_check_links_reports_each_gap() -> None:
    script = load_script()
    problems = script.check_links(
        [
            q("a", ["S1", "S2"]),
            q("b", ["S1"]),
            q("c", [], expect="abstain"),
            q("d", [], expect="clarify", author="claude-scheduled-run", split="test"),
        ],
        [
            ev("a", "S1", "u", "a long enough quote"),
            ev("b", "S9", "u", "a long enough quote"),
            ev("z", "S1", "u", "a long enough quote"),
            ev("b", "S1", "u", "short"),
            {"id": "b", "source_id": "S1", "quote": "a long enough quote"},
        ],
    )
    text = "\n".join(problems)
    assert "a: no evidence for S2" in text
    assert "S9 is not an expected source" in text
    assert "unknown question id z" in text
    assert "quote too short" in text
    assert "fields must be" in text
    assert "d: written by a prompt tuner" in text
    assert "c:" not in text  # abstain questions need no evidence
    assert len(problems) == 6


def make_index() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE documents (id INTEGER PRIMARY KEY, source_id TEXT, url TEXT);"
        "CREATE TABLE chunks (id INTEGER PRIMARY KEY, document_id INTEGER, text TEXT);"
    )
    conn.execute("INSERT INTO documents VALUES (1, 'SRC-A', 'https://a.test/cal.pdf')")
    conn.execute("INSERT INTO documents VALUES (2, 'SRC-B', 'https://a.test/cal.pdf')")
    conn.execute("INSERT INTO chunks VALUES (1, 1, 'Winter vacation 29 Nov 2026\n(Sunday) -')")
    conn.execute("INSERT INTO chunks VALUES (2, 1, '28 Dec 2026 (Monday)')")
    conn.execute("INSERT INTO chunks VALUES (3, 2, 'Other text')")
    return conn


def test_quotes_are_matched_across_line_breaks_and_chunks() -> None:
    script = load_script()
    quote = "Winter vacation 29 Nov 2026 (Sunday) - 28 Dec 2026 (Monday)"
    found = script.check_quotes(
        [ev("a", "SRC-A", "https://a.test/cal.pdf", quote)], make_index(), {}
    )
    assert found == []


def test_quotes_are_checked_under_their_own_source() -> None:
    script = load_script()
    quote = "Winter vacation 29 Nov 2026"
    problems = script.check_quotes(
        [
            ev("a", "SRC-B", "https://a.test/cal.pdf", quote),  # same URL, other source
            ev("b", "SRC-A", "https://a.test/cal.pdf", "Summer vacation 8 May 2027"),
            ev("c", "SRC-A", "https://a.test/missing.pdf", quote),
        ],
        make_index(),
        {},
    )
    assert len(problems) == 3
    assert "(a): quote not found in the indexed document" in problems[0]
    assert "(b): quote not found" in problems[1]
    assert "(c): no indexed document" in problems[2]


def test_link_only_quotes_are_checked_against_the_registry_row() -> None:
    script = load_script()
    registry = {"SRC-L": {"title": "Moodle", "url": "https://moodle.test/", "notes": "LMS"}}
    good = ev("a", "SRC-L", None, "https://moodle.test/")
    bad = ev("b", "SRC-L", None, "https://elsewhere.test/")
    unknown = ev("c", "SRC-NONE", None, "https://moodle.test/")
    problems = script.check_quotes([good, bad, unknown], make_index(), registry)
    assert [p.split(" ")[3] for p in problems] == ["(b):", "(c):"]


def test_main_exits_nonzero_on_problems(tmp_path: Path, capsys) -> None:
    script = load_script()
    qs = tmp_path / "q.jsonl"
    es = tmp_path / "e.jsonl"
    qs.write_text(json.dumps(q("a", ["S1"])) + "\n", encoding="utf-8")
    es.write_text("", encoding="utf-8")
    assert script.main(["--questions", str(qs), "--evidence", str(es)]) == 1
    assert "a: no evidence for S1" in capsys.readouterr().out
    assert script.main(["--questions", str(QUESTIONS), "--evidence", str(EVIDENCE)]) == 0
    assert script.main(["--db", str(tmp_path / "none.db")]) == 2
