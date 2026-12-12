"""Turn InstiApp JSON into our models. Malformed items are skipped, never guessed.

The shapes follow the open-source InstiApp API (Django REST serializers): an event list may come
bare or wrapped as {"count": n, "data": [...]}; bodies are a list; mess menus are a list of
hostels, each with a `mess` list of days (1 = Monday ... 7 = Sunday). These shapes come from
offline fixtures and still need one live check by a team member (roadmap C6).
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from campuspilot.schemas.instiapp import InstiBodyRef, InstiEvent, InstiHostel


def _items(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        return payload["data"]
    return []


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _body_ref(raw: Any) -> InstiBodyRef | None:
    if not isinstance(raw, dict) or not raw.get("id") or not _text(raw.get("name")):
        return None
    return InstiBodyRef(
        id=str(raw["id"]),
        str_id=_text(raw.get("str_id")),
        name=_text(raw["name"]),
        short_description=_text(raw.get("short_description")),
    )


def parse_events(payload: Any) -> list[InstiEvent]:
    events: list[InstiEvent] = []
    for raw in _items(payload):
        if not isinstance(raw, dict):
            continue
        try:
            event = InstiEvent(
                id=str(raw.get("id") or ""),
                str_id=_text(raw.get("str_id")),
                name=_text(raw.get("name")),
                description=_text(raw.get("description")),
                start_time=_text(raw.get("start_time")),
                end_time=_text(raw.get("end_time")) or None,
                all_day=bool(raw.get("all_day")),
                venues=[
                    {"name": _text(v.get("name")), "short_name": _text(v.get("short_name"))}
                    for v in raw.get("venues") or []
                    if isinstance(v, dict) and _text(v.get("name"))
                ],
                bodies=[b for b in map(_body_ref, raw.get("bodies") or []) if b],
                website_url=_text(raw.get("website_url")) or None,
            )
        except (ValidationError, AttributeError, TypeError):
            continue
        if event.id and event.name and event.start_time:
            events.append(event)
    return events


def parse_bodies(payload: Any) -> list[InstiBodyRef]:
    return [b for b in map(_body_ref, _items(payload)) if b]


def parse_mess(payload: Any) -> list[InstiHostel]:
    hostels: list[InstiHostel] = []
    for raw in _items(payload):
        if not isinstance(raw, dict) or not raw.get("id") or not _text(raw.get("name")):
            continue
        days = []
        for entry in raw.get("mess") or []:
            if not isinstance(entry, dict) or entry.get("day") not in range(1, 8):
                continue
            days.append(
                {
                    "day": entry["day"],
                    **{m: _text(entry.get(m)) for m in ("breakfast", "lunch", "snacks", "dinner")},
                }
            )
        hostels.append(
            InstiHostel(
                id=str(raw["id"]),
                name=_text(raw["name"]),
                short_name=_text(raw.get("short_name")),
                long_name=_text(raw.get("long_name")),
                mess=days,
            )
        )
    return hostels
