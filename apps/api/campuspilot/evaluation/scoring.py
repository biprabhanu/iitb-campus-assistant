"""Turn runs into per-question rows, per-split metrics, a markdown table and a spot-check sheet."""

from __future__ import annotations

import csv
import random
import statistics
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

from campuspilot.evaluation.questions import QuestionV2

SPOTCHECK_SIZE = 20
SPOTCHECK_FIELDS = [
    "id",
    "split",
    "question",
    "answer",
    "citation_id",
    "source_title",
    "source_url",
    "source_snippet",
    "judge_verdict",
    "human_supported",  # the reviewer writes yes / no / unsure
    "human_note",
]


class Mapper(Protocol):
    def source_id(self, url: str) -> str | None: ...


def behaviour_ok(expect: str, answer_kind: str | None, sources: list[dict[str, Any]]) -> bool:
    if expect == "moodle":
        return any(
            s.get("kind") == "moodle" and (s.get("due_at") or s.get("course")) for s in sources
        )
    return answer_kind == expect


def score_row(item: QuestionV2, run: dict[str, Any], mapper: Mapper) -> dict[str, Any]:
    """Compare one run with what the question expected (no judge verdicts yet)."""
    done = run.get("done") or {}
    kind = done.get("answer_kind")
    sources = run.get("sources") or []
    by_id = {s["id"]: s for s in sources}
    cited_ids = [c for c in done.get("citations", []) if c in by_id]
    cited_registry = sorted(
        {sid for c in cited_ids if (sid := mapper.source_id(by_id[c].get("url", "")))}
    )
    expected = item.expected_source_ids
    return {
        "id": item.id,
        "split": item.split,
        "expect": item.expect,
        "answer_kind": kind,
        "behaviour_ok": behaviour_ok(item.expect, kind, sources),
        "expected_source_ids": expected,
        "cited_ids": cited_ids,
        "cited_source_ids": cited_registry,
        "source_cited": bool(set(expected) & set(cited_registry)) if expected else None,
        "uncited_answer": kind == "answer" and not cited_ids,
        "judge": [],  # filled by the citation judge when one runs
        "ttft_s": run.get("ttft_s"),
        "total_s": run.get("total_s"),
        "error": run.get("error"),
    }


def percentile(values: list[float], pct: int) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))]


def _pct(numerator: int, denominator: int) -> float | None:
    return 100 * numerator / denominator if denominator else None


def summarise(rows: list[dict[str, Any]], judged: bool) -> dict[str, Any]:
    """Metrics for one group of rows. Citation precision is None when no judge ran."""
    with_sources = [r for r in rows if r["source_cited"] is not None]
    answers = [r for r in rows if r["answer_kind"] == "answer"]
    verdicts = [v["verdict"] for r in rows for v in r["judge"]]
    supported = verdicts.count("supported")
    unsupported = verdicts.count("not_supported")
    ttfts = [r["ttft_s"] for r in rows if r["ttft_s"] is not None]
    totals = [r["total_s"] for r in rows if r["total_s"] is not None]
    by_expect: dict[str, dict[str, int]] = {}
    for r in rows:
        group = by_expect.setdefault(r["expect"], {"n": 0, "ok": 0})
        group["n"] += 1
        group["ok"] += int(r["behaviour_ok"])
    return {
        "questions": len(rows),
        "errors": sum(1 for r in rows if r["error"]),
        "behaviour_ok": sum(r["behaviour_ok"] for r in rows),
        "behaviour_match_pct": _pct(sum(r["behaviour_ok"] for r in rows), len(rows)),
        "behaviour_by_expect": by_expect,
        "with_expected_sources": len(with_sources),
        "source_cited": sum(bool(r["source_cited"]) for r in with_sources),
        "source_cited_pct": _pct(
            sum(bool(r["source_cited"]) for r in with_sources), len(with_sources)
        ),
        "answers": len(answers),
        "uncited_answers": sum(r["uncited_answer"] for r in answers),
        "uncited_answer_pct": _pct(sum(r["uncited_answer"] for r in answers), len(answers)),
        "citations_judged": len(verdicts) if judged else None,
        "citations_supported": supported if judged else None,
        "citations_not_supported": unsupported if judged else None,
        "citations_cannot_tell": verdicts.count("cannot_tell") if judged else None,
        "judge_errors": verdicts.count("error") if judged else None,
        "citation_precision_pct": _pct(supported, supported + unsupported) if judged else None,
        "ttft_median_s": statistics.median(ttfts) if ttfts else None,
        "ttft_p90_s": percentile(ttfts, 90),
        "latency_median_s": statistics.median(totals) if totals else None,
        "latency_p90_s": percentile(totals, 90),
    }


def summarise_by_split(rows: list[dict[str, Any]], judged: bool) -> dict[str, dict[str, Any]]:
    splits = sorted({r["split"] for r in rows})
    return {split: summarise([r for r in rows if r["split"] == split], judged) for split in splits}


def _num(value: float | None, suffix: str = "") -> str:
    return "-" if value is None else f"{value:.1f}{suffix}"


def _ratio(pct: float | None, part: int | None, whole: int | None) -> str:
    if pct is None:
        return "n/a"
    return f"{pct:.0f}% ({part}/{whole})"


