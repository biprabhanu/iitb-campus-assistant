# Handover: current state

Last updated: 2026-12-17 (PRs #1–#19 reviewed; integration branch `pilot`; see `docs/ROADMAP.md`). Update this file at the end of every session (see `CLAUDE.md`).

## Post-course work (from 11 Dec 2026)

- Goal: a real pilot for IIT Bombay students. Plan and backlog: `docs/ROADMAP.md`.
- **17 Dec 2026:** Saanvi now leads the project, guided by Prof. Manjesh Kumar; Bipra has left.
  PRs #1–#19 (scheduled runs, 11–16 Dec) were reviewed; 17 are merged into the integration branch
  **`pilot`**. #11 (InstiApp) and #16 (ResoBin) are held until their live APIs are checked: both
  were written against API shapes that were never verified.
- Three merge conflicts were resolved on `pilot`: B1/B3 (backend tool calls now go through
  `_backend_call`, which records the debug trace), B2/C2 (the parser column is in the shared hit
  columns, so OCR hits are flagged on both search paths) and B3/E2 (Settings shows Feedback, then
  Developer). Two tests were added for the combinations.
- `pilot` at the time of the merge: `make test` passes (925 pytest, 68 Playwright). The Docker
  image is built by CI (no Docker daemon in the review session).
- `main` still equals `7828d83` and still deploys to Render and Vercel. `pilot` goes to `main`
  only when Saanvi approves.
- Workflow: scheduled runs branch from `pilot` and open PRs into `pilot` (see ROADMAP).
- Open questions: official slot-time table and credit rules (D1, F2); Moodle REST token (D3);
  IITB SMTP host and permission to send (F5); who grants institute permission before real users;
  moving the repo, Render and Vercel to Saanvi's accounts.

## Where the project is

| Stage | State |
|---|---|
| v1 local build (`MASTER_BUILD_PROMPT.md`) | Done. Local app with Gemma over the tunnel; acceptance check 96% expected behaviour, 75% expected source cited (`docs/EVAL.md`). |
| Fresh-clone demo fix and hostel-rules note | Done and pushed. |
| v1.1 deploy (`DEPLOY_MASTER_PROMPT.md`), Phase 0: contract | Done. `docs/CONTRACT.md` §10. |
| v1.1 Phase 1: backend, Moodle, infra, frontend | Done and pushed. |
| v1.1 Phase 2: integration on a local Docker container | Done. |
| v1.1 Phase 3: deploy to Render and Vercel | **Live, and the smoke test passes.** Two fixes came out of the live deploy (see below). A browser check of the Vercel UI is still to do. |
| v1.1 Phase 4: hosted acceptance, docs, final sweep, report | **Done** 2026-11-27: hosted acceptance 68% / 12% (`docs/EVAL.md`), placeholders filled, sweep clean, fresh clone passes, `docs/FINAL_REPORT.md`. Open: README Team names (owner), hosted prompt tuning. |
| v2 integrations (`INTEGRATIONS_BUILD_PROMPT.md`): Webmail, ASC, Google Calendar, local only | Phases 0 and 1 done; workers A–D merged into `main`. **Phase 2 in progress:** Webmail live and read-only (IMAP LOGIN = LDAP id + SSO access token; date-only search; `list_recent_mail`; mail questions use only mail tools). Google Calendar OAuth connected by the owner. Moodle is iCal-first. **Still to do:** owner sets `MOODLE_ICAL_URL` in `.env` (calendar target is the primary calendar, owner decision), then a live Moodle check and one Add. **ASC rebuilt and live** (CONTRACT §11.8): ASC Internal LDAP login, in-memory snapshot, 8 tools, personal tools only with local Gemma, grades never read. Live `make asc-check` 2026-11-27: 14 timetable slots, 8 current courses, registration closed, 5 profile fields, 0 fee rows (the fee leaf leads to a scholarship month picker, so no fee table), offered IE Autumn 2026 empty (not published; Autumn 2025 parses 34). ASC needs a browser User-Agent and the menu Referer. Not yet mapped live: crsedetail, Prereq, newallCourse, academic standing. Hosted Settings now mirrors local, with a local-only Connectors guide. Then Phase 3 docs and report. |

Git: CI (api, web, docker) is green. The only untracked item is `.vscode/`; leave it alone. More
than one Claude session pushes to `main`, so `git fetch` before you assume your copy is current.

## Live deployment

- UI (Vercel): https://iitb-campus-assistant.vercel.app
- API (Render, free plan, Singapore, Docker): https://campuspilot-api-mve5.onrender.com
  - The Render service is `campuspilot-api` and auto-deploys from `main`.
  - Vercel builds `apps/web` from `main`.
- Checked 2026-11-27:
  - `/v1/status` reports `deploy_mode: hosted`, `index: release` and `index_version:
    index-2026-11-26`.
  - The CORS preflight from the Vercel origin returns 200 with the right allow-origin.
  - `make smoke-hosted URL=<api> ORIGIN=<ui>` passes all 6 checks. Chat with the test Groq key
    gave a first token in 1.8 s with 1 citation.
- Fixes found during the deploy (commits `9e51fb4` and `c3a3382`, from another session):
  - Render's shared outbound IPs hit GitHub's unauthenticated API limit (403), so startup fell
    back to the fixture index. The fix: `INDEX_TAG` pinned in `render.yaml` downloads the release
    directly. **Bump `INDEX_TAG` in `render.yaml` after every new Build index release.**
  - Browser content blockers block cross-site URLs ending in `/health`, so the UI's wake check
    now pings `GET /v1/ping`. Render's health check still uses `/health`.

## v1.1 definition of done

| # | Item | Status |
|---|---|---|
| 1 | Welcome/key card | implemented_and_tested (local) |
| 2 | Streamed cited answer with the student's own key | implemented_and_tested on the live Render API (smoke test). A click-through in a browser on the Vercel UI is not yet recorded. |
| 3 | 401 MODEL_KEY_REQUIRED and friendly provider errors | implemented_and_tested |
| 4 | curl examples in `docs/API.md` | Written, with the live URL filled in. |
| 5 | Moodle kept in the browser, never sent to an LLM | implemented_and_tested. Moodle from Render not yet checked. |
| 6 | "Waking the server" UI | implemented_and_tested locally (container stop/start). Switched to `/v1/ping`. Not yet watched on a cold Render start. |
| 7 | Fresh clone and CI | CI green. Fresh-clone test in a temp folder not run yet. |
| 8 | Index built as a GitHub release, downloaded at startup | implemented_and_tested. Render loads `index-2026-11-26` (`index: release`). The release holds 44 documents and 337 chunks; `/v1/status` shows `sources_indexed: 9`. |
| 9 | Acceptance check on the live site, numbers in `docs/EVAL.md` | Done 27 Nov 2026: 68% behaviour, 12% expected source cited, TTFT median 1.8 s. Source citation on hosted is weak (many uncited answers); see `docs/EVAL.md`. |
| 10 | No secrets in Git or on the server | Sweep clean before every push so far. The final sweep, including Render logs with fake secrets, is not done. |

## Next steps, in order

The owner does every dashboard action. Give one step at a time and wait.

1. **Owner or Claude:** open https://iitb-campus-assistant.vercel.app in a browser. Check that:
   - the key card appears;
   - a Groq key saves and streams a cited answer;
   - Settings → Forget works.
   Also check the Render logs (the owner reads them from the dashboard) for no key, header value
   or message text.
2. **Claude, Phase 4:**
   - Add hosted support to `scripts/acceptance_check.py` (BYO headers read from `.env`
     `TEST_LLM_*`). Run it against the live API and append a "Hosted (Groq, own key)" section to
     `docs/EVAL.md`.
   - Measure questions per minute and per day on a free Groq key.
   - (Done) placeholders in `docs/API.md`, `docs/DEPLOY.md` and `docs/REPRODUCE.md` are filled.
   - Add a README "Live pilot" section (link, bring your own free key, privacy in 3 bullets) and
     a "Reproduce" link.
   - Run `scripts/moodle_check.py --api-url <api>` with the owner's Moodle credentials from
     `.env`, and report the result honestly. Moodle may not be reachable from Render.
   - Run the final §6 security sweep, then a fresh-clone test in a temp folder (`git clone`,
     `make setup`, `make test`, `docker build`).
   - Write the final report (40 lines or fewer): live links, the definition-of-done table,
     default models per provider, free-Groq expectations, hosted vs Gemma numbers, Moodle hosted
     status, and the 3 next steps.

## Facts worth knowing

- **Providers** (`apps/api/campuspilot/llm/providers.py`):
  - Groq is the default and the only provider tested. Router `openai/gpt-oss-20b`, answer
    `openai/gpt-oss-120b`, both probed live on 2026-11-26. The free tier allows about 1,000
    requests per day and 8,000 tokens per minute per model.
  - Gemini, OpenAI and OpenRouter are `not_tested` (no key available).
- **Hosted headers:** `X-LLM-Provider`, `X-LLM-Key`, `X-LLM-Model`, `X-Moodle-Token`,
  `X-Moodle-Ical-Url`. The server never accepts a base URL from the client.
- **Hosted limits:** 20 requests per minute and 400 per day per IP; request body up to 8 KB; 6
  history turns; 400 output tokens.
- **Index:** the `build-index.yml` workflow runs weekly and on dispatch, and publishes release
  `index-YYYY-MM-DD`. Render uses the tag pinned in `render.yaml` (`INDEX_TAG`). On any download or checksum failure the API falls back to the fixture demo
  index and reports `index: "fallback"`.
- **Docker image:** 115 MB. PyMuPDF is the optional `pdf` extra, because the hosted API never
  parses PDFs.
- **Test key:** lives only in the gitignored `.env` as `TEST_LLM_PROVIDER` and `TEST_LLM_KEY`. It
  is never set on Render or Vercel.
- **Hostel rules PDF:** scanned, with no text layer, so it is link-only. See `docs/SOURCES.md`.
- **Mock UI switches:** `?mockHosted=1`, `?mockError=CODE`, `?mockCold=1|fail`.
- **Playwright:** the smoke project only picks up `*smoke.spec.ts`. Screenshots run with
  `SCREENSHOTS=1`.
- **Past incidents** (details in `docs/BUILD_LOG.md`):
  - The owner once pasted the key into `.env.example`. It was moved before any commit, and the key
    is in no commit.
  - Stale `make`-spawned dev servers once kept ports 3000 and 8000 busy.

## v2 integrations: owner answers and what's still needed

- ASC: the internal portal (campus or VPN), a plain LDAP id + password form (no SSO redirect, no OTP). Live and working (CONTRACT §11.8).
- Webmail: IMAP over SSL at `imap.iitb.ac.in:993`; login is the LDAP id plus an SSO access token for Emails; read-only (`BODY.PEEK`).
- Mail is read only by the local Gemma. Personal ASC data is offered only to the local Gemma (`local_model` routing in `agent/orchestrator.py` and `agent/asc_intent.py`); cloud models get only the public ASC tools plus a refusal line. Grades are never read.
- ASC's fees leaf is a scholarship-payment month picker with no fee table, so the tool is labelled "Scholarship month view (ASC)", says there is no fee table and tells you to check dues on ASC. Syllabus comes from the `crsedetail.jsp` Description row (`newallCourse.jsp` is only a department picker); prerequisites come from the live Prereq table (rule strings such as "IE 611 OR EE 325").
- Live checks 2026-11-27 (`make asc-check`): 14 timetable slots, 8 current courses, registration closed, 0 fee rows, 6/6 profile fields, offered IE Autumn 2026 = 0 (not published; Autumn 2025 = 34). Moodle: iCal link set, `make moodle-check` connected, 2 deadlines in 14 days. One live Google Calendar Add on the primary calendar created the event; the second click returned `already_exists`. Fresh clone: `make setup`, `make test` (578 pytest, 59 Playwright), `docker build` and `make mock-dev` all pass with no `.env`.
- Google Calendar: before Phase 2 the owner creates a "Desktop app" OAuth client in their own Google account, saves it at
  `~/.campuspilot/google_client.json` (never in the repo, never pasted in chat), and creates a separate "CampusPilot test"
  calendar for live tests.
- In Phase 2 the owner logs in to webmail, ASC and Google through the app UI. Claude never sees their passwords or tokens.

## Owner's side tasks (not code)

- IE624 project submission form: GitHub link `https://github.com/biprabhanu/iitb-campus-assistant`.
- Project title: "CampusPilot: a cited AI assistant for IIT Bombay students".
- A PPT deck was offered and not yet requested. It needs the group name, member names and any
  slide limit from the owner.
