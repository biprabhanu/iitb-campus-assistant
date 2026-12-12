"""InstiApp public data (roadmap C6): parsers, tools, polite client, registry and one chat turn.

Everything is offline: fixtures from data/fixtures/instiapp, or a mocked transport (respx).
"""

from __future__ import annotations

import json
from datetime import datetime

import httpx
import pytest
import respx

from campuspilot.agent.orchestrator import RunTrace, run_chat
from campuspilot.config import REPO_ROOT, get_settings
from campuspilot.instiapp import client, tools
from campuspilot.instiapp.parsers import parse_bodies, parse_events, parse_mess
from campuspilot.llm.base import LLMReply
from campuspilot.schemas.chat import ChatRequest
from campuspilot.schemas.instiapp import InstiBodyInput, InstiEventsInput, InstiMessInput
from campuspilot.tools import evidence as ev
from campuspilot.tools.registry import TOOLS, ToolFailure, offered_tools
from tests.backend_helpers import ScriptedLLM, call, done_of

FIXTURES = REPO_ROOT / "data" / "fixtures" / "instiapp"
API = "https://api.insti.app/api"
# Sunday 13 Dec 2026, 10:00 IST.
NOW = datetime(2026, 12, 13, 10, 0, tzinfo=tools.IST)


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _instiapp(monkeypatch):
    client.reset_cache()
    monkeypatch.setattr(tools, "now", lambda: NOW)
    monkeypatch.setenv("CONNECTORS_DEMO", "true")  # fixtures; tests that hit respx turn it off
    get_settings.cache_clear()
    yield
    client.reset_cache()


def _live(monkeypatch, interval: str = "0") -> None:
    monkeypatch.setenv("CONNECTORS_DEMO", "false")
    monkeypatch.setenv("INSTIAPP_MIN_INTERVAL_S", interval)
    get_settings.cache_clear()


# ---------- parsers ----------


def test_parsers_skip_malformed_rows() -> None:
    events = parse_events(load("events.json"))
    assert [e.id for e in events] == ["e-0001", "e-0002", "e-0003", "e-0004", "e-0005"]
    assert events[0].venues[0].name == "LH 101" and events[0].bodies[0].name == "Demo Coding Club"
    assert parse_events(load("events.json")["data"])[0].id == "e-0001"  # bare list works too
    assert parse_events({"unexpected": 1}) == [] and parse_events("x") == []
    assert [b.id for b in parse_bodies(load("bodies.json"))] == [
        "b-0001",
        "b-0002",
        "b-0003",
        "b-0004",
    ]
    hostels = parse_mess(load("mess.json"))
    assert [h.short_name for h in hostels] == ["H1", "H3", "H12"]
    assert [m.day for m in hostels[1].mess] == [1, 7]  # day 9 dropped


# ---------- tools ----------


async def test_events_in_window_include_ongoing_and_skip_past() -> None:
    out = await tools.instiapp_events(InstiEventsInput())
    assert [e.id for e in out.events] == ["e-0005", "e-0001", "e-0002"]
    assert out.demo is True and out.note == ""
    month = await tools.instiapp_events(InstiEventsInput(days=30))
    assert [e.id for e in month.events] == ["e-0005", "e-0001", "e-0002", "e-0003"]


async def test_events_query_ranks_and_reports_no_match() -> None:
    git = await tools.instiapp_events(InstiEventsInput(query="git workshop"))
    assert [e.id for e in git.events] == ["e-0001"]
    photo = await tools.instiapp_events(InstiEventsInput(query="photography events this week"))
    assert [e.id for e in photo.events] == ["e-0002"]  # matched on the organising body
    none = await tools.instiapp_events(InstiEventsInput(query="robotics"))
    assert (
        none.events == []
        and none.note == "No InstiApp events matching 'robotics' in the next 7 days."
    )


async def test_find_body_by_name_and_description() -> None:
    out = await tools.instiapp_find_body(InstiBodyInput(name="coding club"))
    assert [b.name for b in out.bodies] == ["Demo Coding Club"]
    walks = await tools.instiapp_find_body(InstiBodyInput(name="photo walks"))
    assert walks.bodies[0].name == "Demo Photography Club"
    none = await tools.instiapp_find_body(InstiBodyInput(name="club"))  # only stop words
    assert none.bodies == [] and "No InstiApp body matched" in none.note


@pytest.mark.parametrize(
    ("hostel", "day", "expected_hostel", "expected_day", "breakfast"),
    [
        ("H3", "today", "Hostel 3", 7, "Aloo paratha (fixture)"),  # 13 Dec 2026 is a Sunday
        ("hostel 3", "tomorrow", "Hostel 3", 1, "Idli sambar (fixture)"),
        ("Hostel-3", "Mon", "Hostel 3", 1, "Idli sambar (fixture)"),
        ("H1", "Sun", "Hostel 1", 7, "Poha (fixture)"),  # never Hostel 12
        ("demo house", "today", "Hostel 12", 7, "Upma (fixture)"),
    ],
)
async def test_mess_menu_matches_hostel_and_day(
    hostel, day, expected_hostel, expected_day, breakfast
) -> None:
    out = await tools.instiapp_mess_menu(InstiMessInput(hostel=hostel, day=day))
    assert out.hostel is not None and out.hostel.name == expected_hostel
    assert out.day == expected_day and [m.breakfast for m in out.hostel.mess] == [breakfast]


