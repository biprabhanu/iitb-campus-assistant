"""Check the v2 question file against its evidence file (ROADMAP A2).

`data/eval/questions_v2.jsonl` holds the questions. `data/eval/questions_v2_evidence.jsonl`
holds, for every `answer` question, one or more rows with a verbatim quote from an indexed
document (or from the registry row of a link-only source) that supports `expected_fact`.

Always checked (offline, no index needed):
- every `answer` question has evidence, and every expected source has at least one row;
- every evidence row points at a known question and at one of its expected sources;
- questions written by a prompt tuner stay in the `dev` split.

With `--db PATH` (an index database, for example the `campuspilot.db` asset of an index
release), every quote is also looked up, whitespace-normalised, in the text of that document
under that source. A quote that is not found means the fact or the index changed: fix the
question, do not loosen the quote.

    python scripts/check_eval_evidence.py [--db data/campuspilot.db]
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / "data" / "eval" / "questions_v2.jsonl"
EVIDENCE = ROOT / "data" / "eval" / "questions_v2_evidence.jsonl"
REGISTRY = ROOT / "data" / "sources" / "registry.csv"

# Authors who tune prompts or retrieval. Their questions may only be in `dev`
# (docs/ROADMAP.md, "Rules for the evaluation").
TUNER_AUTHORS = {"claude-scheduled-run"}

EVIDENCE_FIELDS = {"id", "source_id", "document_url", "quote"}


def normalize(text: str) -> str:
    return " ".join(text.split())


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path.name} line {number}: not JSON ({exc.msg})") from exc
    return rows


def load_registry(path: Path) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return {row["id"]: row for row in csv.DictReader(f)}


def check_links(questions: list[dict], evidence: list[dict]) -> list[str]:
    """Structural checks that need no index."""
    problems: list[str] = []
    by_id = {q["id"]: q for q in questions}
    covered: dict[str, set[str]] = {}
    for n, row in enumerate(evidence, start=1):
        if set(row) != EVIDENCE_FIELDS:
            problems.append(f"evidence row {n}: fields must be {sorted(EVIDENCE_FIELDS)}")
            continue
        q = by_id.get(row["id"])
        if q is None:
            problems.append(f"evidence row {n}: unknown question id {row['id']}")
            continue
        if row["source_id"] not in q.get("expected_source_ids", []):
            problems.append(
                f"evidence row {n} ({row['id']}): {row['source_id']} is not an expected source"
            )
        if len(normalize(row["quote"])) < 12:
            problems.append(f"evidence row {n} ({row['id']}): quote too short to be evidence")
        covered.setdefault(row["id"], set()).add(row["source_id"])
    for q in questions:
        if q.get("author") in TUNER_AUTHORS and q.get("split") != "dev":
            problems.append(f"{q['id']}: written by a prompt tuner, so it must be split dev")
        if q.get("expect") != "answer":
            continue
        missing = set(q.get("expected_source_ids", [])) - covered.get(q["id"], set())
        if missing:
            problems.append(f"{q['id']}: no evidence for {', '.join(sorted(missing))}")
    return problems


def document_text(conn: sqlite3.Connection, url: str, source_id: str) -> str | None:
    rows = conn.execute(
        "SELECT c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.url = ? AND d.source_id = ? ORDER BY d.id, c.id",
        (url, source_id),
    ).fetchall()
    if not rows:
        return None
    return normalize(" ".join(r[0] for r in rows))


def check_quotes(
    evidence: list[dict], conn: sqlite3.Connection, registry: dict[str, dict]
) -> list[str]:
    """Look every quote up in the index (or in the registry row for link-only sources)."""
    problems: list[str] = []
    for n, row in enumerate(evidence, start=1):
        quote = normalize(row["quote"])
        if row["document_url"] is None:
            reg = registry.get(row["source_id"])
            text = normalize(" ".join([reg["title"], reg["url"], reg["notes"]])) if reg else ""
            where = "registry row"
        else:
            text = document_text(conn, row["document_url"], row["source_id"]) or ""
            where = "indexed document"
            if not text:
                problems.append(
                    f"evidence row {n} ({row['id']}): no {where} {row['document_url']} "
                    f"under {row['source_id']}"
                )
                continue
        if quote not in text:
            problems.append(f"evidence row {n} ({row['id']}): quote not found in the {where}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--evidence", type=Path, default=EVIDENCE)
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    parser.add_argument("--db", type=Path, help="index database to look the quotes up in")
    args = parser.parse_args(argv)

    questions = load_jsonl(args.questions)
    evidence = load_jsonl(args.evidence)
    problems = check_links(questions, evidence)
    if args.db:
        if not args.db.is_file():
            print(f"No index database at {args.db}", file=sys.stderr)
            return 2
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        try:
            problems += check_quotes(evidence, conn, load_registry(args.registry))
        finally:
            conn.close()
    for p in problems:
        print(p)
    checked = "links and quotes" if args.db else "links only (no --db)"
    print(
        f"{len(questions)} questions, {len(evidence)} evidence rows, {checked}: "
        f"{'OK' if not problems else f'{len(problems)} problem(s)'}"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
