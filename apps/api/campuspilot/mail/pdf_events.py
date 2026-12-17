"""Deadlines in PDF attachments, found by rules only (roadmap D2, CONTRACT §11.4).

A notice PDF often holds the real date ("The last date for submission of the form is
20 December 2026"). We split the PDF text into sentences and keep a sentence only when it has a
deadline phrase AND an absolute date (a day and a month, or a numeric date). That sentence is
the event's `evidence`, and every event is checked once more before it is returned: its evidence
must occur verbatim (up to whitespace) in the PDF text, and its `date_text` must occur in the
evidence and parse to the event's day. Relative words ("tomorrow", "next Friday") are ignored,
because we do not know when the PDF was written.

No model reads the PDF. The local model already uses the whole time budget of the events tool
on mail bodies (measured ~20 s per mail, see tools.py), and the rules here are deterministic.
"""

from __future__ import annotations

import re

from campuspilot.mail.attachments import PdfAttachment, pdf_text
from campuspilot.mail.events import (
    IST,
    DateHit,
    TimeHit,
    clean_title,
    combine,
    find_dates,
    find_times,
    is_institute_sender,
)
from campuspilot.mail.parsing import ParsedMail, collapse
from campuspilot.schemas.connectors import DetectedEvent, event_key

MAX_EVIDENCE_CHARS = 300
MAX_EVENTS_PER_PDF = 3
MAX_EVENTS_PER_MAIL = 5

