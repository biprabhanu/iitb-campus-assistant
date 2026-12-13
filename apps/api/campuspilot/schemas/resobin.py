"""Tool inputs and outputs for ResoBin public data (roadmap C7, docs/CONTRACT.md §13)."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

# "IE 611", "ie611", "IE-611", "CS 101A" -> "IE611", "CS101A".
_CODE = re.compile(r"^([A-Za-z]{2,3})\s*-?\s*(\d{3,4}[A-Za-z]?)$")


def normalize_course_code(value: str) -> str:
    match = _CODE.match(value.strip())
    if not match:
        raise ValueError("give a course code like IE 611 or CS101")
    return f"{match.group(1)}{match.group(2)}".upper()


class _CourseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    course: str = Field(min_length=4, max_length=12, description="Course code, e.g. IE 611")

    @field_validator("course")
    @classmethod
    def _code(cls, value: str) -> str:
        return normalize_course_code(value)


class ResoBinReviewsInput(_CourseInput):
    limit: int = Field(default=5, ge=1, le=8)


class ResoBinResourcesInput(_CourseInput):
    limit: int = Field(default=8, ge=1, le=10)


class ResoBinReview(BaseModel):
    """One student review. The author is never kept (it is a person's name or roll number)."""

    id: str
    text: str
    posted: str | None = None  # YYYY-MM-DD
    votes: int = 0


class ResoBinResource(BaseModel):
    """One shared resource: only its description, never the file or the uploader."""

    id: str
    title: str
    description: str = ""
    modules: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    posted: str | None = None


class ResoBinReviewsOutput(BaseModel):
    course: str
    reviews: list[ResoBinReview] = Field(default_factory=list)
    total: int = 0  # reviews ResoBin returned, before the limit
    note: str = ""
    fetched_at: str = ""
    demo: bool = False


class ResoBinResourcesOutput(BaseModel):
    course: str
    resources: list[ResoBinResource] = Field(default_factory=list)
    total: int = 0
    note: str = ""
    fetched_at: str = ""
    demo: bool = False
