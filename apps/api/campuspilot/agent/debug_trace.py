"""Per-question debug trace (ROADMAP B3).

When a local request sets `debug: true`, the orchestrator records which tools ran, with what
arguments, how long they took, and which document chunks came back with their scores. The
result is sent once, as a `trace` SSE event just before `done`, so a miss can be debugged in the
UI. Nothing here is logged or stored on the server, and hosted mode never builds a trace.

Only document chunks are listed. Moodle, Webmail and ASC results are counted, never copied.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from campuspilot.schemas.chat import TraceChunk, TraceEvent, TraceRouting, TraceTool
from campuspilot.schemas.tools import DocChunkHit
from campuspilot.tools.evidence import EvidenceStore

MAX_ARGS = 10
MAX_KEY_CHARS = 50
MAX_ARG_CHARS = 200
PREVIEW_CHARS = 160


def safe_arguments(arguments: Any) -> dict[str, str | int | float | bool | None]:
    """Tool arguments as short, JSON-safe scalars (long text trimmed, nested values as JSON)."""
    if not isinstance(arguments, dict):
        return {}
    out: dict[str, str | int | float | bool | None] = {}
    for key, value in list(arguments.items())[:MAX_ARGS]:
        name = str(key)[:MAX_KEY_CHARS]
        if value is None or isinstance(value, bool | int | float):
            out[name] = value
        elif isinstance(value, str):
            out[name] = value[:MAX_ARG_CHARS]
        else:
            try:
                text = json.dumps(value, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                text = type(value).__name__
            out[name] = text[:MAX_ARG_CHARS]
    return out


def _locator(hit: DocChunkHit) -> str | None:
    parts = [hit.heading_path] if hit.heading_path else []
    if hit.page is not None:
        parts.append(f"p. {hit.page}")
    return ", ".join(parts) or None


@dataclass
class DebugTrace:
    """Collects one answer's trace while the orchestrator runs."""

    routing: TraceRouting = "model"
    tools: list[TraceTool] = field(default_factory=list)
    _hits: list[tuple[int, int, DocChunkHit]] = field(default_factory=list)
    store: EvidenceStore | None = None

    def add_tool(
        self,
        name: str,
        kind: str,
        arguments: Any,
        ok: bool,
        duration_ms: int,
        *,
        auto: bool = False,
        hits: list[DocChunkHit] | None = None,
        cards: int | None = None,
    ) -> None:
        results = len(hits) if hits is not None else cards
        index = len(self.tools)
        self.tools.append(
            TraceTool(
                name=name,
                kind=kind,
                arguments=safe_arguments(arguments),
                state="done" if ok else "error",
                duration_ms=max(0, duration_ms),
                auto=auto,
                results=results,
            )
        )
        for rank, hit in enumerate(hits or [], start=1):
            self._hits.append((index, rank, hit))

    def to_event(self, citations: list[str]) -> dict[str, Any]:
        """The `trace` payload. `citations` are the validated ids from `done`."""
        evidence_of: dict[int, str] = {}
        if self.store is not None:
            for item in self.store.items:
                for chunk_id in item.chunk_ids:
                    evidence_of.setdefault(chunk_id, item.id)
        cited = set(citations)
        chunks = []
        for tool_index, rank, hit in self._hits:
            evidence_id = evidence_of.get(hit.chunk_id)
            chunks.append(
                TraceChunk(
                    tool_index=tool_index,
                    rank=rank,
                    chunk_id=hit.chunk_id,
                    source_id=hit.source_id,
                    title=hit.title,
                    locator=_locator(hit),
                    tier=hit.authority_tier,
                    score=round(hit.score, 3),
                    evidence_id=evidence_id,
                    cited=evidence_id is not None and evidence_id in cited,
                    preview=" ".join(hit.text.split())[:PREVIEW_CHARS],
                )
            )
        event = TraceEvent(routing=self.routing, tools=self.tools, chunks=chunks)
        return event.model_dump(mode="json")
