# CampusPilot roadmap: from course project to a real student pilot

Goal (decided 11 Dec 2026): a **real pilot for IIT Bombay students**. In order: a fair evaluation,
better answers, more sources, Windows and Linux support, the features promised in the pre-project
report. Work is done in 5 days (11–16 Dec 2026) by scheduled Claude sessions, one backlog item at a
time, each as a pull request that a human reviews.

**Phase 2 (from 17 Dec 2026).** Saanvi leads the project, guided by Prof. Manjesh Kumar. The 11–16 Dec
runs produced PRs #1–#19; 17 of them were reviewed and merged into the integration branch `pilot`
on 17 Dec (#11 InstiApp and #16 ResoBin are held, see C6 and C7). Section F below holds the
end-goal features: approve-before-send mail, a CP-SAT elective optimiser, a planner/executor agent,
fine-tuned retrieval and a reranker, and measured held-out numbers.

Baseline on 11 Dec 2026 (commit `7828d83`): 581 backend tests pass on Linux. Local Gemma 96% / 75%
on the 25 team-written questions; hosted Groq 68% / 12% (`docs/EVAL.md`). Index: 9 sources,
44 documents, 335 chunks.

## How scheduled runs work

The owner (Bipra) agreed on 11 Dec 2026 that this work arrives as pull requests on branches,
not as pushes to `main`. Every rule in `CLAUDE.md` still applies (no co-author or "Generated
with" lines, stage specific paths, `make test` and the security sweep before every push, never
force-push, never touch dashboards or Passpoli).

1. `git fetch`, then branch from the latest **`pilot`** (not `main`): `auto/<item-id>-<short-name>`.
   Open the PR with base `pilot`. `pilot` is merged into `main` only by a human.
2. Choose the work: `gh pr list --state open` first. An item that already has an open PR
   (branch `auto/<item-id>-*`) is taken. If an open auto PR has review comments asking for
   changes, address those on its branch before starting anything new. Otherwise take the first
   item below that is `todo`, has no open PR and has no unmet blocker. Do not edit the status
   column in auto PRs (that causes merge conflicts); the open PR is the status. Humans update the
   column when they merge.
3. Do the smallest complete slice of it: one item, or one clearly named part of one, per run.
4. `make test` must pass. Add tests for every new behaviour. Never weaken or delete a test to
   make it pass.
5. Open a PR with: what changed, how it was tested (with commands), numbers before and after
   when an eval applies, status words from `CLAUDE.md`, and anything left undone.
6. Never push to `main` or `pilot`, never merge, never touch secrets, Render or Vercel settings, and never
   send any request to ASC, webmail or Moodle (offline fixtures only). Public IITB pages may be
   fetched politely through the existing ingestion code (robots.txt, 1 request per 2 s per host).
7. If an item is blocked, say so in the PR or in a comment on the tracking issue and move on.
8. New sources (C1, C4, C5) are proposed, not ingested. A run adds the rows to
   `data/sources/registry.csv` with handling `needs_review`. It checks each host's robots.txt
   and sends one HEAD request per URL through the existing `Fetcher`, then lists the rows in the
   PR: id, URL, issuer, tier, robots result and HTTP status. Saanvi approves rows in that PR.
   A row is switched to `ingest` only after she approves it.
9. InstiApp and ResoBin (C6, C7): scheduled runs use offline fixtures only and never call their
   servers. A team member does the one live check.

## Rules for the evaluation (so the numbers mean something)

- The question set is split into **dev** (prompts may be tuned on it) and **test** (frozen; run
  only to report results, never read while changing prompts or retrieval).
- Every reported number states the split, the model, the date and the commit.
- The old 25 questions stay as a smoke set. They are not used to report quality any more.

## Backlog

Status: `todo`, `in_progress`, `in_review`, `done`, `partial`, `held`, `blocked`. **H** = needs a human.
`done` = merged into `pilot` with offline tests; anything still needing a live check says so.

### A. Foundations (day 1)

| ID | Item | Done when | Blockers | Status |
|---|---|---|---|---|
| A1 | Cross-platform runner: a `scripts/run.py` with `setup`, `dev`, `mock-dev`, `test` that works without `make` or a POSIX shell; secrets already use `keyring` (Windows Credential Manager, Linux Secret Service), so check every remaining macOS-only path (`open`, `pgrep`, `ssh -fN`) and document the Windows and Linux equivalents | `python scripts/run.py test` passes on Linux in CI; CI gets a `windows-latest` job for the API tests; README "How to run" covers Windows | H: Saanvi runs `mock-dev` on her Windows laptop once | done (#1; Windows laptop check pending) |
| A2 | Held-out question set v2: 150+ questions over the registry, labelled answer / clarify / abstain / moodle, each with expected source ids and an expected-fact note; `split: dev` or `split: test` | File `data/eval/questions_v2.jsonl`; a test checks the schema and that every source id exists | H: at least 50 questions written by a teammate who does not tune prompts (Avyukth or Saanvi) | partial (#18: 95 dev questions; test split needs a teammate) |
| A3 | Evaluation v2 script: per-split metrics (behaviour, expected source cited, citation precision by a judge model plus a 20-answer human spot-check, latency), JSON results, a table appended to `docs/EVAL.md` | `scripts/eval_v2.py` runs on the mock model offline in CI; live runs need a key | Live runs: H key in `.env` | done (#2; live run needs a key) |

### B. Answer quality (days 2–3)

| ID | Item | Done when | Blockers | Status |
|---|---|---|---|---|
| B1 | Hosted citations: find why Groq answers come back uncited (router not calling the search tool, or the answer model dropping `[S1]` markers); enforce "search before answering" and "cite or regenerate once, else abstain" for every provider | Hosted, dev split: expected source cited ≥ 60%, behaviour ≥ 85%; then one test-split run reported | H: Groq key for live runs | done (#3; live numbers need a key) |
| B2 | Hybrid retrieval: BM25 plus small CPU embeddings (for example bge-small through ONNX), fused by reciprocal rank fusion; keep BM25-only as a switch | Ablation table (BM25 vs hybrid) on the dev split; hosted Docker image still fits the free Render plan | none | done (#4; dev ablation pending) |
| B3 | Per-question trace view in the local UI (tools called, chunks retrieved, scores) to debug misses | Visible behind a debug toggle; Playwright test | none | done (#5) |

### C. Sources (days 2–4)

| ID | Item | Done when | Blockers | Status |
|---|---|---|---|---|
| C1 | Source expansion batch 1: UG and PG rule books, fee and scholarship pages, academic calendar PDFs, IEOR department pages, library, hospital; proposed as registry rows with tier and handling | Registry PR with a table of each new source, its issuer and why it is official; ingest dry-run output | H: Saanvi approves each row (tier and permission to index) | done (#7) |
| C2 | OCR for scanned PDFs (Tesseract via OCRmyPDF) so the hostel rules become citable; OCR text is marked "from a scan, verify against the PDF" in source cards | Hostel-rules questions answered with citations in the dev split | none | done (#6) |
| C3 | Change report on re-ingest: which documents changed hash since the last index release | Printed by the weekly GitHub Action | none | done (#8) |
| C4 | Department websites: one registry row for each academic department, centre and school, taken from the official IIT Bombay list of departments. Issuer is the department, tier 1, pages on the department's own iitb.ac.in host only. Rows already proposed in C1 (IEOR) are skipped | Registry PR with the proposal table (rule 8). A test shows `get_official_link` finds a department by its name and by its short name (for example "Mechanical" and "ME") | H: Saanvi approves rows in the PR before any is set to `ingest` | done (#9) |
| C5 | Club and student-body pages on IIT Bombay domains only: Gymkhana councils, clubs and cells, hostel councils, and the iitb.ac.in pages of festivals. Tier 2 (student-body guidance), below the offices. No external domains (decided 12 Dec 2026) | Registry PR with the proposal table (rule 8). Each row's issuer names the body | H: Saanvi approves rows in the PR before any is set to `ingest` | partial (#10, slice 1) |
| C6 | InstiApp public data, read-only and without login: events, bodies (clubs) and, if public, mess menus. A small client with a cache and a polite rate limit, new tools, and cards that cite insti.app as tier 2 | Tools, fixtures and tests. No live request in CI | Live check: H (a team member runs it once and confirms InstiApp's terms allow this use) | held (#11: confirm the live API first) |
| C7 | ResoBin public data, read-only and without login: course reviews and resources, only if they are available without logging in. If every endpoint needs a login, report the item as blocked and stop | Tools, fixtures and tests. No live request in CI | Live check: H (as for C6) | held (#16: confirm the live API first) |

### D. Features promised in the pre-project report (days 3–5)

| ID | Item | Done when | Blockers | Status |
|---|---|---|---|---|
| D1 | Elective feasibility checker, deterministic: slot clashes from official slot timings, prerequisites from ASC course details, semester credit limit; the model only explains the result | Tool + fixtures + tests for clash, missing prerequisite and credit overflow | H: confirm the official slot-time table and the credit limit rule | partial (#19: core only; tool and real slot table pending) |
| D2 | Deadlines from PDF attachments in mail (local only): extract PDF text, keep only events whose evidence sentence occurs verbatim, add on click as today | Fixture mails with PDF attachments; tests | none | done (#12; live check pending) |
| D3 | Moodle course-file download (local only, read-only, rate-limited, into a folder the student picks) | Fixture-based tests; no live Moodle request in CI | H: a Moodle REST token for one live check (the iCal link cannot download files) | done (#13; live check needs a token) |
| D4 | InstiApp and ResoBin account linking (after C6 and C7): sign in with IITB SSO, local only. Personal data (followed events, saved courses) goes only to the local Gemma model, as for mail and ASC | SSO flow, tools, fixtures and tests. No live request in CI | H: a team member registers the OAuth client; institute permission before real students use it (see Human-only items) | blocked (needs C6 and C7) |

### E. Pilot readiness (day 5, then ongoing)

| ID | Item | Done when | Blockers | Status |
|---|---|---|---|---|
| E1 | Prompt-injection test suite: hostile text inside pages, mails and PDFs must not trigger tool calls or change answers | 20+ adversarial fixtures in CI | none | done (#14) |
| E2 | Pilot feedback: thumbs up/down with an optional comment, kept in the browser and exported only if the student chooses to | UI + docs | H: decide where opted-in feedback is stored | done (#15) |
| E3 | Pilot plan and consent text: 20–30 students, what data goes where, how to leave | `docs/PILOT.md` | H: team sign-off; institute permission (below) | in_review (#17: team sign-off) |

### F. End-goal features (phase 2, from 17 Dec 2026)

Order matters: F1 first, because every later claim needs a number. Nothing in F is "done" until its
eval or test proves it; a feature that does not beat the baseline on the dev split is not shipped.

| ID | Item | Done when | Blockers | Status |
|---|---|---|---|---|
| F1 | Eval harness wiring for phase 2: one command runs the dev split (and, separately, the frozen test split) for a given model and retrieval mode, writes JSON, and appends a dated table to `docs/EVAL.md` | `scripts/eval_v2.py --split dev --retrieval bm25\|hybrid` runs offline on the mock model in CI | Live runs: H key in `.env` | todo |
| F2 | Elective optimiser with OR-Tools **CP-SAT**: choose courses to maximise the student's preference score subject to no slot clash, prerequisites met (D1), credit limits and required-course rules; return the top 3 timetables with the binding constraints explained. The model only explains the result. | Solver module + tool + fixtures; tests for clash, missing prerequisite, credit cap, infeasible input (explains why) and an exact optimum on a small case; solve time under 2 s on a full-semester fixture | H: official slot-time table and credit rules (fixture until then) | todo |
| F3 | Fine-tuned retrieval embeddings: generate question–passage pairs **from the corpus only** (never from the test split), fine-tune bge-small with a contrastive loss on CPU, export ONNX, keep the base model as a switch | Dev-split ablation table (BM25, hybrid-base, hybrid-finetuned) in `docs/EVAL.md`; the fine-tuned model ships only if it wins on dev | none | todo |
| F4 | Cross-encoder reranker (bge-reranker-base, ONNX) over the top 20 fused candidates, keeping 8; local mode first | Dev ablation with and without reranker; added latency reported; off by default in hosted until measured | none | todo |
| F5 | Approve-before-send mail (local only): the model drafts a reply or new mail; the student edits it and clicks **Send**; SMTP over TLS with the same IITB login; never sends without the click; draft and send are logged locally; rate-limited | Fake SMTP server tests (sent only after approval, nothing on cancel, recipient allowlist from the thread, injection text in a mail cannot trigger a send); Playwright test of the approval card | H: confirm the IITB SMTP host and that sending through it is allowed; Prof. Manjesh Kumar sign-off before any pilot user sends mail | todo |
| F6 | Planner/executor agent: a planner splits multi-part questions into steps, executors run the existing tools, a verifier checks every sentence has a citation before the answer is shown; single-step questions keep today's fast path | Dev split: multi-part questions improve on behaviour and citation with no loss on single-part ones; latency reported. If it does not win, it is not shipped and is not called "multi-agent" | F1 | todo |
| F7 | Measured held-out result: run the frozen test split once per shipped configuration and record it | Numbers in `docs/EVAL.md` with split, model, date and commit | H: test-split questions (A2), a live key | todo |

## Human-only items (no scheduled run can do these)

- **Repository and deploys:** the repo, Render and Vercel are under Bipra's accounts; Bipra has
  left the project. Move them to Saanvi (repo transfer or fork, keeping Bipra credited) before
  real users depend on them. `main` auto-deploys to the live site.
- **Keys:** set them yourselves in `.env` (local) or in Render's environment settings. Never paste
  a key into the chat or into a file in the repo.
- **IEOR GPU server:** live Gemma evaluation runs need the SSH tunnel on a team member's machine.
  The shared course server is not meant to serve a campus-wide pilot; decide on a serving plan
  before the pilot grows.
- **Institute permission before real users:** automated ASC access (the pre-project report said
  it would be enabled only after the institute confirms it is permitted), use of the IIT Bombay
  name, and data handling. Google OAuth apps stay limited to 100 test users until Google verifies
  them.

## Not planned yet

- **Fine-tuning the answer or router model.** Retrieval is fine-tuned in F3 because its training
  pairs can come from the corpus. A router or answer model needs logged, consented pilot data
  first.
- Mobile apps, accounts, multi-campus support.
