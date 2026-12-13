"""ResoBin public data (roadmap C7): parsers, tools, polite client, registry and one chat turn.

Everything is offline: fixtures from data/fixtures/resobin, or a mocked transport (respx).
"""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from pydantic import ValidationError

from campuspilot.agent.orchestrator import RunTrace, run_chat
from campuspilot.config import REPO_ROOT, get_settings
from campuspilot.llm.base import LLMReply
from campuspilot.resobin import client, tools
from campuspilot.schemas.chat import ChatRequest
from campuspilot.schemas.resobin import ResoBinResourcesInput, ResoBinReviewsInput
from campuspilot.tools.registry import TOOLS, ToolFailure, offered_tools
from tests.backend_helpers import ScriptedLLM, call, done_of

FIXTURE = REPO_ROOT / "data" / "fixtures" / "resobin" / "IE611.json"
API = "https://resobin.gymkhana.iitb.ac.in/api"
RESOBIN_TOOLS = {"resobin_course_reviews", "resobin_course_resources"}


def load(kind: str):
    return json.loads(FIXTURE.read_text(encoding="utf-8"))[kind]


@pytest.fixture(autouse=True)
def _resobin(monkeypatch):
    client.reset_cache()
    monkeypatch.setenv("CONNECTORS_DEMO", "true")  # fixtures; tests that hit respx turn it off
    get_settings.cache_clear()
    yield
    client.reset_cache()


def _live(monkeypatch, interval: str = "0") -> None:
    monkeypatch.setenv("CONNECTORS_DEMO", "false")
    monkeypatch.setenv("RESOBIN_MIN_INTERVAL_S", interval)
    get_settings.cache_clear()


# ---------- input ----------


@pytest.mark.parametrize("raw", ["IE 611", "ie611", "IE-611", " Ie 611 "])
def test_course_codes_are_normalised(raw: str) -> None:
    assert ResoBinReviewsInput(course=raw).course == "IE611"
    assert ResoBinResourcesInput(course="cs 101a").course == "CS101A"


@pytest.mark.parametrize("raw", ["optimisation", "IE 61", "../admin", "IE611; DROP"])
def test_bad_course_codes_are_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        ResoBinReviewsInput(course=raw)


# ---------- parsers ----------


def test_review_parser_skips_malformed_rows_and_drops_authors() -> None:
    reviews = tools.parse_reviews(load("reviews"))
    assert [r.id for r in reviews] == ["101", "102", "103", "105"]  # no id / blank text skipped
    first = reviews[0]
    assert first.text.startswith("Demo review (fixture): weekly problem sets take about 6 hours")
    assert "<" not in first.text and first.posted == "2026-05-02" and first.votes == 3
    assert reviews[1].text.endswith("& the endsem was fair.") and reviews[1].votes == 12
    assert reviews[3].posted is None and reviews[3].votes == 0  # bad date, boolean votes
    dumped = json.dumps([r.model_dump() for r in reviews])
    assert "Demo Student" not in dumped and "demo-roll" not in dumped
    assert tools.parse_reviews(load("reviews")["results"])[0].id == "101"  # bare list too
    assert tools.parse_reviews({"unexpected": 1}) == [] and tools.parse_reviews("x") == []


def test_resource_parser_keeps_descriptions_not_files_or_uploaders() -> None:
    resources = tools.parse_resources(load("resources"))
    assert [r.id for r in resources] == ["201", "202"]
    assert resources[0].description == "Scanned demo paper, fixture only."
    assert resources[0].modules == ["Linear programming"] and resources[0].tags == ["Past paper"]
    assert resources[1].modules == ["Duality"] and resources[1].tags == ["Notes"]
    dumped = json.dumps([r.model_dump() for r in resources])
    assert "example.invalid" not in dumped and "Demo Uploader" not in dumped


def test_long_review_is_clipped() -> None:
    reviews = tools.parse_reviews([{"id": 1, "body": "word " * 400}])
    assert len(reviews[0].text) == tools.MAX_REVIEW_CHARS and reviews[0].text.endswith("...")


# ---------- tools and evidence (demo fixtures) ----------


async def test_reviews_ranked_by_upvotes_then_date() -> None:
    out = await tools.resobin_course_reviews(ResoBinReviewsInput(course="IE 611", limit=3))
    assert out.demo is True and out.course == "IE611" and out.total == 4
    assert [r.id for r in out.reviews] == ["102", "101", "103"]
    items, note = tools.from_reviews(out)
    assert note == "" and len(items) == 1
    item = items[0]
    assert item.tier == 2 and item.kind == "doc" and item.demo is True
    assert item.url == "https://resobin.gymkhana.iitb.ac.in/courses/IE611"
    assert item.issuer == "ResoBin (IIT Bombay Gymkhana DevCom, student-run)"
    assert "students' opinions, not official rules" in item.text and "3 of 4 shown" in item.text
    assert "- (2025-12-01, 12 upvotes) Demo review (fixture): the midsem" in item.text
    block = item.to_block()
    assert 'tier="2"' in block and 'demo="true"' in block


async def test_resources_newest_first() -> None:
    out = await tools.resobin_course_resources(ResoBinResourcesInput(course="IE611"))
    assert [r.id for r in out.resources] == ["202", "201"] and out.total == 2
    items, _ = tools.from_resources(out)
    assert "not checked by the course staff" in items[0].text
    assert (
        "- Demo midsem paper 2025 (fixture) (Linear programming; tags: Past paper; 2025-10-10): "
        "Scanned demo paper, fixture only." in items[0].text
    )


