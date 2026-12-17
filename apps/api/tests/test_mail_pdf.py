"""Deadlines from PDF attachments (roadmap D2): reading PDFs, the rules, the verbatim check,
the whole-message IMAP fetch, and the events tool. All PDFs are made here; nothing is real."""

from __future__ import annotations

import random
import sys
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime

import pymupdf
import pytest

from campuspilot.config import get_settings
from campuspilot.mail import attachments, credentials, get_upcoming_institute_events
from campuspilot.mail.attachments import pdf_text
from campuspilot.mail.events import IST
from campuspilot.mail.imap_client import TEXT_BYTES_CAP, parse_fetch_response
from campuspilot.mail.parsing import parse_message
from campuspilot.mail.pdf_events import (
    MAX_EVENTS_PER_PDF,
    _supported,
    detect_pdf_events,
    evidence_in_text,
    sentences,
)
from campuspilot.schemas.connectors import UpcomingEventsInput, event_key
from tests.mail_helpers import FakeImap, ScriptedLLM, day_text, install_fake_imap, use_llm

OFFICE = "Scholarship Section <scholarships@iitb.ac.in>"


def make_pdf(text: str, *, filler_pages: int = 0) -> bytes:
    """A real PDF with `text` on page 1. Filler pages of random words make it large."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), text, fontsize=10)
    rng = random.Random(7)  # noqa: S311 (filler text, not security)
    for _ in range(filler_pages):
        words = " ".join("".join(rng.choices("abcdefghij", k=6)) for _ in range(600))
        doc.new_page().insert_textbox(pymupdf.Rect(50, 50, 550, 800), words, fontsize=6)
    data = doc.tobytes()
    doc.close()
    return data


def pdf_mail(
    pdfs: list[tuple[str, bytes]] | bytes,
    *,
    subject: str = "Scholarship renewal notice",
    body: str = "Please see the attached notice.",
    message_id: str = "<pdf-1@example.org>",
    hours_ago: int = 2,
    subtype: str = "pdf",
) -> bytes:
    msg = EmailMessage()
    msg["From"] = OFFICE
    msg["To"] = "student@example.org"
    msg["Subject"] = subject
    msg["Message-ID"] = message_id
    msg["Date"] = format_datetime(datetime.now(UTC) - timedelta(hours=hours_ago))
    msg.set_content(body)
    items = [("notice.pdf", pdfs)] if isinstance(pdfs, bytes) else pdfs
    for name, data in items:
        main, sub = ("application", subtype) if name.endswith(".pdf") else ("image", "png")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return msg.as_bytes()


def events_from(text: str, **kwargs):
    return detect_pdf_events(parse_message(pdf_mail(make_pdf(text), **kwargs), uid="1"))


def ist_day(delta: int):
    return datetime.now(IST).date() + timedelta(days=delta)


# ---------- reading attachments ----------


def test_pdf_attachments_are_found_by_type_or_name_and_capped() -> None:
    pdf = make_pdf("hello")
    raw = pdf_mail(
        [("a.pdf", pdf), ("photo.png", b"\x89PNG..."), ("b.pdf", pdf), ("c.pdf", pdf),
         ("d.pdf", pdf)]
    )  # fmt: skip
    found = parse_message(raw, uid="1").pdfs
    assert [p.name for p in found] == ["a.pdf", "b.pdf", "c.pdf"]  # image skipped, cap of 3
    octet = parse_message(pdf_mail(pdf, subtype="octet-stream"), uid="2").pdfs
    assert [p.name for p in octet] == ["notice.pdf"]


def test_oversized_pdf_is_skipped(monkeypatch) -> None:
    monkeypatch.setattr(attachments, "MAX_PDF_BYTES", 100)
    assert parse_message(pdf_mail(make_pdf("hello")), uid="1").pdfs == []


def test_pdf_text_reads_text_and_refuses_everything_else() -> None:
    good = make_pdf("The last date is 20 December 2026.")
    assert "20 December 2026" in (pdf_text(good) or "")
    assert pdf_text(b"%PDF-fake") is None  # what the older tests attach
    assert pdf_text(b"not a pdf at all") is None
    assert pdf_text(good[: len(good) // 2]) is None  # cut short by a capped fetch
    blank = pymupdf.open()
    blank.new_page()  # a page with no text layer, like a scan
    assert pdf_text(blank.tobytes()) is None
    doc = pymupdf.open(stream=good, filetype="pdf")
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    assert pdf_text(locked) is None


def test_pdf_text_without_pymupdf_is_none(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "pymupdf", None)  # import now raises ImportError
    assert pdf_text(make_pdf("The last date is 20 December 2026.")) is None


# ---------- the rules ----------


def test_a_deadline_sentence_becomes_an_event_with_verbatim_evidence() -> None:
    text = (
        "Office of the Dean of Student Affairs\n\nStudents who wish to renew the scholarship "
        "must submit the renewal form to the Scholarship Section. The last date for\n"
        f"submission of the renewal form is {day_text(5)}, 5 pm. Late forms will not be accepted."
    )
    [event] = events_from(text)
    assert event.found_in == "pdf" and event.attachment_name == "notice.pdf"
    assert event.category == "deadline" and event.detected_by == "rules"
    assert event.title == "The last date for submission of the renewal form"
    assert event.start == datetime.combine(ist_day(5), datetime.min.time(), IST).replace(hour=17)
    assert not event.all_day and event.date_text == day_text(5)
    assert event.evidence == (
        f"The last date for submission of the renewal form is {day_text(5)}, 5 pm."
    )
    assert evidence_in_text(event.evidence, pdf_text(make_pdf(text)) or "")
    assert event.id == event_key(event.message_id, event.start)
    assert event.mail_subject == "Scholarship renewal notice" and event.confidence == 0.7


def test_numeric_and_time_first_dates() -> None:
    day = ist_day(6)
    [event] = events_from(f"Submit the project report by 11:59 pm on {day:%d/%m/%Y}.")
    assert event.start is not None and event.start.astimezone(IST).date() == day
    assert (event.start.hour, event.start.minute) == (23, 59)
    assert event.title == "Submit the project report"  # "by" and the time are not in it


@pytest.mark.parametrize(
    "text",
    [
        "The last date for submission is next Friday.",  # relative: the PDF's date is unknown
        "The last date for submission is tomorrow.",
        f"The cultural night is on {day_text(4)} in the Convocation Hall.",  # no deadline word
        "The deadline will be announced later.",  # no date
    ],
)
def test_no_event_without_a_deadline_phrase_and_an_absolute_date(text: str) -> None:
    assert events_from(text) == []


def test_a_table_row_split_over_two_lines_borrows_the_next_line_only() -> None:
    text = f"Schedule\n\nFee payment deadline\n{day_text(9)}\nOrientation\n{day_text(12)}"
    [event] = events_from(text)
    assert event.start is not None and event.start.astimezone(IST).date() == ist_day(9)
    assert event.all_day
    assert event.evidence.endswith(day_text(9))  # cut at the date: no "Orientation" row
    assert "Orientation" not in event.evidence and "fee payment deadline" in event.title.lower()


def test_at_most_a_few_events_per_pdf_and_one_per_day() -> None:
    lines = [f"{i}. Last date for form {i} is {day_text(2 + i)}." for i in range(1, 7)]
    lines.append(f"7. Last date for form 7 is {day_text(3)}.")  # same day as form 1
    found = events_from("\n".join(lines))
    assert len(found) == MAX_EVENTS_PER_PDF
    assert len({e.id for e in found}) == len(found)


def test_sentences_split_paragraphs_items_and_full_stops_but_not_dates() -> None:
    text = "First line\ncontinues here. Second one.\n\n• Item one\n• Item two on 20 Dec. 2026"
    assert sentences(text) == [
        "First line continues here.", "Second one.", "• Item one", "• Item two on 20 Dec. 2026",
    ]  # fmt: skip


def test_evidence_check_ignores_whitespace_only() -> None:
    assert evidence_in_text("last date is\n20 December", "The last  date is 20 December 2026")
    assert not evidence_in_text("Last date is 20 December", "The last date is 20 December")
    assert not evidence_in_text("", "anything")


def test_the_final_check_drops_unsupported_events() -> None:
    text = f"The last date for submission of the form is {day_text(5)}."
    [event] = events_from(text)
    pdf = pdf_text(make_pdf(text)) or ""
    assert _supported(event, pdf)
    assert not _supported(event.model_copy(update={"evidence": "The last date is soon"}), pdf)
    assert not _supported(event.model_copy(update={"date_text": day_text(6)}), pdf)
    moved = event.start + timedelta(days=1) if event.start else None
    assert not _supported(event.model_copy(update={"start": moved}), pdf)


# ---------- IMAP: whole-message fetch, read-only ----------


def test_whole_message_fetch_response_is_parsed() -> None:
    raw = pdf_mail(make_pdf("x"))
    data = [(b"1 (UID 7 BODY[]<0> {%d}" % len(raw), raw), b")"]
    [mail] = parse_fetch_response(data)
    assert mail.uid == "7" and mail.header == b"" and mail.text == raw


def connect(monkeypatch, mails: list[bytes], **env: str) -> FakeImap:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    server = FakeImap({i: raw for i, raw in enumerate(mails, start=1)})
    install_fake_imap(monkeypatch, server)
    credentials.save("user", "secret-pw")
    return server


BIG_NOTICE = f"The last date for submission of the renewal form is {day_text(5)}, 5 pm."


async def test_flag_off_reads_no_pdf(monkeypatch) -> None:
    server = connect(monkeypatch, [pdf_mail(make_pdf(BIG_NOTICE))])
    use_llm(monkeypatch, None)
    out = await get_upcoming_institute_events(UpcomingEventsInput(days=7))
    assert out.events == [] and server.whole_fetched == []


async def test_flag_on_fetches_big_pdf_mails_whole_and_finds_the_deadline(monkeypatch) -> None:
    big = make_pdf(BIG_NOTICE, filler_pages=30)
    assert len(big) > TEXT_BYTES_CAP  # the first fetch cuts this PDF short
    plain = EmailMessage()
    plain["From"], plain["Subject"], plain["Message-ID"] = OFFICE, "Hello", "<plain@example.org>"
    plain["Date"] = format_datetime(datetime.now(UTC) - timedelta(hours=1))
    plain.set_content("No attachment here.")
    server = connect(monkeypatch, [pdf_mail(big), plain.as_bytes()], MAIL_PDF_DEADLINES="true")
    llm = ScriptedLLM('{"is_event": false}')
    use_llm(monkeypatch, llm)
    out = await get_upcoming_institute_events(UpcomingEventsInput(days=7))
    assert server.whole_fetched == [1]  # only the mail with a PDF, fetched whole once
    server.assert_read_only()
    [event] = out.events
    assert event.found_in == "pdf" and event.title.startswith("The last date for submission")
    assert llm.calls == []  # neither mail is an event candidate; the PDF never goes to a model


async def test_whole_fetches_are_capped_per_question(monkeypatch) -> None:
    mails = [
        pdf_mail(make_pdf(BIG_NOTICE), message_id=f"<p{i}@example.org>", hours_ago=i)
        for i in range(1, 4)
    ]
    server = connect(monkeypatch, mails, MAIL_PDF_DEADLINES="true", MAIL_PDF_MAX_MAILS="2")
    use_llm(monkeypatch, None)
    out = await get_upcoming_institute_events(UpcomingEventsInput(days=7))
    assert sorted(server.whole_fetched) == [1, 2]  # the two newest mails (1 h and 2 h old)
    assert len(out.events) == 3  # small PDFs fit in the first fetch, so all three are read


async def test_same_day_in_mail_and_pdf_is_one_card_and_the_mail_wins(monkeypatch) -> None:
    raw = pdf_mail(
        make_pdf(BIG_NOTICE),
        subject="Last date for scholarship renewal",
        body=f"Reminder: the deadline is {day_text(5)}. Details in the attached notice.",
    )
    connect(monkeypatch, [raw], MAIL_PDF_DEADLINES="true")
    use_llm(monkeypatch, None)
    out = await get_upcoming_institute_events(UpcomingEventsInput(days=7))
    # The mail's event is all-day; the PDF's has 5 pm, so they are different starts and ids.
    assert sorted(e.found_in for e in out.events) == ["mail", "pdf"]
    assert len({e.id for e in out.events}) == 2

    same_day = pdf_mail(
        make_pdf(f"The last date for submission of the renewal form is {day_text(5)}."),
        subject="Last date for scholarship renewal",
        body=f"Reminder: the deadline is {day_text(5)}.",
        message_id="<pdf-2@example.org>",
    )
    connect(monkeypatch, [same_day], MAIL_PDF_DEADLINES="true")
    out = await get_upcoming_institute_events(UpcomingEventsInput(days=7))
    assert [e.found_in for e in out.events] == ["mail"]


async def test_past_pdf_deadlines_are_left_out(monkeypatch) -> None:
    text = f"The last date for submission of the form was {day_text(-3)}."
    connect(monkeypatch, [pdf_mail(make_pdf(text))], MAIL_PDF_DEADLINES="true")
    use_llm(monkeypatch, None)
    out = await get_upcoming_institute_events(UpcomingEventsInput(days=7))
    assert out.events == []
