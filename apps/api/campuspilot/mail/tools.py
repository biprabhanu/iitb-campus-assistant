"""The three tools the chat model may call, plus login / logout / status.

Everything here is read-only. The outputs are `MailMessage` / `DetectedEvent` cards: the chat
model never sees their content (CONTRACT §11.4), and nothing is written anywhere.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta

from campuspilot.config import Settings, get_settings
from campuspilot.connectors.errors import ConnectorError
from campuspilot.llm.base import LLMClient
from campuspilot.llm.personal import personal_data_llm
from campuspilot.mail import credentials, demo, imap_client
from campuspilot.mail.events import IST, detect_event
from campuspilot.mail.extract import refine_event
from campuspilot.mail.imap_client import ScanResult, matches_query
from campuspilot.mail.parsing import ParsedMail
from campuspilot.mail.pdf_events import detect_pdf_events
from campuspilot.mail.summary import summarise
from campuspilot.schemas.connectors import (
    ConnectorLoginRequest,
    ConnectorStatus,
    DetectedEvent,
    ListRecentMailInput,
    ListRecentMailOutput,
    SearchMyMailInput,
    SearchMyMailOutput,
    UpcomingEventsInput,
    UpcomingEventsOutput,
)

MAX_RESULTS = 20  # SearchMyMailOutput allows at most 20 messages
EVENT_SCAN_DAYS = 14  # how far back we read mail when looking for events
MAX_MODEL_CALLS = 12  # at most this many mails go to the local model per question
# Events with no clear date: keep only those from recent mail, and only a few. Measured on a
# real inbox (27 Nov 2026, rules only): 26 of 31 "upcoming" items had no clear date, most from
# mails a week or two old that were very likely about past events.
UNCLEAR_MAIL_DAYS = 3
REFINE_MARGIN_S = 4.0  # seconds of the tool's time budget kept back for reading mail
MAX_UNCLEAR = 5

NOTE_RULES_ONLY = "Found with simple rules; the local model is offline."
NOTE_NO_SUMMARY = "No summary: the local model is offline."
NOTE_DEMO = "Demo data: made-up mails, not your inbox."

# The last live problem, so Settings can show "error" without hitting the network on every
# status poll. Kept in memory only and holds a fixed friendly message, never mail text.
_last_error: str | None = None


def _record(exc: ConnectorError | None) -> None:
    global _last_error
    _last_error = exc.message if exc and exc.code != "not_connected" else None


async def _model(settings: Settings) -> LLMClient | None:
    """The local model, or None when there is none (mock counts as none: it cannot read mail)."""
    try:
        client = await personal_data_llm(settings)
    except Exception:  # a broken model setup must never break mail search
        return None
    return client if client is not None and client.mode != "mock" else None


async def _scan(
    settings: Settings, *, days: int, query: str | None = None, pdfs: bool = False
) -> tuple[ScanResult, bool]:
    """(mails newest first, is_demo)."""
    if settings.connectors_demo:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        mails = [m for m in demo.demo_mails() if m.message.date >= cutoff]
        if query:
            mails = [m for m in mails if matches_query(m, query)]
        return ScanResult(mails=mails, scanned=len(mails)), True
    creds = credentials.require()
    try:
        result = await imap_client.scan_mail(
            settings, creds.username, creds.password, days=days, query=query, pdfs=pdfs
        )
    except ConnectorError as exc:
        _record(exc)
        raise
    _record(None)
    return result, False


async def search_my_mail(args: SearchMyMailInput) -> SearchMyMailOutput:
    settings = get_settings()
    result, is_demo = await _scan(settings, days=args.days, query=args.query)
    found = result.mails[:MAX_RESULTS]
    summary, note = None, NOTE_DEMO if is_demo else ""
    if args.summarize and found:
        llm = await _model(settings)
        summary = await summarise(llm, found) if llm else None
        if summary is None:
            note = (note + " " + NOTE_NO_SUMMARY).strip()
    return SearchMyMailOutput(
        messages=[m.message for m in found],
        summary=summary,
        scanned=result.scanned,
        demo=is_demo,
        note=note,
    )


async def list_recent_mail(args: ListRecentMailInput) -> ListRecentMailOutput:
    """The newest mails in the inbox: sender, subject, date and a short snippet (no bodies)."""
    settings = get_settings()
    if settings.connectors_demo:
        mails = demo.demo_mails()  # newest first
        return ListRecentMailOutput(
            messages=[m.message for m in mails[: args.limit]],
            unread_only=args.unread_only,
            demo=True,
            note=NOTE_DEMO,
        )
    creds = credentials.require()
    try:
        result = await imap_client.latest_mail(
            settings,
            creds.username,
            creds.password,
            limit=args.limit,
            unread_only=args.unread_only,
        )
    except ConnectorError as exc:
        _record(exc)
        raise
    _record(None)
    return ListRecentMailOutput(
        messages=[m.message for m in result.mails[: args.limit]], unread_only=args.unread_only
    )


def is_connected() -> bool:
    """Cheap (Keychain only, no network): is a webmail login saved, or demo mode on?"""
    return get_settings().connectors_demo or credentials.load() is not None


def _in_window(event: DetectedEvent, now: datetime, until: datetime) -> bool:
    if event.start is None:
        return False
    if event.all_day:  # an all-day event today is still upcoming
        return now.astimezone(IST).date() <= event.start.astimezone(IST).date() <= until.date()
    return now <= event.start <= until


def _sorted(events: list[DetectedEvent]) -> list[DetectedEvent]:
    """By start time; date-uncertain items last, newest mail first among them."""
    dated = sorted((e for e in events if e.start is not None), key=lambda e: e.start)  # type: ignore[arg-type,return-value]
    unclear = sorted(
        (e for e in events if e.start is None),
        key=lambda e: e.mail_date or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )
    return dated + unclear


def _keep_recent_unclear(events: list[DetectedEvent], now: datetime) -> list[DetectedEvent]:
    """Dated events stay; undated ones only from the last few days' mail, at most a few."""
    recent = now - timedelta(days=UNCLEAR_MAIL_DAYS)
    dated = [e for e in events if e.start is not None]
    unclear = [e for e in events if e.start is None and e.mail_date and e.mail_date >= recent]
    return dated + unclear[:MAX_UNCLEAR]  # `events` is sorted: newest unclear mail first