async def test_unknown_course_gives_a_note_and_no_evidence() -> None:
    out = await tools.resobin_course_reviews(ResoBinReviewsInput(course="ZZ 999"))
    assert out.reviews == [] and out.note == "ResoBin has no public reviews for ZZ999."
    assert tools.from_reviews(out) == ([], out.note)
    res = await tools.resobin_course_resources(ResoBinResourcesInput(course="ZZ 999"))
    assert tools.from_resources(res) == ([], "ResoBin lists no public resources for ZZ999.")


# ---------- client: polite, cached, read-only ----------


@respx.mock
async def test_client_caches_and_sends_only_a_plain_get(monkeypatch) -> None:
    _live(monkeypatch)
    route = respx.get(f"{API}/courses/IE611/reviews").mock(
        return_value=httpx.Response(200, json=load("reviews"))
    )
    first = await tools.resobin_course_reviews(ResoBinReviewsInput(course="IE 611"))
    second = await tools.resobin_course_reviews(ResoBinReviewsInput(course="ie611", limit=1))
    assert route.call_count == 1  # the second answer came from the cache
    assert first.demo is False and first.fetched_at and len(second.reviews) == 1
    request = route.calls[0].request
    assert request.method == "GET" and "CampusPilot" in request.headers["User-Agent"]
    assert "authorization" not in request.headers and "cookie" not in request.headers


@respx.mock
async def test_client_waits_between_requests(monkeypatch) -> None:
    _live(monkeypatch, interval="2")
    respx.get(f"{API}/courses/IE611/reviews").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{API}/courses/IE611/resources").mock(return_value=httpx.Response(200, json=[]))
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(client.asyncio, "sleep", fake_sleep)
    await client.fetch("IE611", "reviews")
    await client.fetch("IE611", "resources")
    assert len(slept) == 1 and 1.5 < slept[0] <= 2.0


@respx.mock
async def test_404_means_no_data_and_is_cached(monkeypatch) -> None:
    _live(monkeypatch)
    route = respx.get(f"{API}/courses/ZZ999/resources").mock(return_value=httpx.Response(404))
    out = await TOOLS["resobin_course_resources"].run(ResoBinResourcesInput(course="ZZ999"))
    assert out.resources == [] and out.note == "ResoBin lists no public resources for ZZ999."
    await TOOLS["resobin_course_resources"].run(ResoBinResourcesInput(course="ZZ999"))
    assert route.call_count == 1


LOGIN = "ResoBin asks for a login for this data, so it is not read."


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(401), LOGIN),
        (httpx.Response(403), LOGIN),
        (httpx.Response(302, headers={"Location": "https://sso.example.invalid/login"}), LOGIN),
        (httpx.Response(500), "ResoBin answered with HTTP 500."),
        (httpx.Response(200, text="<html>"), "ResoBin sent data in an unexpected format."),
        (httpx.ConnectError("down"), "ResoBin can't be reached right now."),
        (httpx.ReadTimeout("slow"), "ResoBin did not answer in time."),
    ],
)
@respx.mock
async def test_failures_become_friendly_tool_failures(monkeypatch, response, message) -> None:
    _live(monkeypatch)
    route = respx.get(f"{API}/courses/IE611/reviews")
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(return_value=response)
    with pytest.raises(ToolFailure, match=message.replace("(", r"\(").replace(")", r"\)")):
        await TOOLS["resobin_course_reviews"].run(ResoBinReviewsInput(course="IE611"))
    assert client._State.cache == {}  # failures are never cached
    assert route.call_count == 1  # and never retried around a login wall


# ---------- registry and one chat turn ----------


def test_tools_are_offered_only_when_enabled(monkeypatch) -> None:
    assert RESOBIN_TOOLS.isdisjoint(s.name for s in offered_tools(get_settings()))
    monkeypatch.setenv("RESOBIN_ENABLED", "true")
    get_settings.cache_clear()
    assert {s.name for s in offered_tools(get_settings(), local_model=False)} >= RESOBIN_TOOLS
    monkeypatch.setenv("DEPLOY_MODE", "hosted")  # public data: not forced off in hosted mode
    get_settings.cache_clear()
    assert {s.name for s in offered_tools(get_settings(), local_model=False)} >= RESOBIN_TOOLS
    assert all(TOOLS[n].kind == "doc" and not TOOLS[n].local_only for n in RESOBIN_TOOLS)


async def test_chat_turn_cites_resobin_reviews(monkeypatch) -> None:
    monkeypatch.setenv("RESOBIN_ENABLED", "true")
    get_settings.cache_clear()
    llm = ScriptedLLM(
        [
            LLMReply(tool_calls=[call("resobin_course_reviews", course="IE 611")]),
            LLMReply(content=""),
        ],
        stream_pieces=["Students on ResoBin say the problem sets take about 6 hours [S1]."],
    )
    request = ChatRequest(message="how heavy is IE 611 according to students?")
    events = [e async for e in run_chat(request, llm, RunTrace(request_id="t1"))]
    sources = next(d for n, d in events if n == "sources")
    assert sources[0]["url"] == "https://resobin.gymkhana.iitb.ac.in/courses/IE611"
    assert sources[0]["demo"] is True
    done = done_of(events)
    assert done["citations"] == ["S1"] and done["answer_kind"] == "answer"
    tool_message = next(m for m in llm.chat_calls[1][0] if m["role"] == "tool")
    assert 'tier="2"' in tool_message["content"]
    assert "Demo Student" not in tool_message["content"]  # authors never reach the model
