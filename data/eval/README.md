# Evaluation questions

- `questions.jsonl`: the original 25 team-written questions. Kept as a smoke set only; not used
  to report quality any more (`docs/ROADMAP.md`, "Rules for the evaluation").
- `questions_v2.jsonl`: question set v2 (ROADMAP A2), read by `scripts/eval_v2.py` (ROADMAP A3).
- `questions_v2_evidence.jsonl`: for every `answer` question, a verbatim quote from an indexed
  document (or from the registry row of a link-only source) that supports `expected_fact`.

## State of v2

Only a **dev** slice exists: 95 questions (`v2-dev-001` to `v2-dev-095`; 72 answer, 9 clarify,
8 abstain, 6 moodle), written by a scheduled Claude run (`author: claude-scheduled-run`) from the
documents in index release `index-2026-12-07`. They are all `review_status: draft` until a
teammate reads them. Prompts and retrieval may be tuned on this split.

The **test** split is still empty. It must be written by a teammate who does not tune prompts
(at least 50 questions, ROADMAP A2), and it is never read while changing prompts or retrieval.

## Line format

One JSON object per line:

```json
{"id": "v2-test-001", "question": "...", "expect": "answer", "expected_source_ids": ["SRC-ACAD-CAL"], "expected_fact": "...", "split": "test", "author": "<name>", "review_status": "draft"}
```

- `expect`: `answer`, `clarify`, `abstain` or `moodle`.
- `expected_source_ids`: registry ids from `data/sources/registry.csv`; required for `answer`,
  empty otherwise. Listing several ids means citing any one of them counts.
- `expected_fact`: what a correct reply says (for `answer`) or does (for the others).

Each `answer` question needs at least one evidence row per expected source:

```json
{"id": "v2-test-001", "source_id": "SRC-ACAD-CAL", "document_url": "<url of the indexed document>", "quote": "<words copied exactly from it>"}
```

Use `"document_url": null` for a link-only source; the quote is then the registry row's URL.

## Checking

```sh
python scripts/check_eval_evidence.py                          # structure only
python scripts/check_eval_evidence.py --db data/campuspilot.db # also finds every quote
```

`--db` takes any index database, for example the `campuspilot.db` asset of an `index-*`
release. A quote that is not found means the fact or the index changed: fix the question, never
loosen the quote. `apps/api/tests/test_questions_v2_file.py` runs the structural checks in CI.
