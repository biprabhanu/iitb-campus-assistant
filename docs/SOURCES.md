# Sources

CampusPilot answers only from the pages listed here. The list lives in
[`data/sources/registry.csv`](../data/sources/registry.csv), which is the only copy. The audit
of each row (checked 2026-11-26) is in [`data/sources/AUDIT.md`](../data/sources/AUDIT.md).

Handling values: `ingest` means fetched, parsed and searchable. `link_only` means the app shows the
official link but never fetches the content. `needs_review` marks a proposed row that a human has
not approved yet: it is never fetched, indexed or offered as a link (see "Proposed sources" below).
`blocked` is not used by any row today.

## Source table

Counts are indexed documents and chunks from the audit. A "document" is a page or a same-host PDF one level deep.

| ID | Title | Issuer | Tier | Handling | Reason | Docs / chunks |
|---|---|---|---|---|---|---|
| SRC-ACAD-CAL | Academic Calendar and Timetable | Academic Office | 1 | ingest | Public calendar and timetable pages and PDFs (one PDF had no text) | 10 / 70 |
| SRC-UG-ENTRANTS | Information for UG New Entrants 2026-27 | Academic Office | 1 | ingest | Audience limited to `ug_entrants_2026_27`. Four linked PDFs returned 404 and four had no text | 18 / 145 |
| SRC-PG-PHD-ENTRANTS | Information for PG/Ph.D. New Entrants 2026-27 | Academic Office | 1 | ingest | Title and cohort confirmed. Audience `pg_phd_entrants` | 6 / 23 |
| SRC-DOSA-RULES | Code of Conduct (DoSA web page) | Dean of Student Affairs | 1 | ingest | Official DoSA page | 3 / 19 |
| SRC-DOSA-CODE-PDF | Code of Conduct (PDF) | Dean of Student Affairs | 1 | ingest | Official text PDF | 1 / 8 |
| SRC-HOSTEL-RULES | Hostel Rules and Regulations (PDF) | DoSA / Hostel authority | 1 | ingest | Back to ingest with OCR (roadmap C2). The PDF is scanned with no text layer; its 3 pages are read by Tesseract and every card says "From a scan, verify against the PDF". Was link_only in v1 | 0 / 0 (until the next index build) |
| SRC-STUDENT-AFFAIRS | Student Affairs Office | Student Affairs Office | 1 | ingest | Official office page. One linked PDF returned 404 | 2 / 11 |
| SRC-CONTACT | Contact Us | IIT Bombay | 1 | ingest | Institute contact page (text only) | 2 / 23 |
| SRC-GYMKHANA | Students' Gymkhana | Students' Gymkhana | 2 | ingest | Student body. Never outranks tier 1. No robots.txt (404), nothing disallowed | 1 / 8 |
| SRC-HOSTEL-FAQ | Hostel FAQs and Guidelines | Hostel Affairs Council | 2 | ingest | Secondary guidance from a student body. Answers come from the page's FAQ data | 1 / 28 |
| SRC-UGWIKI-HOME | UG Wiki (UGAC) | Undergraduate Academic Council (UGAC) and Student Support Services | 2 | link_only | Added 12 Dec 2026 at Saanvi's request. Home page is a table of contents, so link only | 0 / 0 |
| SRC-UGWIKI-BOOKLET | UG Wiki Course Booklet (UGAC) | UGAC and Student Support Services | 2 | ingest | Student-council guide: registration, minors, honours, tagging, research, FAQs. robots.txt allows all. Never outranks tier 1 | 1 / 31 (test ingest, 12 Dec 2026) |
| SRC-UGWIKI-NPTEL | NPTEL Course Registration Guide (UG Wiki) | UGAC and Student Support Services | 2 | ingest | Student-council guide to NPTEL/SWAYAM credit | 1 / 11 (test ingest, 12 Dec 2026) |
| SRC-SSS-MINOR-GUIDE | Minor Info Guide (Student Support Services) | Student Support Services (SSS) | 2 | ingest | Google Doc (outside iitb.ac.in, added at Saanvi's request) read through its plain `mobilebasic` view. It is an index of department-wise minor documents; 10 of those are Drive files whose download URLs robots.txt disallows, so only the index is indexed | 1 / 2 (test ingest, 12 Dec 2026) |
| SRC-ASC | Academic Systems Portal (ASC) | Academic Systems | 1 | link_only | Login portal. Link only, no content fetched | 0 / 0 |
| SRC-MOODLE | Moodle | IIT Bombay | 1 | link_only | Login portal. Data is read only through the Moodle API tools, not by crawling | 0 / 0 |
| SRC-SUPPORT | IIT Bombay Support Portal | IIT Bombay services | 1 | link_only | Hostel maintenance and IT ticket portal. Link only | 0 / 0 |
| SRC-INSTIAPP | InstiApp Campus Map | InstiApp | 2 | link_only | Third-party student app. Link only | 0 / 0 |

**Totals (audit, 2026-11-26):** 9 rows `ingest` with 44 documents and 335 chunks indexed. Six extra
PDFs failed text extraction (scanned or empty) and are stored as `failed`, never indexed. 5 rows
`link_only`, 0 `blocked`, 0 `needs_review`.

## Known limitations

- **Scanned PDFs are read by OCR (roadmap C2).** `SRC-HOSTEL-RULES`
  (`hostelrulesregulations.pdf` on dosa.iitb.ac.in) is page images only, so v1 kept it as
  `link_only`. Ingestion now renders a page that has images but no text layer at 300 dpi and reads
  it with the Tesseract CLI (`apps/api/campuspilot/ingestion/ocr.py`), when `tesseract` is on PATH
  and `CAMPUSPILOT_OCR` is not `false`. The document's parser is then `pymupdf+ocr`.
  - **What the user sees:** hostel-rules answers can cite the official PDF by page. OCR can misread
    words, so the source card, the citation preview and the evidence block given to the model all
    say "From a scan, verify against the PDF".
  - **Without Tesseract** (it is optional), scanned pages give no text and the PDF is stored as
    `failed`, as in v1. The index build workflow installs `tesseract-ocr`. Locally:
    `brew install tesseract` (macOS), `sudo apt-get install tesseract-ocr` (Debian/Ubuntu) or the
    UB Mannheim installer (Windows).
- **Other scanned or empty PDFs.** Six linked PDFs on ingested pages had no text in the
  2026-11-26 audit (see the totals above). Those that are scans are read by OCR at the next index
  build; truly empty ones stay `failed` and are never indexed.

## How we fetch responsibly

- **Identify ourselves.** Every request sends the User-Agent `CampusPilot-student-prototype (IE624 course project)`.
- **Respect robots.txt.** It is read once per host and cached. A rule that disallows a path skips that
  fetch and marks the source as blocked by robots. A missing robots.txt (404) allows everything. The
  audit found no rule that excludes the fetched paths.
- **Go slowly.** At most one request every 2 seconds per host. `make ingest` is slow on purpose.
- **Follow PDFs one level deep.** Only PDFs linked from the source page, on the same host, are fetched.
  At most 25 PDFs per source. Each response is capped at 30 MB.
- **Store and reuse.** Raw downloads are kept in `data/raw/` (gitignored). `make reindex` rebuilds the
  index from them without fetching again.
- **Retry only on network trouble.** If a page fails from the Mac with a network-style error, the
  fetcher may retry it through an SSH alias named `passpoli`. Robots-blocked pages are never retried.
- **Stay inside the approved list.** Only `ingest` rows are fetched. Pages that only need a login
  (ASC, Moodle, Support) are never crawled.

## Department, centre and school sites (roadmap C4)

32 rows, one per academic department (16), academic centre (13) and
school (3) on the official list of academic units, <https://www.iitb.ac.in/academic-units>
(checked 12 Dec 2026). IEOR is not repeated here because roadmap C1 proposes it. Each row is
tier 1, its issuer is the unit itself, and its URL is the unit's own iitb.ac.in host as linked
from that list. MEMS is the one exception: the list links `https://www.iitb.ac.in/mems/en`.
Service centres (CC, CDEEP, PPCCLT, WMC, ASC) and the Makerspace are not departments, centres or
schools, so they are not proposed. The rows were proposed as `needs_review` and approved by Saanvi
on 12 Dec 2026 as `link_only`: `get_official_link` offers the unit's official link, and nothing on
those sites is fetched or indexed (ingestion only sends a reachability HEAD). Three sites could not
be reached from the cloud session on 12 Dec 2026 (HSS: TLS certificate error; C-TARA: proxy error;
ADCPS: the site answered 502); their links are still offered, as the official list gives them.

The notes column holds the unit's name and the short names that the official list or the unit's
own host name gives (for example "ME" for `www.me.iitb.ac.in`, "HSS", "C-MInDS"), so a student can
ask by either. A short all-capitals code is matched even when it is also an English stopword
("ME", "IT"); in lower case, "me" is still ignored.

## Authority rule

- **Tier 1 beats tier 2.** Tier 1 is the office responsible for the topic (Academic Office,
  DoSA, Student Affairs). Tier 2 is student-body guidance (Gymkhana, Hostel Affairs Council) and
  third-party apps (InstiApp). In search, tier-1 results get a 1.25 score boost.
- **Authority is topic-specific.** A tier-2 page can be the best source for something a tier-1
  office does not publish, such as a student-run FAQ.
- **Conflicts are shown, not picked silently.** When sources disagree, the answer should show both
  and point to the responsible office. The ranking boost is the code-level mechanism. Nothing in
  the code silently drops the lower-tier source.
- **Student-body pages never override an office.** This is the rule behind the tier 2 label.

## Proposed sources (`needs_review`)

New sources arrive as proposals (roadmap rule 8). A pull request adds the rows to the registry with
handling `needs_review`; Saanvi approves each row (tier and permission to index) in that pull
request, and only then is the row switched to `ingest` or `link_only`. Until then:

- `scripts/ingest.py` skips the row (the dry run prints `skip`), and `ingest_source` never fetches it;
- `get_official_link` never offers it, so students never see an unapproved link;
- `python scripts/check_proposed_sources.py` reads each host's robots.txt and sends one HEAD
  request per proposed URL through the polite `Fetcher`, and prints the proposal table for the
  pull request. A robots.txt that cannot be read is reported as `unknown`, not as allowed.

Batch 1 (roadmap C1, proposed 12 Dec 2026): Academic Office rule books (UG page and PG page),
fee pages (on-roll and new entrants), scholarships, DoSA rules and regulations, four IEOR
department pages, the Central Library and two IIT Hospital pages. The academic calendar PDFs need
no new row: `SRC-ACAD-CAL` already fetches the PDFs linked from the calendar page.

Batch 1 was approved by Saanvi on 12 Dec 2026 with the suggested handling: 12 rows `ingest`, and
`SRC-LIBRARY` `link_only` (not reachable from the cloud session). A test ingest into a scratch
database on 12 Dec 2026 gave 50 indexed documents and 230 chunks for the 12 `ingest` rows. Known
gaps from that run:

- Nine PDFs linked from the two rules pages return "Page not found" on acad.iitb.ac.in, among them
  the current UG rule book (`UG_RULE BOOK_14.08.2026(new).pdf`) and the dated M.Tech, M.Sc, MS by
  Research, MA by Research, Ph.D. and exit-degree rules. For the UG rule book, the URL with the
  file name exactly as linked (literal parentheses) also returns Drupal's "Page not found", so
  that link is broken on the official page; the other eight were requested once each. Those PDFs
  cannot be cited until the links work.
- Three 2026-27 fee circulars are scans with no text layer and are stored as `failed`. OCR
  (roadmap C2) would make them citable.