async def test_mess_menu_unknown_hostel_or_missing_day() -> None:
    unknown = await tools.instiapp_mess_menu(InstiMessInput(hostel="H99"))
    assert unknown.hostel is None and unknown.note.endswith("Hostels listed: H1, H3, H12.")
    assert (await tools.instiapp_mess_menu(InstiMessInput(hostel="1"))).hostel.name == "Hostel 1"
    missing = await tools.instiapp_mess_menu(InstiMessInput(hostel="H1", day="Wed"))
    assert (
        missing.hostel.mess == []
        and missing.note == "InstiApp lists no Wednesday menu for Hostel 1."
    )
    assert ev.from_insti_mess(missing) == ([], missing.note)


# ---------- evidence (what the model and the source cards get) ----------


async def test_evidence_is_tier_2_with_insti_app_links() -> None:
    items, _ = ev.from_insti_events(await tools.instiapp_events(InstiEventsInput(query="git")))
    item = items[0]
    assert item.kind == "doc" and item.tier == 2 and item.demo is True
    assert item.url == "https://insti.app/event/intro-to-git-workshop-fixture"
    assert "When: Mon 14 Dec 2026, 18:00 IST to Mon 14 Dec 2026, 20:00 IST" in item.text
    assert "Where: LH 101" in item.text and "Organised by: Demo Coding Club" in item.text
    assert "student-run" in item.issuer
    body, _ = ev.from_insti_bodies(await tools.instiapp_find_body(InstiBodyInput(name="literary")))
    assert body[0].url == "https://insti.app/org/demo-literary-club" and body[0].tier == 2
    mess, _ = ev.from_insti_mess(await tools.instiapp_mess_menu(InstiMessInput(hostel="H3")))
    assert mess[0].url == "https://insti.app/mess"
    assert mess[0].text.splitlines()[1:3] == [
        "Breakfast: Aloo paratha (fixture)",
        "Lunch: Veg biryani (fixture)",
    ]


# ---------- client: polite, cached, read-only ----------


@respx.mock
async def test_client_caches_and_sends_only_a_plain_get(monkeypatch) -> None:
    _live(monkeypatch)
    route = respx.get(f"{API}/bodies").mock(
        return_value=httpx.Response(200, json=load("bodies.json"))
    )
    first = await tools.instiapp_find_body(InstiBodyInput(name="coding"))
    second = await tools.instiapp_find_body(InstiBodyInput(name="literary"))
    assert route.call_count == 1  # second answer came from the cache
    assert (
        first.demo is False and first.fetched_at and second.bodies[0].name == "Demo Literary Club"
    )
    request = route.calls[0].request
    assert request.method == "GET" and "CampusPilot" in request.headers["User-Agent"]
    assert "authorization" not in request.headers and "cookie" not in request.headers


@respx.mock
async def test_client_waits_between_requests(monkeypatch) -> None:
    _live(monkeypatch, interval="2")
    respx.get(f"{API}/events").mock(return_value=httpx.Response(200, json=load("events.json")))
    respx.get(f"{API}/mess").mock(return_value=httpx.Response(200, json=load("mess.json")))
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(client.asyncio, "sleep", fake_sleep)
    await client.fetch("events")
    await client.fetch("mess")
    assert len(slept) == 1 and 1.5 < slept[0] <= 2.0


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(403), "InstiApp asks for a login for this data, so it is not read."),
        (httpx.Response(500), "InstiApp answered with HTTP 500."),
        (httpx.Response(200, text="<html>"), "InstiApp sent data in an unexpected format."),
        (httpx.ConnectError("down"), "InstiApp can't be reached right now."),
        (httpx.ReadTimeout("slow"), "InstiApp did not answer in time."),
    ],
)
@respx.mock
async def test_failures_become_friendly_tool_failures(monkeypatch, response, message) -> None:
    _live(monkeypatch)
    route = respx.get(f"{API}/mess")
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(return_value=response)
    with pytest.raises(ToolFailure, match=message.replace("(", r"\(").replace(")", r"\)")):
        await TOOLS["instiapp_mess_menu"].run(InstiMessInput(hostel="H3"))
    assert client._State.cache == {}  # failures are never cached


# ---------- registry and one chat turn ----------


def test_tools_are_offered_only_when_enabled(monkeypatch) -> None:
    insti = {"instiapp_events", "instiapp_find_body", "instiapp_mess_menu"}
    assert insti.isdisjoint(s.name for s in offered_tools(get_settings()))
    monkeypatch.setenv("INSTIAPP_ENABLED", "true")
    get_settings.cache_clear()
    assert insti <= {s.name for s in offered_tools(get_settings(), local_model=False)}
    monkeypatch.setenv("DEPLOY_MODE", "hosted")  # public data: not forced off in hosted mode
    get_settings.cache_clear()
    assert insti <= {s.name for s in offered_tools(get_settings(), local_model=False)}
    assert all(TOOLS[n].kind == "doc" for n in insti)


async def test_chat_turn_cites_instiapp_event(monkeypatch) -> None:
    monkeypatch.setenv("INSTIAPP_ENABLED", "true")
    get_settings.cache_clear()
    llm = ScriptedLLM(
        [LLMReply(tool_calls=[call("instiapp_events", query="git")]), LLMReply(content="")],
        stream_pieces=["Intro to Git workshop is on Mon 14 Dec at 18:00 in LH 101 [S1]."],
    )
    request = ChatRequest(message="any git workshop this week?")
    events = [e async for e in run_chat(request, llm, RunTrace(request_id="t1"))]
    sources = next(d for n, d in events if n == "sources")
    assert sources[0]["url"] == "https://insti.app/event/intro-to-git-workshop-fixture"
    assert sources[0]["demo"] is True
    done = done_of(events)
    assert done["citations"] == ["S1"] and done["answer_kind"] == "answer"
    tool_message = next(m for m in llm.chat_calls[1][0] if m["role"] == "tool")
    assert 'tier="2"' in tool_message["content"]
