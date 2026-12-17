"""Grounding guard (ROADMAP B1): search before answering, cite or regenerate once, else abstain.

All offline: a scripted model in `byok` mode stands in for a hosted provider (Groq etc.).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import respx

from campuspilot.agent.citations import CitationFilter
from campuspilot.agent.orchestrator import (
    ABSTAIN_TEXT,
    REGENERATE_TEXT,
    UNCITED_LIMITATION,
    AbstainFilter,
    AnswerState,
    filtered_answer,
)
from campuspilot.config import get_settings
from campuspilot.llm.base import LLMReply, Message
from tests.backend_helpers import (
    ScriptedLLM,
    answer_text,
    call,
    done_of,
    install_fake_tools,
    names,
    parse_sse,
)
from tests.hosted_helpers import GROQ_URL, HEADERS, completion, hosted_client, sse_stream, tool_call
from tests.qa_helpers import run

SEARCH = LLMReply(tool_calls=[call("search_campus_docs", query="semester start")])


class TwoStreams(ScriptedLLM):
    """A scripted model whose stream() plays a different script on each call."""

    def __init__(self, replies: list[LLMReply], streams: list[list[str]], mode: str = "byok"):
        super().__init__(replies, mode=mode)
        self._streams = list(streams)
        self.streamed: list[list[Message]] = []

    async def stream(self, messages: list[Message]) -> AsyncIterator[str]:
        self.stream_calls += 1
        self.streamed.append(list(messages))
        self.chat_calls.append((list(messages), None))
        for piece in self._streams.pop(0) if self._streams else []:
            yield piece


def tokens(events) -> list[str]:
    return [d["text"] for n, d in events if n == "token"]


def set_guard(monkeypatch, value: str) -> None:
    monkeypatch.setenv("GROUNDING_GUARD", value)
    get_settings.cache_clear()


# ---------- cite or regenerate once, else abstain ----------


async def test_cited_answer_streams_once(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes begin ", "on 3 Aug [S1]", ". More text."]])
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin on 3 Aug [S1]. More text."
    assert llm.stream_calls == 1
    done = done_of(events)
    assert done["answer_kind"] == "answer" and done["citations"] == ["S1"]
    assert done["limitations"] == []


async def test_text_before_the_first_citation_is_held_then_released(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes ", "begin ", "[S", "1].", " Bring ID."]])
    events, _ = await run(llm)
    assert tokens(events) == ["Classes begin [S1].", " Bring ID."]


async def test_uncited_answer_is_regenerated_and_draft_never_shown(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams(
        [SEARCH],
        [["Classes begin on 3 August."], ["Classes begin on 3 August [S1]."]],
    )
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin on 3 August [S1]."
    assert llm.stream_calls == 2
    retry = llm.streamed[1]
    assert retry[-1] == {"role": "user", "content": REGENERATE_TEXT}
    assert retry[-2] == {"role": "assistant", "content": "Classes begin on 3 August."}
    assert retry[:-2] == llm.streamed[0]  # same evidence, nothing else changed
    done = done_of(events)
    assert done["answer_kind"] == "answer" and done["citations"] == ["S1"]
    assert UNCITED_LIMITATION not in done["limitations"]


async def test_still_uncited_after_retry_abstains_with_office_links(monkeypatch) -> None:
    fakes = install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes begin in August."], ["They begin in August."]])
    events, _ = await run(llm)
    assert answer_text(events) == ABSTAIN_TEXT
    assert "August" not in answer_text(events)
    done = done_of(events)
    assert done["answer_kind"] == "abstain" and done["citations"] == []
    assert UNCITED_LIMITATION in done["limitations"]
    assert done["office_links"] and len(fakes.link) == 1  # looked up by the backend


async def test_invented_citation_counts_as_uncited(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes begin [S9]."], ["Classes begin [S1]."]])
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin [S1]."
    assert llm.stream_calls == 2
    assert done_of(events)["citations"] == ["S1"]


async def test_empty_answer_is_regenerated_without_an_empty_assistant_turn(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [[], ["Classes begin [S1]."]])
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin [S1]."
    retry = llm.streamed[1]
    assert retry[-1]["content"] == REGENERATE_TEXT
    assert retry[-2]["role"] != "assistant" or retry[-2].get("tool_calls")


async def test_model_abstain_is_not_regenerated(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["ABSTAIN: not in the documents."]])
    events, _ = await run(llm)
    assert answer_text(events) == ABSTAIN_TEXT
    assert llm.stream_calls == 1
    done = done_of(events)
    assert done["answer_kind"] == "abstain"
    assert UNCITED_LIMITATION not in done["limitations"]


async def test_retry_that_abstains_gives_the_fixed_sentence_once(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Probably August."], ["ABSTAIN: I could not find it."]])
    events, _ = await run(llm)
    assert answer_text(events) == ABSTAIN_TEXT
    done = done_of(events)
    assert done["answer_kind"] == "abstain"
    assert UNCITED_LIMITATION not in done["limitations"]  # the model abstained by itself


async def test_small_talk_is_not_gated(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([LLMReply(content="Hello! Ask me about IIT Bombay.")], [])
    events, _ = await run(llm, "hi")
    assert answer_text(events) == "Hello! Ask me about IIT Bombay."
    assert llm.stream_calls == 0 and "sources" not in names(events)


async def test_mixed_moodle_and_docs_turn_gates_only_the_model_part(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams(
        [LLMReply(tool_calls=[call("get_my_deadlines"), call("search_campus_docs", query="x")])],
        [["Exams start soon."], ["Exams start in November [S1]."]],
    )
    events, _ = await run(llm, "what is due and when do exams start?")
    text = answer_text(events)
    assert text.endswith("Exams start in November [S1].")
    assert "Exams start soon." not in text
    assert done_of(events)["answer_kind"] == "answer"


@respx.mock
def test_hosted_groq_uncited_answer_is_regenerated_over_http(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    route = respx.post(GROQ_URL).mock(
        side_effect=[
            completion(tool_calls=[tool_call("search_campus_docs", query="calendar")]),
            sse_stream("Classes start ", "in August."),
            sse_stream("Classes start 3 Aug ", "[S1]."),
        ]
    )
    client = hosted_client(monkeypatch)
    body = {"message": "when does the semester start?"}
    events = parse_sse(client.post("/v1/chat", json=body, headers=HEADERS).text)
    assert answer_text(events) == "Classes start 3 Aug [S1]."
    assert done_of(events)["citations"] == ["S1"]
    assert route.call_count == 3
    retry = json.loads(route.calls[2].request.content)["messages"]
    assert retry[-1] == {"role": "user", "content": REGENERATE_TEXT}
    assert retry[-2] == {"role": "assistant", "content": "Classes start in August."}


# ---------- search before answering ----------


async def test_link_only_routing_gets_a_backend_search(monkeypatch) -> None:
    fakes = install_fake_tools(monkeypatch)
    llm = TwoStreams(
        [LLMReply(tool_calls=[call("get_official_link", topic="calendar")])],
        [["Classes begin on 3 Aug [S2]."]],
    )
    events, trace = await run(llm, "When do classes begin this semester?")
    assert trace.tools == ["get_official_link", "search_campus_docs"]
    assert len(fakes.search) == 1
    assert fakes.search[0].query == "When do classes begin this semester?"
    states = [(d["name"], d["state"]) for n, d in events if n == "tool"]
    assert ("search_campus_docs", "done") in states
    assert len(next(d for n, d in events if n == "sources")) == 2  # portal + document
    assert done_of(events)["citations"] == ["S2"]


async def test_no_extra_search_when_the_router_already_searched(monkeypatch) -> None:
    fakes = install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes begin [S1]."]])
    _, trace = await run(llm)
    assert trace.tools == ["search_campus_docs"] and len(fakes.search) == 1


# ---------- who the guard applies to ----------


async def test_local_model_is_unchanged_by_default(monkeypatch) -> None:
    fakes = install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes begin in August."]], mode="live")
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin in August."
    assert llm.stream_calls == 1 and done_of(events)["answer_kind"] == "answer"
    link_only = TwoStreams(
        [LLMReply(tool_calls=[call("get_official_link", topic="x")])], [["See [S1]."]], mode="live"
    )
    _, trace = await run(link_only, "When do classes begin?")
    assert trace.tools == ["get_official_link"] and len(fakes.search) == 1  # first run only


async def test_fallback_model_is_guarded_by_default(monkeypatch) -> None:
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["No cite."], ["Still none."]], mode="fallback")
    events, _ = await run(llm)
    assert done_of(events)["answer_kind"] == "abstain"


async def test_guard_all_covers_the_local_model(monkeypatch) -> None:
    set_guard(monkeypatch, "all")
    install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["No cite."], ["Classes begin [S1]."]], mode="live")
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin [S1]." and llm.stream_calls == 2


async def test_guard_off_lets_uncited_text_through(monkeypatch) -> None:
    set_guard(monkeypatch, "off")
    fakes = install_fake_tools(monkeypatch)
    llm = TwoStreams([SEARCH], [["Classes begin in August."]])
    events, _ = await run(llm)
    assert answer_text(events) == "Classes begin in August." and llm.stream_calls == 1
    link_only = TwoStreams(
        [LLMReply(tool_calls=[call("get_official_link", topic="x")])], [["See [S1]."]]
    )
    _, trace = await run(link_only, "When do classes begin?")
    assert trace.tools == ["get_official_link"] and len(fakes.search) == 1  # first run only


def test_guard_setting_defaults_to_cloud() -> None:
    assert get_settings().grounding_guard == "cloud"


# ---------- the gate on its own ----------


async def _pieces(items: list[str]) -> AsyncIterator[str]:
    for item in items:
        yield item


async def _collect(items: list[str], released: bool) -> tuple[list[str], AnswerState]:
    state = AnswerState(AbstainFilter(), CitationFilter({"S1", "M1"}), released=released)
    out: list[Any] = [t async for t in filtered_answer(_pieces(items), state)]
    return out, state


async def test_gate_releases_on_a_moodle_citation_and_holds_otherwise() -> None:
    out, state = await _collect(["Due Friday ", "[M1]."], released=False)
    assert out == ["Due Friday [M1]."] and state.released
    out, state = await _collect(["No marker here."], released=False)
    assert out == [] and not state.released and state.held == "No marker here."
    out, state = await _collect(["No marker here."], released=True)
    assert out == ["No marker here."]
