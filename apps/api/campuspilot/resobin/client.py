"""A small, polite, read-only client for ResoBin's public endpoints (roadmap C7).

- GET only, no login, no cookies, no student data sent.
- One request at a time, at least `resobin_min_interval_s` (default 2 s) apart.
- Responses are cached in memory for `resobin_cache_ttl_s` (default 15 min). Failures are not.
- 401/403 means ResoBin wants a login for that data: it is reported and never worked around.
- With CONNECTORS_DEMO=true it serves the clearly labelled fixtures in data/fixtures/resobin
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

FIXTURE_DIR = REPO_ROOT / "data" / "fixtures" / "resobin"
KINDS = ("reviews", "resources")


class ResoBinError(Exception):
    """ResoBin could not be read. `message` is friendly and safe to show."""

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


def _fixture(code: str, kind: str) -> Any:
    path = FIXTURE_DIR / f"{code}.json"
    if not path.is_file():
        return []  # the demo knows only a few courses
    return json.loads(path.read_text(encoding="utf-8")).get(kind, [])


async def fetch(code: str, kind: str) -> tuple[Any, str, bool]:
    """Return (json payload, fetched_at ISO, demo) for `courses/<code>/<kind>`.

    `code` must already be normalised (schemas.resobin.normalize_course_code).
    """
    if kind not in KINDS:
        raise ValueError(f"unknown ResoBin endpoint: {kind}")
    settings = get_settings()
    if settings.connectors_demo:
        return _fixture(code, kind), _now_iso(), True

    path = f"courses/{code}/{kind}"
    cached = _State.cache.get(path)
    if cached and cached[0] > time.monotonic():
        return cached[1], cached[2], False

    if _State.lock is None:
        _State.lock = asyncio.Lock()
    async with _State.lock:
        cached = _State.cache.get(path)  # another call may have filled it while we waited
        if cached and cached[0] > time.monotonic():
            return cached[1], cached[2], False
        wait = _State.last_request + settings.resobin_min_interval_s - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        url = f"{settings.resobin_api_base.rstrip('/')}/{path}"
        try:
            async with httpx.AsyncClient(
                timeout=settings.resobin_timeout_s,
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                follow_redirects=False,  # a redirect is usually the SSO login page
            ) as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise ResoBinError("ResoBin did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise ResoBinError("ResoBin can't be reached right now.") from exc
        finally:
            _State.last_request = time.monotonic()
        if response.status_code in (401, 403) or response.is_redirect:
            raise ResoBinError("ResoBin asks for a login for this data, so it is not read.")
        if response.status_code == 404:
            payload: Any = []  # course not on ResoBin: an empty answer, cached like any other
        elif response.status_code != 200:
            raise ResoBinError(f"ResoBin answered with HTTP {response.status_code}.")
        else:
            try:
                payload = response.json()
            except ValueError as exc:
                raise ResoBinError("ResoBin sent data in an unexpected format.") from exc
        fetched_at = _now_iso()
        _State.cache[path] = (time.monotonic() + settings.resobin_cache_ttl_s, payload, fetched_at)
        return payload, fetched_at, False
