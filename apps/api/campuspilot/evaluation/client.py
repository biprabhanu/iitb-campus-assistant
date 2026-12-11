"""Ask the chat API one question and record what the SSE stream said.

Works with a real `httpx.Client` (local or hosted API) and with FastAPI's `TestClient`
(the offline mock run), because both are httpx clients.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from campuspilot.ingestion.demo import DEMO_SOURCES
from campuspilot.ingestion.registry import load_registry


def known_source_ids(include_demo: bool = True) -> set[str]:
    """Registry ids (plus the SRC-DEMO-* fixture sources used by the mock run)."""
    ids = {row.id for row in load_registry()}
    if include_demo:
        ids |= {source.id for source in DEMO_SOURCES.values()}
    return ids


class SourceMapper:
    """Turns a cited URL into a registry id (via indexed documents, else the registry URL)."""

    def __init__(self, db_path: Path | None) -> None:
        self.doc_urls: dict[str, str] = {}
        if db_path is not None and db_path.exists():
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                self.doc_urls = dict(conn.execute("SELECT url, source_id FROM documents"))
            finally:
                conn.close()
        rows = list(load_registry()) + list(DEMO_SOURCES.values())
        self.registry_urls = {row.url.rstrip("/"): row.id for row in rows}

    def source_id(self, url: str) -> str | None:
        if url in self.doc_urls:
            return self.doc_urls[url]
        return self.registry_urls.get(url.rstrip("/"))


def read_sse(response: httpx.Response, started: float) -> Iterator[tuple[str, Any, float]]:
    """Yield (event name, data, seconds since start) for each server-sent event."""
    name = None
    for line in response.iter_lines():
        if line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: ") and name:
            yield name, json.loads(line.removeprefix("data: ")), time.monotonic() - started
            name = None


def ask(client: httpx.Client, api: str, question: str) -> dict[str, Any]:
    """Send one question; return sources, done, answer text, error code and timings."""
    out: dict[str, Any] = {
        "sources": [],
        "done": None,
        "answer": "",
        "error": None,
        "ttft_s": None,
        "total_s": None,
    }
    started = time.monotonic()
    pieces: list[str] = []
    try:
        with client.stream("POST", f"{api}/v1/chat", json={"message": question}) as response:
            if response.status_code != 200:
                out["error"] = f"HTTP_{response.status_code}"
                return out
            for name, data, elapsed in read_sse(response, started):
                if name == "token":
                    if out["ttft_s"] is None:
                        out["ttft_s"] = elapsed
                    pieces.append(data.get("text", ""))
                elif name == "sources":
                    out["sources"] = data
                elif name == "done":
                    out["done"] = data
                elif name == "error":
                    out["error"] = data.get("code", "UNKNOWN")
    except httpx.HTTPError as exc:
        out["error"] = type(exc).__name__
    out["answer"] = "".join(pieces)
    out["total_s"] = time.monotonic() - started
    return out
