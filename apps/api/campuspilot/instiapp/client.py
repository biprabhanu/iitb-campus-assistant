"""A small, polite, read-only client for InstiApp's public endpoints (roadmap C6).

- GET only, no login, no cookies, no student data sent.
- One request at a time, at least `instiapp_min_interval_s` (default 2 s) apart.
- Responses are cached in memory for `instiapp_cache_ttl_s` (default 15 min).
- With CONNECTORS_DEMO=true it serves the clearly labelled fixtures in data/fixtures/instiapp
  and never touches the network. CI only ever uses fixtures or a mocked transport.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from campuspilot.config import REPO_ROOT, get_settings
from campuspilot.ingestion.fetcher import USER_AGENT

FIXTURE_DIR = REPO_ROOT / "data" / "fixtures" / "instiapp"
# Endpoint path -> fixture file (offline demo and tests).
ENDPOINTS = {"events": "events.json", "bodies": "bodies.json", "mess": "mess.json"}


class InstiAppError(Exception):
    """InstiApp could not be read. `message` is friendly and safe to show."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class _State:
    lock: asyncio.Lock | None = None
    last_request: float = 0.0
    cache: dict[str, tuple[float, Any, str]] = {}


def reset_cache() -> None:
    """Forget cached responses and the politeness clock (tests)."""
    _State.cache = {}
    _State.last_request = 0.0
    _State.lock = None


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def fetch(endpoint: str) -> tuple[Any, str, bool]:
    """Return (json payload, fetched_at ISO, demo) for one public endpoint."""
    if endpoint not in ENDPOINTS:
        raise ValueError(f"unknown InstiApp endpoint: {endpoint}")
    settings = get_settings()
    if settings.connectors_demo:
        payload = json.loads((FIXTURE_DIR / ENDPOINTS[endpoint]).read_text(encoding="utf-8"))
        return payload, _now_iso(), True

    cached = _State.cache.get(endpoint)
    if cached and cached[0] > time.monotonic():
        return cached[1], cached[2], False

    if _State.lock is None:
        _State.lock = asyncio.Lock()
    async with _State.lock:
        cached = _State.cache.get(endpoint)  # another call may have filled it while we waited
        if cached and cached[0] > time.monotonic():
            return cached[1], cached[2], False
        wait = _State.last_request + settings.instiapp_min_interval_s - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        url = f"{settings.instiapp_api_base.rstrip('/')}/{endpoint}"
        try:
            async with httpx.AsyncClient(
                timeout=settings.instiapp_timeout_s,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                follow_redirects=False,
            ) as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise InstiAppError("InstiApp did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise InstiAppError("InstiApp can't be reached right now.") from exc
        finally:
            _State.last_request = time.monotonic()
        if response.status_code in (401, 403):
            raise InstiAppError("InstiApp asks for a login for this data, so it is not read.")
        if response.status_code != 200:
            raise InstiAppError(f"InstiApp answered with HTTP {response.status_code}.")
        try:
            payload = response.json()
        except ValueError as exc:
            raise InstiAppError("InstiApp sent data in an unexpected format.") from exc
        fetched_at = _now_iso()
        _State.cache[endpoint] = (
            time.monotonic() + settings.instiapp_cache_ttl_s,
            payload,
            fetched_at,
        )
        return payload, fetched_at, False