def markdown_table(totals: dict[str, dict[str, Any]]) -> str:
    """One column per split."""
    splits = list(totals)
    lines = ["| Metric | " + " | ".join(splits) + " |", "|---|" + "---|" * len(splits)]

    def row(label: str, cell) -> None:
        lines.append(f"| {label} | " + " | ".join(cell(totals[s]) for s in splits) + " |")

    row("Questions", lambda t: str(t["questions"]))
    row("Errors", lambda t: str(t["errors"]))
    row(
        "Behaviour match",
        lambda t: _ratio(t["behaviour_match_pct"], t["behaviour_ok"], t["questions"]),
    )
    row(
        "Expected source cited",
        lambda t: _ratio(t["source_cited_pct"], t["source_cited"], t["with_expected_sources"]),
    )
    row(
        "Answers with no citation",
        lambda t: _ratio(t["uncited_answer_pct"], t["uncited_answers"], t["answers"]),
    )
    row(
        "Citation precision (judge)",
        lambda t: _ratio(
            t["citation_precision_pct"],
            t["citations_supported"],
            None
            if t["citations_supported"] is None
            else t["citations_supported"] + t["citations_not_supported"],
        ),
    )
    row(
        "Judge cannot tell / errors",
        lambda t: (
            "n/a"
            if t["citations_judged"] is None
            else f"{t['citations_cannot_tell']} / {t['judge_errors']}"
        ),
    )
    row(
        "Time to first token (s)",
        lambda t: f"median {_num(t['ttft_median_s'])}, p90 {_num(t['ttft_p90_s'])}",
    )
    row(
        "Total latency (s)",
        lambda t: f"median {_num(t['latency_median_s'])}, p90 {_num(t['latency_p90_s'])}",
    )
    return "\n".join(lines)


def eval_md_section(
    totals: dict[str, dict[str, Any]],
    *,
    model: str,
    api: str,
    date: str,
    commit: str,
    questions_file: str,
    index: str,
    judge: str,
) -> str:
    """The block appended to docs/EVAL.md. Every number carries split, model, date and commit."""
    splits = ", ".join(totals)
    return (
        f"\n## Eval v2: {splits} split, {model}, {date}\n\n"
        f"- **Split(s):** {splits}\n- **Model:** {model}\n- **Date:** {date}\n"
        f"- **Commit:** `{commit}`\n- **API:** {api}\n- **Index:** {index}\n"
        f"- **Questions file:** `{questions_file}`\n- **Citation judge:** {judge}\n"
        f"- **Command:** `python scripts/eval_v2.py` (see the script's --help)\n\n"
        f"{markdown_table(totals)}\n"
    )


def spotcheck_rows(
    items: Iterable[QuestionV2],
    rows: list[dict[str, Any]],
    runs: dict[str, dict[str, Any]],
    seed: int,
    size: int = SPOTCHECK_SIZE,
) -> list[dict[str, str]]:
    """A seeded sample of `size` judgeable answers, one line per citation, for a human."""
    by_id = {q.id: q for q in items}
    candidates = [
        r
        for r in rows
        if r["answer_kind"] == "answer" and r["cited_ids"] and r["expect"] != "moodle"
    ]
    picked = random.Random(seed).sample(  # noqa: S311 - a reproducible sample, not crypto
        candidates, min(size, len(candidates))
    )
    out: list[dict[str, str]] = []
    for r in sorted(picked, key=lambda x: x["id"]):
        run = runs[r["id"]]
        sources = {s["id"]: s for s in run.get("sources") or []}
        verdicts = {v["id"]: v["verdict"] for v in r["judge"]}
        for cid in r["cited_ids"]:
            source = sources[cid]
            if source.get("kind") != "doc":
                continue
            out.append(
                {
                    "id": r["id"],
                    "split": r["split"],
                    "question": by_id[r["id"]].question,
                    "answer": run.get("answer", ""),
                    "citation_id": cid,
                    "source_title": source.get("title", ""),
                    "source_url": source.get("url", ""),
                    "source_snippet": source.get("snippet") or "",
                    "judge_verdict": verdicts.get(cid, ""),
                    "human_supported": "",
                    "human_note": "",
                }
            )
    return out


def write_spotcheck(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=SPOTCHECK_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def score_spotcheck(path: Path) -> dict[str, Any]:
    """Read a filled spot-check sheet: human precision and agreement with the judge."""
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    labels = {"yes": "supported", "no": "not_supported"}
    decided = [r for r in rows if r["human_supported"].strip().lower() in labels]
    human_yes = sum(r["human_supported"].strip().lower() == "yes" for r in decided)
    both = [r for r in decided if r["judge_verdict"] in ("supported", "not_supported")]
    agree = sum(labels[r["human_supported"].strip().lower()] == r["judge_verdict"] for r in both)
    return {
        "citations": len(rows),
        "answers": len({r["id"] for r in rows}),
        "human_decided": len(decided),
        "human_unsure_or_blank": len(rows) - len(decided),
        "human_precision_pct": _pct(human_yes, len(decided)),
        "judge_agreement_pct": _pct(agree, len(both)),
        "judge_compared": len(both),
    }
