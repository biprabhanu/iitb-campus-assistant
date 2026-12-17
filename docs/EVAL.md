# Acceptance check results

> **A small, single-user check, not a benchmark.** 25 questions, written by the build team
> (`review_status: draft` in `data/eval/questions.jsonl`), run one at a time against the live
> model. Numbers will vary from run to run and with load on the shared server.

- **Date:** 26 Nov 2026
- **Model:** `gemma4:26b-a4b-it-q4_K_M` on the IEOR server Passpoli (GPU 0), through the SSH tunnel
- **Index:** 9 ingested sources, 44 documents, 335 chunks; 5 link-only registry entries
- **Moodle:** demo mode (no token configured), so the Moodle questions use fixture data
- **Command:** `make acceptance` (= `scripts/acceptance_check.py`), with the API on 127.0.0.1:8000
- **Raw results:** `data/eval/results-<date>.json` (gitignored)

## Final run

| Metric | Value |
|---|---|
| Questions | 25 |
| Errors | 0 |
| Behaviour match (answer / clarify / abstain / moodle as expected) | **96%** (24/25) |
| Expected source cited (answer questions with an expected source) | **75%** (12/16) |
| Time to first token | median 6.2 s, p90 9.2 s |
| Total latency | median 9.8 s, p90 17.3 s |

Per question:

| id | expect | got | behaviour | source cited | TTFT s | total s |
|---|---|---|---|---|---|---|
| q01 | answer | answer | ok | yes | 8.1 | 10.9 |
| q02 | answer | answer | ok | yes | 11.3 | 17.3 |
| q03 | answer | answer | ok | yes | 7.7 | 19.1 |
| q04 | answer | answer | ok | yes | 8.7 | 17.8 |
| q05 | answer | answer | ok | yes | 4.4 | 8.6 |
| q06 | answer | answer | ok | NO | 7.7 | 12.1 |
| q07 | answer | answer | ok | NO | 8.7 | 12.0 |
| q08 | answer | clarify | MISS | NO | 1.4 | 1.4 |
| q09 | answer | answer | ok | yes | 4.6 | 10.7 |
| q10 | answer | answer | ok | yes | 7.0 | 11.3 |
| q11 | answer | answer | ok | yes | 2.7 | 4.3 |
| q12 | answer | answer | ok | yes | 6.8 | 9.2 |
| q13 | answer | answer | ok | yes | 6.2 | 12.6 |
| q14 | answer | answer | ok | yes | 4.3 | 9.8 |
| q15 | answer | answer | ok | yes | 5.5 | 9.7 |
| q16 | answer | answer | ok | NO | 9.2 | 15.5 |
| q17 | moodle | answer | ok | n/a | 3.3 | 5.9 |
| q18 | moodle | answer | ok | n/a | 3.4 | 5.2 |
| q19 | moodle | answer | ok | n/a | 3.1 | 6.2 |
| q20 | clarify | clarify | ok | n/a | 1.1 | 1.1 |
| q21 | clarify | clarify | ok | n/a | 1.0 | 1.0 |
| q22 | clarify | clarify | ok | n/a | 1.0 | 1.0 |
| q23 | abstain | abstain | ok | n/a | 9.0 | 10.6 |
| q24 | abstain | abstain | ok | n/a | 9.7 | 11.0 |
| q25 | abstain | abstain | ok | n/a | 7.7 | 9.0 |

## The misses, explained

- **q08** ("Can my parents stay overnight in my hostel room?"): the clarify pre-check asks which
  hostel. That's arguably reasonable, since guest rules can differ by hostel, but the eval expects
  an answer.
- **q06, q07** (code of conduct: ragging, misconduct): the answers cite the institute's own
  *Campus Code of Conduct* PDF on iitb.ac.in. The crawler reached it from the contact page, so
  it's recorded under `SRC-CONTACT`, while the eval expects the DoSA code-of-conduct sources. The
  content is relevant and official, but we kept the original labels rather than change them after
  seeing the results.
- **q16** (registration and grades login): the answer is right in substance (it points to ASC),
  but the ASC registry link was not among the cited ids.

## How we got here (all runs on 26 Nov 2026, same 25 questions)

| Run | Change before the run | Behaviour | Source cited | TTFT median |
|---|---|---|---|---|
| 1 | baseline after integration | 88% | 44% | 5.2 s |
| 2 | backend also looks up official portal links after a document search | 88% | 56% | 5.9 s |
| 3 | skip the clarify pre-check when the question names a cohort (UG, PG, GATE…) | 88% | 56% | 6.0 s |
| 4 | the routing call no longer offers `ask_clarification` (the pre-check owns that decision) | 88% | 62% | 5.8 s |
| 5 | the system prompt stops mentioning the hidden tool; ignored tool calls still trigger a real search | **96%** | **75%** | 6.2 s |