async def _refine_within_budget(
    llm: LLMClient | None, found: list[tuple[DetectedEvent, ParsedMail]], settings: Settings
) -> tuple[list[DetectedEvent | None], bool]:
    """Let the local model check event candidates, but only as long as the tool may run.

    Measured live (27 Nov 2026): Gemma takes ~20 s per mail and runs one request at a time, so
    12 mails took ~230 s and the whole tool timed out. Now the model gets what is left of the
    tool's time budget, undated candidates first (where it helps most); every candidate it
    doesn't reach keeps the rules' result. A slow model can no longer fail the question."""
    if llm is None or not found:
        return [event for event, _ in found], False
    deadline = time.monotonic() + max(1.0, settings.tool_timeout_s - REFINE_MARGIN_S)
    order = sorted(range(len(found)), key=lambda i: found[i][0].start is not None)
    order = order[:MAX_MODEL_CALLS]
    out: list[DetectedEvent | None] = [event for event, _ in found]
    used = False
    for i in order:
        left = deadline - time.monotonic()
        if left <= 0.5:
            break
        event, mail = found[i]
        try:
            out[i], was_used = await asyncio.wait_for(refine_event(llm, event, mail), left)
        except TimeoutError:
            break  # out of time: this one and the rest keep the rules' result
        used = used or was_used
    return out, used


def _pdf_events(mails: list[ParsedMail]) -> list[DetectedEvent]:
    return [event for mail in mails if mail.pdfs for event in detect_pdf_events(mail)]


def _merge_ids(events: list[DetectedEvent | None]) -> list[DetectedEvent | None]:
    """One card per id (mail + start time): a PDF deadline on the same day as the mail's own
    event would be the same calendar entry, so the mail's event wins."""
    seen: set[str] = set()
    out: list[DetectedEvent | None] = []
    for event in events:
        if event is not None and event.id in seen:
            continue
        if event is not None:
            seen.add(event.id)
        out.append(event)
    return out


async def get_upcoming_institute_events(args: UpcomingEventsInput) -> UpcomingEventsOutput:
    settings = get_settings()
    read_pdfs = settings.mail_pdf_deadlines
    result, is_demo = await _scan(settings, days=EVENT_SCAN_DAYS, pdfs=read_pdfs)
    llm = None if is_demo else await _model(settings)  # the demo stays deterministic
    now = datetime.now(IST)
    until = now + timedelta(days=args.days)

    found = [(event, mail) for mail in result.mails if (event := detect_event(mail)) is not None]
    refined, model_used = await _refine_within_budget(llm, found, settings)
    if read_pdfs:  # rules only, no model (pdf_events.py); in thread: PyMuPDF is CPU work
        from_pdfs = await asyncio.to_thread(_pdf_events, result.mails)
        refined = _merge_ids([*refined, *from_pdfs])
    events = [
        e for e in refined if e is not None and (e.start is None or _in_window(e, now, until))
    ]

    if args.only_deadlines:
        events = [e for e in events if e.category == "deadline"]
    events = _keep_recent_unclear(_sorted(events), now)

    if is_demo:
        note = NOTE_DEMO
    elif model_used:
        note = ""
    else:
        note = NOTE_RULES_ONLY
    return UpcomingEventsOutput(
        events=events, scanned=result.scanned, used_model=model_used, demo=is_demo, note=note
    )


# ---------- status, login, logout ----------


async def mail_status() -> ConnectorStatus:
    settings = get_settings()
    if settings.connectors_demo:
        return ConnectorStatus(
            name="webmail", enabled=True, state="connected", account="demo", demo=True,
            message=NOTE_DEMO,
        )  # fmt: skip
    username = credentials.saved_username()
    if credentials.load() is None:
        return ConnectorStatus(name="webmail", enabled=True, state="not_connected")
    if _last_error:
        return ConnectorStatus(
            name="webmail", enabled=True, state="error", account=username, message=_last_error
        )
    return ConnectorStatus(name="webmail", enabled=True, state="connected", account=username)


async def mail_login(req: ConnectorLoginRequest) -> ConnectorStatus:
    """Try a real IMAP LOGIN (then log out). Store the login only if it worked."""
    settings = get_settings()
    if settings.connectors_demo:
        return await mail_status()  # nothing to log in to; never store anything in demo mode
    username = credentials.normalise_username(req.username)
    try:
        await imap_client.check_login(settings, username, req.password)
    except ConnectorError as exc:
        _record(exc if exc.code != "auth_failed" else None)
        raise
    credentials.save(username, req.password)
    _record(None)
    return ConnectorStatus(name="webmail", enabled=True, state="connected", account=username)


def mail_logout() -> ConnectorStatus:
    credentials.delete()
    _record(None)
    return ConnectorStatus(name="webmail", enabled=True, state="not_connected")
