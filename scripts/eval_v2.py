"""Evaluation v2 (ROADMAP A3): per-split metrics over the v2 question set.

Usage (from the repo root):
    apps/api/.venv/bin/python scripts/eval_v2.py --check                # validate the file only
    apps/api/.venv/bin/python scripts/eval_v2.py --mock                 # offline, fake model
    apps/api/.venv/bin/python scripts/eval_v2.py --api http://127.0.0.1:8000   # local Gemma
    apps/api/.venv/bin/python scripts/eval_v2.py --api-url https://<render-host> --judge test-key
    apps/api/.venv/bin/python scripts/eval_v2.py --score-spotcheck data/eval/spotcheck-v2-...csv

Metrics per split: behaviour match, expected source cited, answers with no citation, citation
precision by a judge model (only with --judge test-key), time to first token and total latency.
Results go to data/eval/results-v2-<date>-<split>.json and a 20-answer human spot-check sheet to
data/eval/spotcheck-v2-<date>-<split>.csv (both gitignored). --append-eval-md adds the table to
docs/EVAL.md with the split, model, date and commit.

The `test` split is frozen: it runs only with --final, to report a result, never while tuning.
--mock runs the API in this process with the scripted fake model and the fixture demo index, with
.env ignored, so it makes no network request at all (this is what CI runs).
Hosted runs and the judge read TEST_LLM_PROVIDER / TEST_LLM_KEY (and optional TEST_LLM_JUDGE_MODEL)
from .env; the key is never printed. Moodle, mail and ASC content is never sent to the judge.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

import httpx  # noqa: E402

from campuspilot.evaluation import judge as judge_mod  # noqa: E402
from campuspilot.evaluation import scoring  # noqa: E402
from campuspilot.evaluation.client import SourceMapper, ask, known_source_ids  # noqa: E402
from campuspilot.evaluation.questions import (  # noqa: E402
    QuestionFileError,
    load_questions,
    select_split,
)

DEFAULT_QUESTIONS = ROOT / "data" / "eval" / "questions_v2.jsonl"
EVAL_MD = ROOT / "docs" / "EVAL.md"
HOSTED_ORIGIN = "https://iitb-campus-assistant.vercel.app"
PACE_SECONDS = 20.0  # free Groq allows about 8k tokens per minute
RETRY_WAIT_SECONDS = 65.0

# Mock mode: everything stays in this process and offline (no .env, no Moodle, no connectors).
MOCK_ENV = {
    "CAMPUSPILOT_MOCK_LLM": "true",
    "DEPLOY_MODE": "local",
    "INDEX_SOURCE": "local",
    "WEBMAIL_ENABLED": "false",
    "ASC_ENABLED": "false",
    "GCAL_ENABLED": "false",
    "LLM_FALLBACK_ENABLED": "false",
    "RATE_LIMIT_PER_MIN": "100000",
    "RATE_LIMIT_PER_DAY": "100000",
}
MOCK_UNSET = ("MOODLE_TOKEN", "MOODLE_ICAL_URL")


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip("'\"")
    return values


def test_key() -> tuple[str, str, str | None]:
    """(provider, key, judge model or None) from the environment or .env. Never printed."""
    env = read_env_file(ROOT / ".env")

    def get(name: str) -> str | None:
        return os.environ.get(name) or env.get(name) or None

    provider, key = get("TEST_LLM_PROVIDER"), get("TEST_LLM_KEY")
    if not provider or not key:
        print("TEST_LLM_PROVIDER and TEST_LLM_KEY must be set in .env.", file=sys.stderr)
        raise SystemExit(2)
    return provider, key, get("TEST_LLM_JUDGE_MODEL")


def commit_id() -> str:
    git = shutil.which("git")
    if git is None:
        return "unknown"
    try:
        out = subprocess.run(  # noqa: S603 - fixed git command, no user input
            [git, "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
        )
        return out.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def make_judge(enabled: bool) -> tuple[Any, str]:
    """A BYOK client used only for the citation judge, plus a label for the report."""
    if not enabled:
        return None, "none (citation precision not measured)"
    from campuspilot.config import get_settings
    from campuspilot.llm.byok import BYOKClient
    from campuspilot.llm.providers import get_provider

    provider_id, key, model = test_key()
    provider = get_provider(provider_id)
    if provider is None:
        print(f"Unknown TEST_LLM_PROVIDER {provider_id!r}.", file=sys.stderr)
        raise SystemExit(2)
    model = model or provider.answer_model
    return BYOKClient(provider, key, model, get_settings()), f"{provider.id} {model}"


def model_label(status: dict[str, Any], hosted: bool) -> str:
    if not hosted:
        return str(status.get("model") or "unknown")
    from campuspilot.llm.providers import get_provider

    provider_id, _, _ = test_key()
    provider = get_provider(provider_id)
    if provider is None:
        return provider_id
    return f"{provider.id} (router {provider.router_model}, answer {provider.answer_model})"


def run_questions(
    client: httpx.Client, api: str, questions: list, hosted: bool, judge: Any
) -> tuple[list[dict], dict[str, dict]]:
    mapper = SourceMapper(_db_path())
    rows, runs = [], {}
    for i, item in enumerate(questions):
        if hosted and i:
            time.sleep(PACE_SECONDS)
        print(f"asking {item.id} ({item.split})...", file=sys.stderr)
        run = ask(client, api, item.question)
        if hosted and run["error"] in ("HTTP_429", "RATE_LIMITED", "PROVIDER_RATE_LIMITED"):
            print("rate limited, waiting before one retry...", file=sys.stderr)
            time.sleep(RETRY_WAIT_SECONDS)
            run = ask(client, api, item.question)
        row = scoring.score_row(item, run, mapper)
        done = run["done"] or {}
        if judge is not None and judge_mod.judgeable(
            item.expect, row["answer_kind"], run["sources"]
        ):
            by_id = {s["id"]: s for s in run["sources"]}
            cited = [by_id[c] for c in row["cited_ids"]]
            row["judge"] = asyncio.run(
                judge_mod.judge_citations(judge, item.question, run["answer"], cited)
            )
        row["answer_chars"] = len(run["answer"])
        row["limitations"] = done.get("limitations", [])
        rows.append(row)
        runs[item.id] = run
    return rows, runs


def _db_path() -> Path | None:
    from campuspilot.config import get_settings

    return get_settings().campuspilot_db_path


def start_mock(tmp: Path):
    """Build the demo index in `tmp` and return a TestClient for the API (mock model)."""
    from campuspilot import config

    for name in MOCK_UNSET:
        os.environ.pop(name, None)
    os.environ.update(MOCK_ENV)
    os.environ["CAMPUSPILOT_DB_PATH"] = str(tmp / "eval.db")
    os.environ["CAMPUSPILOT_RAW_DIR"] = str(tmp / "raw")
    config.Settings.model_config["env_file"] = None  # never read the developer's .env
    config.get_settings.cache_clear()

    from fastapi.testclient import TestClient

    from campuspilot.ingestion import db
    from campuspilot.ingestion.demo import build_demo_index
    from campuspilot.main import create_app

    conn = db.connect(create=True)
    build_demo_index(conn, config.get_settings().campuspilot_raw_dir)
    conn.close()
    return TestClient(create_app())


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument(
        "--final", action="store_true", help="allow the frozen test split (only to report a result)"
    )
    parser.add_argument("--api", "--api-url", dest="api", default="http://127.0.0.1:8000")
    parser.add_argument("--mock", action="store_true", help="in-process API with the fake model")
    parser.add_argument("--judge", choices=["none", "test-key"], default="none")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--seed", type=int, default=0, help="spot-check sample seed")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "eval")
    parser.add_argument("--append-eval-md", action="store_true")
    parser.add_argument("--model-label", default=None, help="override the model name reported")
    parser.add_argument("--check", action="store_true", help="validate the question file only")
    parser.add_argument(
        "--score-spotcheck", type=Path, default=None, help="score a filled spot-check CSV and exit"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.score_spotcheck:
        print(json.dumps(scoring.score_spotcheck(args.score_spotcheck), indent=2))
        return 0
    try:
        questions = load_questions(args.questions, known_source_ids(include_demo=True))
    except FileNotFoundError:
        print(f"No question file at {args.questions}.", file=sys.stderr)
        return 2
    except QuestionFileError as exc:
        print(f"{args.questions} is not valid:\n{exc}", file=sys.stderr)
        return 2
    counts = {s: sum(q.split == s for q in questions) for s in ("dev", "test")}
    if args.check:
        print(
            f"{args.questions.name}: {len(questions)} questions valid "
            f"(dev {counts['dev']}, test {counts['test']})."
        )
        return 0
    if args.split in ("test", "all") and not args.final:
        print(
            "The test split is frozen. Pass --final only when reporting a result.", file=sys.stderr
        )
        return 2
    if args.mock and (args.append_eval_md or args.judge != "none"):
        print(
            "--mock numbers are not quality numbers: no --append-eval-md or --judge.",
            file=sys.stderr,
        )
        return 2
    selected = select_split(questions, args.split)
    if args.limit:
        selected = selected[: args.limit]
    if not selected:
        print(f"No questions in split {args.split!r}.", file=sys.stderr)
        return 2

    api = args.api.rstrip("/")
    hosted = not args.mock and not api.startswith(("http://127.0.0.1", "http://localhost"))
    with tempfile.TemporaryDirectory() as tmp:
        if args.mock:
            client, api = start_mock(Path(tmp)), ""
        else:
            headers = {}
            if hosted:
                provider, key, _ = test_key()
                headers = {"X-LLM-Provider": provider, "X-LLM-Key": key, "Origin": HOSTED_ORIGIN}
            client = httpx.Client(timeout=httpx.Timeout(180.0, connect=15.0), headers=headers)
        judge, judge_label = make_judge(args.judge == "test-key")
        with client:
            try:
                # /v1/ping wakes a sleeping Render instance (can take about a minute).
                wait = {} if args.mock else {"timeout": 120.0}  # TestClient takes no timeout
                client.get(f"{api}/v1/ping", **wait).raise_for_status()
                status = client.get(f"{api}/v1/status", **wait).json()
            except httpx.HTTPError:
                print(f"The API is not reachable at {api}. Start it first.", file=sys.stderr)
                return 1
            rows, runs = run_questions(client, api, selected, hosted, judge)

    model = args.model_label or model_label(status, hosted)
    totals = scoring.summarise_by_split(rows, judged=judge is not None)
    today, commit = date.today().isoformat(), commit_id()
    index = f"{status.get('index')} {status.get('index_version') or ''}".strip()
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"v2-{today}-{args.split}{'-mock' if args.mock else ''}"
    meta = {
        "api": api or "in-process (mock)",
        "model": model,
        "date": today,
        "commit": commit,
        "split": args.split,
        "index": index,
        "judge": judge_label,
        "questions_file": str(args.questions),
    }
    results = args.out / f"results-{stem}.json"
    results.write_text(
        json.dumps({"meta": meta, "totals": totals, "results": rows}, indent=2), encoding="utf-8"
    )
    sheet = args.out / f"spotcheck-{stem}.csv"
    scoring.write_spotcheck(sheet, scoring.spotcheck_rows(selected, rows, runs, args.seed))

    table = scoring.markdown_table(totals)
    print(f"{model} | {meta['api']} | {today} | commit {commit} | judge: {judge_label}\n")
    print(table)
    print(f"\nSaved {results}\nSpot-check sheet: {sheet}")
    if args.append_eval_md:
        section = scoring.eval_md_section(
            totals,
            model=model,
            api=meta["api"],
            date=today,
            commit=commit,
            questions_file=args.questions.relative_to(ROOT).as_posix()
            if args.questions.is_relative_to(ROOT)
            else args.questions.name,
            index=index,
            judge=judge_label,
        )
        with EVAL_MD.open("a", encoding="utf-8") as f:
            f.write(section)
        print(f"Appended the table to {EVAL_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