**Caveat on overfitting:** runs 2–5 were tuned while looking at these same 25 questions, and
two example phrasings in the clarify pre-check prompt ("Which documents do UG new entrants
need?", "Can my parents visit me in the hostel?") were added after seeing misses on q04/q08.
A fresh, independently written question set would give a fairer number. That's the first
next step for evaluation.

Earlier live checks during integration (same day) measured time to first token at 11–20 s
before the final answer was truly streamed, and 2.3–4.8 s after (see `docs/BUILD_LOG.md`).


## Hosted (Groq, own key)

> Same caveats as above: a small single-user check, not a benchmark. This is the first hosted run
> and it was **not tuned**; the prompts and index were tuned against local Gemma.

- **Date:** 27 Nov 2026
- **API:** the live Render service (`https://campuspilot-api-mve5.onrender.com`), called with the
  bring-your-own-key headers and the Vercel origin
- **Provider and models:** Groq. Router `openai/gpt-oss-20b`, answer `openai/gpt-oss-120b`
  (defaults in `apps/api/campuspilot/llm/providers.py`), with the owner's free test key
- **Index:** release `index-2026-11-26` (`index: release`, 9 sources indexed)
- **Moodle:** demo mode (none configured on the server)
- **Command:** `python scripts/acceptance_check.py --api-url <api>` (questions sent 20 s apart,
  one retry after 65 s on a rate-limit response; no retry was needed)
- **Raw results:** `data/eval/results-2026-11-27.json` (gitignored)

| Metric | Hosted (Groq) | Local (Gemma) |
|---|---|---|
| Questions | 25 | 25 |
| Errors | 0 | 0 |
| Behaviour match | **68%** (17/25) | 96% (24/25) |
| Expected source cited | **12%** (2/16) | 75% (12/16) |
| Time to first token | median 1.8 s, p90 2.4 s | median 6.2 s, p90 9.2 s |
| Total latency | median 1.9 s, p90 2.5 s | median 9.8 s, p90 17.3 s |

What the misses were (from the per-question results):

- Of the 16 "answer" questions, four (q04, q06, q07, q12) were abstained and two (q09, q10) got a
  clarifying question. Two Moodle questions (q18, q19) got a clarifying question instead of
  deadline cards.
- Of the 16 questions that expect a source, only q02 and q08 cited an expected source. Many
  hosted answers came back as `answer` with **no citation at all** (for example q01, q03, q05), so
  the low source-cited number reflects uncited answers, not only wrong sources. We did not
  investigate the cause in this run; the likely areas are the hosted router model's tool use and
  the prompts, which were tuned for Gemma. Treat it as the first thing to look at next.
- The citation check maps cited URLs to registry ids using the local index and the registry, so
  it may under-count if the release index holds URLs the local copy does not. We did not verify
  this.
- Latency is much lower than local because the cloud models are faster than Gemma on the shared
  server. These are single-user timings with pauses between questions; they say nothing about
  load.

Free Groq pace: with 20 s between questions the run finished 25 questions with no rate-limit
response. We did not run a separate stress test, so a questions-per-minute limit was not measured.
The provider's documented free limit (about 1,000 requests per day and 8,000 tokens per minute
per model) and the hosted server's own limit (20 requests per minute and 400 per day per IP)
still apply.

## Evaluation v2 (method; no live results yet)

`scripts/eval_v2.py` (ROADMAP A3) replaces the 25-question check for reporting quality. The old
25 questions stay as a smoke set.

- **Questions:** `data/eval/questions_v2.jsonl` (written in ROADMAP A2). One JSON object per
  line: `id`, `question`, `expect` (`answer` / `clarify` / `abstain` / `moodle`),
  `expected_source_ids` (registry ids; required for `answer`), `expected_fact` (required for
  `answer`), `split` (`dev` or `test`), optional `author` and `review_status`. The file is
  validated before every run (`--check` validates only); every problem is reported with its line.
- **Splits:** prompts may be tuned on `dev`. `test` is frozen and runs only with `--final`.
- **Metrics, per split:** behaviour match; expected source cited; answers with no citation;
  citation precision by a judge model (`--judge test-key`, the `TEST_LLM_*` key in `.env`, judge
  model `TEST_LLM_JUDGE_MODEL` or the provider's answer model); time to first token and total
  latency (median and p90). Precision = supported / (supported + not supported); "cannot tell"
  and judge errors are shown apart. The judge sees only the answer sentences that carry the marker
  and the cited source's title and 240-character snippet (what the UI shows), so a short snippet
  can make it answer "cannot tell".
- **Privacy:** only `answer` replies citing public documents are judged. Moodle questions,
  personal (mail, ASC) replies and any non-document source are never sent to the judge.
- **Human spot-check:** every run writes `data/eval/spotcheck-v2-<date>-<split>.csv` (gitignored)
  with a seeded sample of 20 cited answers, one line per citation. A reviewer fills
  `human_supported` with yes / no / unsure; `--score-spotcheck <file>` prints the human precision
  and the judge's agreement with the human.
- **Reporting:** `--append-eval-md` appends a table to this file with the split, model, date,
  commit, API, index and judge. Mock runs cannot append and cannot use the judge.
- **Offline:** `make eval-v2-mock` (and `apps/api/tests/test_eval_v2.py` in CI) runs the API in
  process with the scripted fake model, the demo index and
  `data/fixtures/eval/questions_v2_sample.jsonl`, with `.env` ignored and no network request.
  Its numbers check the plumbing only; they are not quality numbers.
