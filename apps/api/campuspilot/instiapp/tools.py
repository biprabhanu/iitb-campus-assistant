"""InstiApp tools (roadmap C6): upcoming events, finding a body (club, council), mess menus.

Read-only public data. The model gets the results as tier 2 evidence it can cite.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from campuspilot.instiapp import client
from campuspilot.instiapp.parsers import parse_bodies, parse_events, parse_mess
from campuspilot.schemas.instiapp import (
    InstiBodyInput,
    InstiBodyOutput,
    InstiEvent,
    InstiEventsInput,
    InstiEventsOutput,
    InstiHostel,
    InstiMessInput,
    InstiMessOutput,
)

IST = ZoneInfo("Asia/Kolkata")
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_SHORT_DAYS = {name[:3]: i + 1 for i, name in enumerate(DAY_NAMES)}
_STOP = {
    "the", "and", "for", "are", "any", "what", "which", "when", "where", "who", "this", "next",
    "week", "today", "tomorrow", "upcoming", "event", "events", "happening", "there", "about",
    "of", "in", "on", "at", "is", "iit", "iitb", "bombay", "club", "clubs", "body", "bodies",
}  # fmt: skip


def now() -> datetime:
    """Current time in IST (patched in tests)."""
    return datetime.now(IST)


def _words(text: str | None) -> list[str]:
    return [
        w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 2 and w not in _STOP
    ]


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


def _event_text(event: InstiEvent) -> str:
    parts = [event.name, event.description]
    parts += [b.name for b in event.bodies] + [v.name for v in event.venues]
    return " ".join(parts).lower()


async def instiapp_events(args: InstiEventsInput) -> InstiEventsOutput:
    payload, fetched_at, demo = await client.fetch("events")
    current = now()
    until = current + timedelta(days=args.days)
    in_window: list[tuple[datetime, InstiEvent]] = []
    for event in parse_events(payload):
        start, end = _parse_time(event.start_time), _parse_time(event.end_time)
        if start is None:
            continue
        ongoing = start <= current and end is not None and end >= current
        if ongoing or current <= start <= until:
            in_window.append((start, event))
    words = _words(args.query)
    scored = []
    for start, event in in_window:
        text = _event_text(event)
        score = sum(1 for w in words if w in text) if words else 1
        if score:
            scored.append((-score, start, event))
    scored.sort(key=lambda row: (row[0], row[1]))
    events = [row[2] for row in scored[: args.limit]]
    note = ""
    if not events:
        what = f" matching '{args.query}'" if words else ""
        note = f"No InstiApp events{what} in the next {args.days} days."
    return InstiEventsOutput(events=events, fetched_at=fetched_at, demo=demo, note=note)


async def instiapp_find_body(args: InstiBodyInput) -> InstiBodyOutput:
    payload, fetched_at, demo = await client.fetch("bodies")
    words = _words(args.name)
    phrase = args.name.lower()
    scored = []
    for body in parse_bodies(payload):
        name = body.name.lower()
        score = (5 if phrase == name else 0) + sum(
            2 if w in name else 1 if w in body.short_description.lower() else 0 for w in words
        )
        if score:
            scored.append((-score, body.name, body))
    scored.sort(key=lambda row: (row[0], row[1]))
    bodies = [row[2] for row in scored[:5]]
    note = "" if bodies else f"No InstiApp body matched '{args.name}'."
    return InstiBodyOutput(bodies=bodies, fetched_at=fetched_at, demo=demo, note=note)


def _hostel_key(text: str) -> str:
    text = re.sub(r"\bhostel\b|\bh(?=\s*\d)", "", text.lower())
    return re.sub(r"[^a-z0-9]", "", text)


def _find_hostel(hostels: list[InstiHostel], query: str) -> InstiHostel | None:
    key = _hostel_key(query)
    if not key:
        return None
    for hostel in hostels:
        if key in {_hostel_key(n) for n in (hostel.short_name, hostel.name) if n}:
            return hostel
    if len(key) >= 3:  # "tansa" -> "Tansa House"; never "1" -> "Hostel 10"
        for hostel in hostels:
            if any(key in _hostel_key(n) for n in (hostel.name, hostel.long_name) if n):
                return hostel
    return None


def _day_number(day: str) -> int:
    today = now().isoweekday()
    if day == "today":
        return today
    if day == "tomorrow":
        return today % 7 + 1
    return _SHORT_DAYS[day]


async def instiapp_mess_menu(args: InstiMessInput) -> InstiMessOutput:
    payload, fetched_at, demo = await client.fetch("mess")
    hostels = parse_mess(payload)
    day = _day_number(args.day)
    base = InstiMessOutput(fetched_at=fetched_at, demo=demo, day=day, day_name=DAY_NAMES[day - 1])
    hostel = _find_hostel(hostels, args.hostel)
    if hostel is None:
        names = ", ".join(h.short_name or h.name for h in hostels) or "none"
        base.note = f"InstiApp has no mess menu for '{args.hostel}'. Hostels listed: {names}."
        return base
    menu = [m for m in hostel.mess if m.day == day]
    base.hostel = hostel.model_copy(update={"mess": menu})
    if not menu:
        base.note = f"InstiApp lists no {DAY_NAMES[day - 1]} menu for {hostel.name}."
    return base
