"""ROADMAP B3: the per-question debug trace (`trace` SSE event, local mode, debug only)."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from campuspilot.agent.debug_trace import MAX_ARG_CHARS, PREVIEW_CHARS, safe_arguments
from campuspilot.agent.orchestrator import RunTrace, run_chat
from campuspilot.config import get_settings
from campuspilot.llm.base import LLMReply
from campuspilot.main import create_app
from campuspilot.schemas.chat import ChatRequest, TraceEvent
from tests.backend_helpers import (
    ScriptedLLM,
    call,
    done_of,
    install_fake_tools,
    make_hit,
    names,
    parse_sse,
)


async def run(llm: Any, message: str = "when does the semester start?", debug: bool = True):
    request = ChatRequest(message=message, debug=debug)
    return [e async for e in run_chat(request, llm, RunTrace(request_id="t1"))]


def trace_of(events: list[tuple[str, Any]]) -> dict[str, Any]:
    found = [d for n, d in events if n == "trace"]
    assert len(found) == 1, names(events)
    TraceEvent.model_validate(found[0])  # the payload matches the schema
    return found[0]


def search_then_answer(answer: str = "Classes start 3 Aug [S1].") -> ScriptedLLM:
    return ScriptedLLM(
        [LLMReply(tool_calls=[call("search_campus_docs", query="semester start")])],
        stream_pieces=[answer],
    )


async def test_no_trace_unless_the_request_asks(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    events = await run(search_then_answer(), debug=False)
    assert "trace" not in names(events)
    assert ChatRequest(message="hi").debug is False


async def test_trace_comes_right_before_done(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    events = await run(search_then_answer())
    order = names(events)
    assert order[-2:] == ["trace", "done"]
    assert order.index("token") < order.index("trace")


async def test_model_chosen_search_lists_tool_and_ranked_chunks(monkeypatch) -> None:
    other = make_hit(
        2,
        text="Exams   in\nNovember. " + "x" * 400,
        url="https://www.iitb.ac.in/exams.pdf",
        document_id=2,
        title="Exam schedule",
        heading_path="",
        page=None,
        authority_tier=2,
        score=1.23456,
    )
    install_fake_tools(monkeypatch, hits=[make_hit(1), other])
    events = await run(search_then_answer())
    trace = trace_of(events)

    assert trace["routing"] == "model"
    [tool] = trace["tools"]
    assert tool["name"] == "search_campus_docs" and tool["kind"] == "doc"
    assert tool["arguments"] == {"query": "semester start"}
    assert tool["state"] == "done" and tool["auto"] is False and tool["results"] == 2
    assert isinstance(tool["duration_ms"], int) and tool["duration_ms"] >= 0

    first, second = trace["chunks"]
    assert (first["tool_index"], first["rank"], first["chunk_id"]) == (0, 1, 1)
    assert first["source_id"] == "cal" and first["tier"] == 1 and first["score"] == 3.0
    assert first["locator"] == "Autumn, p. 2"
    assert first["evidence_id"] == "S1" and first["cited"] is True
    assert (second["rank"], second["evidence_id"], second["cited"]) == (2, "S2", False)
    assert second["score"] == 1.235 and second["locator"] is None
    assert second["preview"].startswith("Exams in November.")  # whitespace collapsed
    assert len(second["preview"]) == PREVIEW_CHARS
    assert done_of(events)["citations"] == ["S1"]


async def test_forced_search_is_marked_auto(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = ScriptedLLM([LLMReply(content="")], stream_pieces=["Answer [S1]."])
    trace = trace_of(await run(llm, "what are the mess timings in hostel 3?"))
    assert trace["routing"] == "forced_search"
    assert [(t["name"], t["auto"]) for t in trace["tools"]] == [("search_campus_docs", True)]


async def test_small_talk_has_no_tools(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = ScriptedLLM([LLMReply(content="Hello! Ask me about IITB.")])
    trace = trace_of(await run(llm, "hi"))
    assert trace == {"routing": "no_tools", "tools": [], "chunks": []}


async def test_automatic_official_link_lookup_is_listed(monkeypatch) -> None:
    monkeypatch.setenv("AUTO_OFFICIAL_LINKS", "true")
    get_settings.cache_clear()
    install_fake_tools(monkeypatch)
    trace = trace_of(await run(search_then_answer(), "how do I complain about the hostel?"))
    assert [(t["name"], t["auto"]) for t in trace["tools"]] == [
        ("search_campus_docs", False),
        ("get_official_link", True),
    ]
    link = trace["tools"][1]
    assert link["arguments"] == {"topic": "how do I complain about the hostel?"}
    assert link["results"] is None  # links are not chunks
    assert [c["tool_index"] for c in trace["chunks"]] == [0]


async def test_precheck_clarification_is_traced(monkeypatch) -> None:
    monkeypatch.setenv("CLARIFY_PRECHECK", "true")
    get_settings.cache_clear()
    install_fake_tools(monkeypatch)
    verdict = '{"clarify": true, "question": "Which programme?", "options": ["UG", "PG"]}'
    events = await run(ScriptedLLM([LLMReply(content=verdict)]), "Can I change my room?")
    trace = trace_of(events)
    assert trace["routing"] == "clarify_precheck"
    assert [(t["name"], t["kind"], t["auto"]) for t in trace["tools"]] == [
        ("ask_clarification", "control", True)
    ]
    assert done_of(events)["answer_kind"] == "clarify"


async def test_failed_tool_is_traced_as_error(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = ScriptedLLM(
        [LLMReply(tool_calls=[call("search_campus_docs", k=99)])],  # missing query, k too big
        stream_pieces=["ABSTAIN: nothing"],
    )
    trace = trace_of(await run(llm))
    [tool] = trace["tools"]
    assert tool["state"] == "error" and tool["results"] is None
    assert tool["arguments"] == {"k": 99}
    assert trace["chunks"] == []


async def test_moodle_results_are_counted_never_copied(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = ScriptedLLM([LLMReply(tool_calls=[call("get_my_deadlines", days=7)])])
    events = await run(llm, "what is due this week?")
    trace = trace_of(events)
    assert [(t["name"], t["kind"]) for t in trace["tools"]] == [("get_my_deadlines", "moodle")]
    assert trace["chunks"] == []
    text = json.dumps(trace)
    assert "Quiz 2" not in text and "IE624" not in text
    assert done_of(events)["answer_kind"] == "moodle"


async def test_hosted_mode_never_sends_a_trace(monkeypatch) -> None:
    monkeypatch.setenv("DEPLOY_MODE", "hosted")
    get_settings.cache_clear()
    install_fake_tools(monkeypatch)
    llm = ScriptedLLM(
        [LLMReply(tool_calls=[call("search_campus_docs", query="semester")])],
        stream_pieces=["Answer [S1]."],
        mode="byok",
    )
    events = await run(llm)
    assert "trace" not in names(events) and names(events)[-1] == "done"


def test_safe_arguments_trims_and_flattens() -> None:
    args = {
        "query": "q" * 500,
        "k": 3,
        "flag": True,
        "none": None,
        "nested": {"a": [1, 2]},
        "k" * 80: "long key",
    }
    out = safe_arguments(args)
    assert out["query"] == "q" * MAX_ARG_CHARS
    assert out["k"] == 3 and out["flag"] is True and out["none"] is None
    assert out["nested"] == '{"a": [1, 2]}'
    assert out["k" * 50] == "long key"
    assert safe_arguments(["not", "a", "dict"]) == {}
    assert len(safe_arguments({str(i): i for i in range(30)})) == 10


def test_api_streams_trace_event_in_local_mock_mode(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    monkeypatch.setenv("CAMPUSPILOT_MOCK_LLM", "true")
    get_settings.cache_clear()
    client = TestClient(create_app())
    body = {"message": "show the academic calendar", "debug": True}
    events = parse_sse(client.post("/v1/chat", json=body).text)
    assert names(events)[-2:] == ["trace", "done"]
    trace = trace_of(events)
    assert trace["tools"][0]["name"] == "search_campus_docs"
    assert trace["chunks"][0]["evidence_id"] == "S1"

    plain = parse_sse(client.post("/v1/chat", json={"message": "show the academic calendar"}).text)
    assert "trace" not in names(plain)


async def test_grounding_guard_search_is_listed_as_auto(monkeypatch) -> None:
    # B1's backend search (router only looked up a link) must show in B3's trace as `auto`.
    monkeypatch.setenv("GROUNDING_GUARD", "all")
    get_settings.cache_clear()
    install_fake_tools(monkeypatch)
    llm = ScriptedLLM(
        [LLMReply(tool_calls=[call("get_official_link", topic="calendar")])],
        stream_pieces=["Classes begin on 3 Aug [S2]."],
    )
    trace = trace_of(await run(llm, "When do classes begin this semester?"))
    assert [(t["name"], t["auto"]) for t in trace["tools"]] == [
        ("get_official_link", False),
        ("search_campus_docs", True),
    ]
    guard_search = trace["tools"][1]
    assert guard_search["arguments"] == {"query": "When do classes begin this semester?"}
    assert guard_search["state"] == "done" and isinstance(guard_search["duration_ms"], int)
