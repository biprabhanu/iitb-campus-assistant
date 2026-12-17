# CampusPilot pilot plan and consent text

**Status: draft for team sign-off.** No student outside the build team uses CampusPilot until every
gate in "Before the pilot starts" is met, including institute permission. This file is roadmap item
E3 (`docs/ROADMAP.md`).

CampusPilot is an IE624 student prototype. It is **not an official IIT Bombay service**.

## 1. Purpose

Find out whether a cited assistant over official IITB pages is useful to students, and where it
fails, before anyone builds on it. The pilot measures answer quality on real questions and checks
that the privacy design holds in real use. It does not try to grow the number of users.

## 2. Before the pilot starts (gates)

Each gate needs a named person and a date in the sign-off table (section 12).

| # | Gate | Owner | State on 13 Dec 2026 |
|---|---|---|---|
| G1 | Institute permission: use of the IIT Bombay name, the data handling in section 5, and a pilot with students. ASC stays out of the pilot (section 4) | Team, with the course instructor | Not requested yet |
| G2 | Team sign-off on this document | Bipra, Saanvi, Avyukth | Not given |
| G3 | Browser check of the live UI: the key card appears, a Groq key saves and streams a cited answer, Settings → Forget everything works | A team member | Not recorded (`docs/HANDOVER.md`, next step 1) |
| G4 | Render logs checked for no key, header value or message text, with a fake key | Bipra (dashboard) | Not done (`docs/HANDOVER.md`, item 10) |
| G5 | Where opted-in feedback and survey answers are kept, and who can read them (section 6) | Team decision | Open (roadmap item E2) |
| G6 | A team contact for questions, leaving and incidents (sections 8 and 10), written into the consent text | Team | Open |

Recommended but not a gate: merge the hosted citation work (roadmap item B1). On 27 Nov 2026 the
hosted site cited the expected source in 12% of the 25 team-written questions (`docs/EVAL.md`).

## 3. Who and how long

- **Size:** 20 to 30 students, invited by the team. No public sign-up link.
- **Mix (proposed):** at least two programmes (for example B.Tech. and M.Tech.) and at least two
  years, so the questions are not only from the build team's own year.
- **Length (proposed):** two weeks, then a short survey. The team may stop earlier (section 10).
- **Not invited:** anyone under 18, and anyone who would join only because a team member asked them
  as a favour (their answers say little about usefulness).

## 4. What participants use

