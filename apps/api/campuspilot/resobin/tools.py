"""ResoBin tools (roadmap C7): course reviews and shared resources, public data only.

ResoBin is the student-run course site of the IIT Bombay Gymkhana (DevCom). Its reviews are
students' opinions, so evidence is tier 2 and says so in its text. Authors are never kept: a
review's author is a person's name or roll number, and the answer does not need it.
"""

from __future__ import annotations

import re
from html import unescape
from typing import Any

from campuspilot.config import get_settings
from campuspilot.resobin import client
from campuspilot.schemas.resobin import (
    ResoBinResource,
    ResoBinResourcesInput,
    ResoBinResourcesOutput,
    ResoBinReview,
    ResoBinReviewsInput,
    ResoBinReviewsOutput,
)
from campuspilot.tools.evidence import Evidence, ToolEvidence

ISSUER = "ResoBin (IIT Bombay Gymkhana DevCom, student-run)"
MAX_REVIEW_CHARS = 600
MAX_DESCRIPTION_CHARS = 300
_TAG = re.compile(r"<[^>]+>")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([.,;:!?])")


# ---------- parsers: skip malformed rows rather than guess ----------


def _rows(payload: Any, kind: str) -> list[dict[str, Any]]:
    """Accept a bare list or a paginated object ({"results": [...]}, {"data": [...]})."""
    if isinstance(payload, dict):
        for key in ("results", "data", kind):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
    if not isinstance(payload, list):
        return []
    return [row for row in payload if isinstance(row, dict)]


def _plain(value: Any) -> str:
    """Rich-text HTML -> one line of plain text."""
    if not isinstance(value, str):
        return ""
    text = " ".join(unescape(_TAG.sub(" ", value)).split())
    return _SPACE_BEFORE_PUNCT.sub(r"\1", text)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _date(row: dict[str, Any]) -> str | None:
    for key in ("timestamp", "created_at", "created"):
        value = row.get(key)
        if isinstance(value, str) and _DATE.match(value):
            return value[:10]
    return None


def _votes(row: dict[str, Any]) -> int:
    for key in ("votes", "votes_count", "upvotes"):
        value = row.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return max(value, 0)
        if isinstance(value, list):
            return len(value)
    return 0


def _names(value: Any) -> list[str]:
    """["a", "b"] or [{"name": "a"}] or "a" -> ["a", "b"]."""
    items = value if isinstance(value, list) else [value]
    names = []
    for item in items:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names


def parse_reviews(payload: Any) -> list[ResoBinReview]:
    reviews = []
    for row in _rows(payload, "reviews"):
        text = _plain(row.get("body") or row.get("content") or row.get("text"))
        if row.get("id") is None or not text:
            continue
        reviews.append(
            ResoBinReview(
                id=str(row["id"]),
                text=_clip(text, MAX_REVIEW_CHARS),
                posted=_date(row),
                votes=_votes(row),
            )
        )
    return reviews


def parse_resources(payload: Any) -> list[ResoBinResource]:
    resources = []
    for row in _rows(payload, "resources"):
        title = _plain(row.get("title"))
        if row.get("id") is None or not title:
            continue
        resources.append(
            ResoBinResource(
                id=str(row["id"]),
                title=title,
                description=_clip(_plain(row.get("description")), MAX_DESCRIPTION_CHARS),
                modules=_names(row.get("modules") or row.get("module")),
                tags=_names(row.get("tags")),
                posted=_date(row),
            )
        )
    return resources


# ---------- tools ----------


async def resobin_course_reviews(args: ResoBinReviewsInput) -> ResoBinReviewsOutput:
    payload, fetched_at, demo = await client.fetch(args.course, "reviews")
    reviews = parse_reviews(payload)
    # Most upvoted first, then newest; ISO dates sort as text.
    reviews.sort(key=lambda r: (r.votes, r.posted or ""), reverse=True)
    note = "" if reviews else f"ResoBin has no public reviews for {args.course}."
    return ResoBinReviewsOutput(
        course=args.course,
        reviews=reviews[: args.limit],
        total=len(reviews),
        note=note,
        fetched_at=fetched_at,
        demo=demo,
    )


async def resobin_course_resources(args: ResoBinResourcesInput) -> ResoBinResourcesOutput:
    payload, fetched_at, demo = await client.fetch(args.course, "resources")
    resources = parse_resources(payload)
    resources.sort(key=lambda r: r.posted or "", reverse=True)
    note = "" if resources else f"ResoBin lists no public resources for {args.course}."
    return ResoBinResourcesOutput(
        course=args.course,
        resources=resources[: args.limit],
        total=len(resources),
        note=note,
        fetched_at=fetched_at,
        demo=demo,
    )


# ---------- evidence: one citable item per course page ----------


def course_url(code: str) -> str:
    return f"{get_settings().resobin_web_base.rstrip('/')}/courses/{code}"


def from_reviews(output: ResoBinReviewsOutput) -> ToolEvidence:
    if not output.reviews:
        return [], output.note
    lines = [
        f"Student reviews of {output.course} on ResoBin (students' opinions, not official "
        f"rules). {len(output.reviews)} of {output.total} shown, most upvoted first."
    ]
    for review in output.reviews:
        meta = ", ".join(
            x for x in (review.posted, f"{review.votes} upvotes" if review.votes else "") if x
        )
        lines.append(f"- ({meta}) {review.text}" if meta else f"- {review.text}")
    item = Evidence(
        key=("resobin", output.course, "reviews"),
        kind="doc",
        title=f"{output.course} on ResoBin: student reviews",
        issuer=ISSUER,
        url=course_url(output.course),
        text="\n".join(lines),
        checked_at=output.fetched_at[:10] or None,
        tier=2,
        demo=output.demo,
    )
    return [item], output.note


def from_resources(output: ResoBinResourcesOutput) -> ToolEvidence:
    if not output.resources:
        return [], output.note
    lines = [
        f"Resources shared by students for {output.course} on ResoBin (not checked by the "
        f"course staff). {len(output.resources)} of {output.total} shown, newest first."
    ]
    for res in output.resources:
        extra = "; ".join(
            x
            for x in (
                ", ".join(res.modules),
                ("tags: " + ", ".join(res.tags)) if res.tags else "",
                res.posted or "",
            )
            if x
        )
        line = f"- {res.title}" + (f" ({extra})" if extra else "")
        lines.append(line + (f": {res.description}" if res.description else ""))
    item = Evidence(
        key=("resobin", output.course, "resources"),
        kind="doc",
        title=f"{output.course} on ResoBin: shared resources",
        issuer=ISSUER,
        url=course_url(output.course),
        text="\n".join(lines),
        checked_at=output.fetched_at[:10] or None,
        tier=2,
        demo=output.demo,
    )
    return [item], output.note