DEADLINE = re.compile(
    r"\b(?:deadline|last\s+date|last\s+day|due\s+(?:date|on|by)|submit\w*\b[^.;]{0,60}?\bby"
    r"|submission|apply\s+by|register\s+by|registration\s+closes|closes\s+on"
    r"|on\s+or\s+before|not\s+later\s+than|no\s+later\s+than)\b",
    re.I,
)
_LIST_ITEM = re.compile(r"^\s*(?:[•●▪◦*\-–]|\(?\d{1,2}[.)]|\(?[a-z][.)]|\(?[ivx]{1,4}\))\s+", re.I)
# A sentence ends at . ! ? or ; followed by a capital letter. Not before a digit, so that
# "20 Dec. 2026" stays in one piece.
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+(?=[\"'(\[]?[A-Z])")
_CLOCK = re.compile(r"^\d{1,2}(?:[:.]\d{2})?(?:[ap]\.?m\.?)?,?$|^[ap]\.?m\.?,?$", re.I)
# Words dropped from the end of the text before the date when it becomes the title.
_TITLE_TAIL = frozenset(
    {"is", "are", "will", "be", "on", "by", "before", "till", "until", "upto", "up", "to",
     "of", "the", "or", "not", "later", "than", "no", "dated", "due", "at", "hrs", "noon"}
)  # fmt: skip


def evidence_in_text(evidence: str, text: str) -> bool:
    """Does the evidence occur word for word in the text? Whitespace differences are ignored
    (PDF line breaks), case and punctuation are not."""
    needle = collapse(evidence)
    return bool(needle) and needle in collapse(text)


def sentences(text: str) -> list[str]:
    """Sentences of PDF text. Paragraphs (blank lines) and list items split first; a piece that
    is still too long (a table read row by row) falls back to its lines."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        items: list[list[str]] = [[]]
        for line in block.split("\n"):
            if _LIST_ITEM.match(line) and items[-1]:
                items.append([])
            if line.strip():
                items[-1].append(line.strip())
        for lines in items:
            joined = collapse(" ".join(lines))
            if not joined:
                continue
            parts = [p.strip() for p in _SENTENCE_END.split(joined)]
            if any(len(p) > MAX_EVIDENCE_CHARS for p in parts):
                parts = [collapse(line) for line in lines]
            out.extend(p for p in parts if p)
    return out


def _absolute_date(sentence: str, ref) -> DateHit | None:
    """The first absolute date at or after the deadline phrase (else the first one at all)."""
    hits = [h for h in find_dates(sentence, ref) if any(c.isdigit() for c in h.text)]
    if not hits:
        return None
    keyword = DEADLINE.search(sentence)
    after = [h for h in hits if keyword and h.pos >= keyword.start()]
    return (after or hits)[0]


def _title(sentence: str, hit: DateHit, fallback: str) -> str:
    """The words before the date ("The last date for submission of the form"), else the
    mail subject."""
    head = sentence[: sentence.find(hit.text)] if hit.text in sentence else ""
    words = head.replace(":", " ").replace("—", " ").replace("–", " ").split()
    while words and (
        words[-1].strip(",;-()").lower() in _TITLE_TAIL | {""} or _CLOCK.match(words[-1])
    ):
        words.pop()
    if len(words) < 3:
        return fallback
    title = " ".join(words).strip(",;-( ")
    return (title[:1].upper() + title[1:])[:200]


def _cut_after_date(sentence: str, hit: DateHit) -> tuple[str, TimeHit | None]:
    """(evidence, time). The evidence ends with the date, or with a time right next to it
    ("18 December, 5 pm" or "by 5 pm on 18 December"), so a row that lists several dates
    does not carry the next one along. The cut text is still word for word from the PDF."""
    end = hit.pos + len(hit.text)
    after = [t for t in find_times(sentence[end : end + 40]) if t.pos <= 15]
    before = find_times(sentence[max(0, hit.pos - 25) : hit.pos])
    if after:
        return sentence[: end + after[0].pos + len(after[0].text)], after[0]
    return sentence[:end].rstrip(" ,;:"), (before[-1] if before else None)


def _candidates(text: str) -> list[str]:
    """Possible evidence, in text order. A deadline line with no date may borrow the next
    line's date (a table row split into two cells), as long as the pair is still short."""
    parts = sentences(text)
    out: list[str] = []
    for i, sentence in enumerate(parts):
        if not DEADLINE.search(sentence) or len(sentence) > MAX_EVIDENCE_CHARS:
            continue
        out.append(sentence)
        if i + 1 < len(parts) and not DEADLINE.search(parts[i + 1]):
            pair = f"{sentence} {parts[i + 1]}"
            if len(pair) <= MAX_EVIDENCE_CHARS:
                out.append(pair)
    return out


def _events_in_pdf(mail: ParsedMail, pdf: PdfAttachment, text: str) -> list[DetectedEvent]:
    m = mail.message
    ref = m.date.astimezone(IST).date()
    institute = is_institute_sender(m.sender_email)
    events: list[DetectedEvent] = []
    seen_evidence: set[str] = set()
    for candidate in _candidates(text):
        if len(events) >= MAX_EVENTS_PER_PDF:
            break
        hit = _absolute_date(candidate, ref)
        if hit is None or any(candidate.startswith(s) for s in seen_evidence):
            continue
        seen_evidence.add(candidate)
        evidence, clock = _cut_after_date(candidate, hit)
        start = combine(hit.day, clock.start if clock else None)
        end = combine(hit.day, clock.end) if clock and clock.end else None
        events.append(
            DetectedEvent(
                id=event_key(m.message_id, start),
                message_id=m.message_id,
                title=_title(evidence, hit, clean_title(m.subject)),
                category="deadline",
                start=start,
                end=end,
                all_day=clock is None,
                date_text=hit.text[:200],
                organizer=(m.sender_name or m.sender_email or None),
                confidence=min(0.5 + 0.1 * bool(clock) + 0.1 * institute, 0.9),
                detected_by="rules",
                mail_subject=m.subject[:300],
                mail_sender=m.sender_name or m.sender_email,
                mail_date=m.date,
                open_url=m.open_url,
                found_in="pdf",
                attachment_name=pdf.name,
                evidence=evidence,
            )
        )
    return events


def _supported(event: DetectedEvent, text: str) -> bool:
    """The last check before an event leaves this module (see the module docstring)."""
    if event.start is None or not evidence_in_text(event.evidence, text):
        return False
    if event.date_text not in event.evidence:
        return False
    ref = (event.mail_date or event.start).astimezone(IST).date()
    day = event.start.astimezone(IST).date()
    return any(h.day == day for h in find_dates(event.date_text, ref))


def detect_pdf_events(mail: ParsedMail) -> list[DetectedEvent]:
    """Deadline events from the mail's PDF attachments: at most a few, one per start time."""
    found: dict[str, DetectedEvent] = {}
    for pdf in mail.pdfs:
        text = pdf_text(pdf.data)
        if not text:
            continue
        for event in _events_in_pdf(mail, pdf, text):
            if _supported(event, text) and event.id not in found:
                found[event.id] = event
    return list(found.values())[:MAX_EVENTS_PER_MAIL]