| Part | In the pilot | Why |
|---|---|---|
| Hosted site (https://iitb-campus-assistant.vercel.app) with the student's own free Groq key | Yes | The only setup that needs no install and no course-server access |
| Moodle deadlines from the student's own calendar link | Optional | Read-only. Reaching Moodle from the hosted server has not been checked yet; if it fails the site says so |
| Gemini, OpenAI, OpenRouter keys | No | `not_tested`; Gemini's free tier may use prompts to improve Google's products |
| Webmail, ASC, Google Calendar connectors | No | Local app only, macOS only. ASC automation waits for institute confirmation that it is permitted |
| Local Gemma on the IEOR course server | No | The shared course server is not meant to serve a pilot |

## 5. What data goes where (hosted site)

| Data | Where it is kept | Where it is sent |
|---|---|---|
| AI key | In the student's browser: tab storage by default, or this browser until removed if "Remember on this device" is on | With each request to the CampusPilot API, which uses it once to call the provider. The API never stores, logs or caches it |
| Moodle calendar link | In the student's browser, as for the key | To the CampusPilot API, which uses it only to fetch the calendar from `moodle.iitb.ac.in` (redirects to other hosts are refused). Not stored |
| Moodle content (deadlines) | Shown in the browser | **Never sent to any AI provider.** The answer sentence is written by CampusPilot's own code |
| Questions, and up to 6 earlier turns of the same chat | Chat history in the student's browser | To the CampusPilot API and to the AI provider the student chose (Groq). Groq's own privacy terms apply |
| Excerpts of official IITB pages used for an answer | Public index on the server | To the AI provider, with the question |
| Server log line per request | Render's log storage | Chat requests: request id, model, mode, provider name, tool names, chunk ids, latency, error code. Other requests: path, status code, latency. **No message text, key, Moodle link, Moodle content or IP address** (the access log is off) |
| Client IP address | Server memory only, for the rate limit (20 requests per minute and 400 per day per IP) | Nowhere by CampusPilot. Render and Vercel, the hosting providers, may keep their own access logs; their terms apply |

The team receives none of the above. The only data the team sees is what a student chooses to send
(section 6).

## 6. What the team collects

- **Nothing automatically.** There are no accounts, no analytics and no server-side chat storage.
- **Feedback file (optional).** If roadmap item E2 (pull request #15) is merged, a student can rate an
  answer with a thumb, add a note, and export the ratings as a JSON file from Settings → Feedback.
  The file holds the question, answer and cited public sources for public answers. For Moodle
  answers it holds only the rating and the note. The student decides whether to send the file.
- **End-of-pilot survey (optional).** Proposed questions: how often you used it; one answer that
  helped; one answer that was wrong or missing; would you use it again (yes, maybe, no); anything that
  worried you about privacy.
- Gate G5 decides where feedback files and survey answers are kept, who can read them, and when they
  are deleted. Proposal: one folder that only the team can open, deleted one month after the pilot
  report, and never committed to this repository (the repository is public).

## 7. Consent text

The text below is shown to each invited student before they join, and they reply "I agree" to the
team contact. Fill in the two bracketed items before use.

> **CampusPilot pilot: what you are agreeing to**
>
> CampusPilot is a student project for the course IE624. It is not an official IIT Bombay service
> and is not endorsed by IIT Bombay. Its answers can be wrong or out of date. Always check the
> official page linked under each answer before you act on it.
>
> - You use your own free AI key (Groq). Your questions, and the parts of official IITB pages used to
>   answer them, are sent to Groq. Do not type anything private into a question (roll number,
>   passwords, health or money details, other people's information).
> - Your key and your optional Moodle calendar link stay in your browser. They are sent with each
>   request and used once; the CampusPilot server does not store or log them. Your Moodle deadlines
>   are never sent to any AI provider.
> - The team does not see your questions or answers unless you send them a feedback file or answer
>   the survey. Both are optional.
> - The pilot runs from [start date] to [end date]. You can leave at any time without giving a
>   reason; see "How to leave" below.
> - Questions, or something looks wrong: contact [team contact]. Do not post personal details in a
>   GitHub issue, because the repository is public.

## 8. How to leave

1. In CampusPilot open Settings and press **Forget everything**. This removes your key, your Moodle
   details and all chats from this browser. Do it on every browser you used.
2. Delete the key in the Groq console (API Keys). This stops the key from working anywhere.
3. If you no longer want the Moodle calendar link to work, export a new one in Moodle and do not
   share it; treat the old one as a password.
4. If you sent the team a feedback file or a survey answer, ask the team contact to delete it. The
   team deletes it and confirms.

## 9. What participants should expect

- **Slow first answer.** The free server sleeps when idle; the first request can take about a minute.
- **Shared limits.** The server allows 20 requests per minute and 400 per day per IP address. On a
  campus network many students may share one public IP address, and then they share this limit.
  Groq's free tier also has its own per-key limits.
- **Small index.** Answers come from a small set of official pages (9 sources in the index release checked on 27 Nov 2026).
  Outside it, CampusPilot says it could not verify and points to the right office.
- **Measured quality so far** (25 questions written by the build team, prompts tuned on them, so
  optimistic): hosted Groq 68% expected behaviour and 12% expected source cited on 27 Nov 2026;
  local Gemma 96% and 75% (`docs/EVAL.md`).

## 10. Stop rules and incidents

The team pauses the pilot (removes the invitation and tells participants) if any of these happens:

- a key, Moodle link or message text appears in any log or file it should not be in;
- Moodle content is found in a request to an AI provider;
- an answer cites a page that does not say what the answer claims, on a matter where acting on it
  could cost a student (fees, deadlines, rules), and the cause is not fixed within a day;
- the institute asks the team to stop.

On a key or link exposure: tell the affected students the same day, ask them to delete the key in
Groq and export a new Moodle link, fix the cause, and record what happened in `docs/BUILD_LOG.md`
without any personal details.

## 11. What the pilot reports

- Number of participants who joined and who left early (counts only).
- From feedback files: share of thumbs up, and the wrong or missing answers grouped by cause
  (retrieval, citation, routing, out of scope).
- Questions from real students that the index could not answer, as candidates for new sources.
- Every number states the date, the model and the commit, as the evaluation rules in
  `docs/ROADMAP.md` require. No participant is named in the report.

## 12. Open decisions and sign-off

Open decisions: G1 (institute permission), G5 (feedback storage), G6 (team contact), the pilot
length and dates (section 3), and the survey questions (section 6).

| Name | Role | Decision (agree / changes needed) | Date |
|---|---|---|---|
| Bipra | Repo owner; Render and Vercel dashboards | | |
| Saanvi | Team member | | |
| Avyukth | Team member | | |
| Course instructor or institute contact | Permission (G1) | | |
