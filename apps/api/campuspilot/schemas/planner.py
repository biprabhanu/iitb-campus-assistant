"""Elective feasibility checker types (ROADMAP D1). Deterministic: the model only explains it.

Nothing here is personal by itself; the inputs (timetable, record) come from the ASC snapshot
and stay local like every other personal ASC result.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from campuspilot.schemas.connectors import Weekday

_HHMM = r"^\d{2}:\d{2}$"


class Meeting(BaseModel):
    """One weekly class meeting, as ASC's Running Courses slot cell lists it."""

    day: Weekday
    start: str = Field(pattern=_HHMM)  # Asia/Kolkata
    end: str = Field(pattern=_HHMM)
    label: str = ""  # ASC's sub-slot, e.g. "4A"


class CandidateCourse(BaseModel):
    """A course the student is thinking of adding."""

    code: str  # normalised "IE 611"
    title: str = ""
    credits: float | None = None  # None = ASC did not say
    slot: str | None = None
    meetings: list[Meeting] = Field(default_factory=list)
    untimed: list[str] = Field(default_factory=list)  # meeting labels ASC lists without times
    prerequisite_rules: list[str] = Field(default_factory=list)  # e.g. ["IE 611 OR EE 325"]


class Clash(BaseModel):
    course_code: str
    other_code: str
    other_source: Literal["timetable", "candidate"]
    day: Weekday
    start: str
    end: str
    other_start: str
    other_end: str


RuleStatus = Literal["met", "not_met", "unparsed"]


class RuleResult(BaseModel):
    rule: str
    status: RuleStatus
    missing: list[str] = Field(default_factory=list)  # codes in the rule not yet taken


class PrerequisiteResult(BaseModel):
    course_code: str
    # none: ASC lists no rule. depends_on_program: ASC lists one rule per program group and
    # some are met, some not, so the answer depends on the student's program.
    status: Literal["met", "not_met", "none", "depends_on_program", "unparsed"]
    rules: list[RuleResult] = Field(default_factory=list)


class CreditCheck(BaseModel):
    # not_checked: no credit limit was given. incomplete: some credits are unknown and the
    # known ones are within the limit.
    status: Literal["within", "over", "not_checked", "incomplete"]
    registered_credits: float = 0.0
    candidate_credits: float = 0.0
    total: float = 0.0
    limit: float | None = None
    unknown_credit_codes: list[str] = Field(default_factory=list)
    audit_codes: list[str] = Field(default_factory=list)  # registered for audit, not counted


class FeasibilityResult(BaseModel):
    verdict: Literal["feasible", "not_feasible", "needs_check"]
    clashes: list[Clash] = Field(default_factory=list)
    prerequisites: list[PrerequisiteResult] = Field(default_factory=list)
    credits: CreditCheck
    untimed_codes: list[str] = Field(default_factory=list)  # clashes not fully checked
    reasons: list[str] = Field(default_factory=list)  # one plain sentence per finding
