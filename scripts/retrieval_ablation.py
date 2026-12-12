"""Retrieval-only ablation, BM25 vs hybrid (ROADMAP B2). No LLM, no network.

    uv run --extra embed python ../../scripts/retrieval_ablation.py --db <index.db> \\
        --model-dir <folder> [--questions data/eval/questions.jsonl] [--split dev] [--k 6]

For every question with `expected_source_ids`, it runs `search_campus_docs` twice on the same
index and reports source hit@k (an expected source among the top k hits), MRR of the first
expected source, and mean search latency. Questions without expected sources (moodle, clarify,
abstain) are skipped. Report the split, the index version and the commit with every number.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))
os.environ["RETRIEVAL_MODE"] = "bm25"  # the hybrid run passes its embedder explicitly

from campuspilot.retrieval.embeddings import Embedder, OnnxEmbedder  # noqa: E402
from campuspilot.retrieval.tools import search_campus_docs  # noqa: E402
from campuspilot.schemas.tools import SearchCampusDocsInput  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_questions(path: Path, split: str | None) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return [
        q
        for q in rows
        if q.get("expected_source_ids") and (split is None or q.get("split") == split)
    ]


def run_mode(questions: list[dict], db: Path, k: int, embedder: Embedder | None) -> list[dict]:
    out = []
    for q in questions:
        start = time.perf_counter()
        hits = search_campus_docs(
            SearchCampusDocsInput(query=q["question"], k=k), db_path=db, embedder=embedder
        ).hits
        ms = (time.perf_counter() - start) * 1000
        ranked = [h.source_id for h in hits]
        expected = set(q["expected_source_ids"])
        first = next((i for i, s in enumerate(ranked, start=1) if s in expected), None)
        out.append({"id": q["id"], "rank": first, "sources": ranked, "ms": round(ms, 1)})
    return out


def summarise(results: list[dict]) -> dict:
    n = len(results)
    return {
        "n": n,
        "hit_at_k": sum(r["rank"] is not None for r in results) / n if n else 0.0,
        "mrr": sum(1 / r["rank"] for r in results if r["rank"]) / n if n else 0.0,
        "ms_mean": statistics.fmean(r["ms"] for r in results) if n else 0.0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--model-id", default="bge-small-en-v1.5")
    parser.add_argument("--questions", type=Path, default=REPO_ROOT / "data/eval/questions.jsonl")
    parser.add_argument("--split", default=None, help="only questions with this `split` value")
    parser.add_argument("--k", type=int, default=6)
    parser.add_argument("--json", type=Path, default=None, help="write per-question results")
    args = parser.parse_args(argv)

    questions = load_questions(args.questions, args.split)
    embedder = OnnxEmbedder(args.model_dir.expanduser(), args.model_id)
    bm25 = run_mode(questions, args.db, args.k, None)
    hybrid = run_mode(questions, args.db, args.k, embedder)
    rows = [("BM25", summarise(bm25)), ("Hybrid (BM25 + dense, RRF)", summarise(hybrid))]

    print(f"| Retrieval (k={args.k}) | n | Source hit@k | MRR | Mean search ms |")
    print("|---|---|---|---|---|")
    for name, s in rows:
        print(f"| {name} | {s['n']} | {s['hit_at_k']:.0%} | {s['mrr']:.2f} | {s['ms_mean']:.0f} |")
    print()
    for b, h in zip(bm25, hybrid, strict=True):
        if b["rank"] != h["rank"]:
            print(f"{b['id']}: BM25 rank {b['rank']} -> hybrid rank {h['rank']}")
    if args.json:
        args.json.write_text(json.dumps({"bm25": bm25, "hybrid": hybrid}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
