"""Elective feasibility checker (ROADMAP D1, slice 1: the deterministic core).

Three checks, all rule-based, so the model only explains the result:

1. Clashes: each candidate's weekly meetings (from ASC's Running Courses slot cell) against the
   student's ASC timetable and against the other candidates. Times are compared as given; a
   meeting ASC lists without times is reported as unchecked, never guessed.
2. Prerequisites: ASC's rule strings ("IE 611 OR EE 325") against the courses the caller says
   are taken. Only plain AND/OR rules with brackets are judged; a rule that mixes AND and OR
   without brackets, or holds anything else, is "unparsed" and left to the student.
3. Credits: registered credit courses plus candidates against a limit that the caller passes.
   There is no built-in limit: the official rule is still to be confirmed by a human.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from campuspilot.asc.parsers import normalise_code, parse_slot_meetings
from campuspilot.schemas.connectors import AscCourse, AscCourseDetail, AscTimetableSlot
from campuspilot.schemas.planner import (
    CandidateCourse,
    Clash,
    CreditCheck,
    FeasibilityResult,
    Meeting,
    PrerequisiteResult,
    RuleResult,
    RuleStatus,
)

_TOKEN_RE = re.compile(
    r"\s*(?:(\()|(\))|\b(AND|OR)\b|([A-Za-z]{2,4}\s?\d{3,4}[A-Za-z]?)\b|(\S))", re.I
)
_NOT_COUNTED = ("audit", "dropped")


class _Unparsed(Exception):
    pass


# ---------------------------------------------------------------- prerequisite rules


def _tokens(rule: str) -> list[str]:
    out: list[str] = []
    pos = 0
    rule = rule.strip()
    while pos < len(rule):
        m = _TOKEN_RE.match(rule, pos)
        if m is None or m[5] is not None:
            raise _Unparsed
        if m[1] or m[2]:
            out.append(m[1] or m[2])
        elif m[3]:
            out.append(m[3].upper())
        else:
            out.append(normalise_code(m[4]))
        pos = m.end()
    return out


def _parse(tokens: list[str], i: int) -> tuple[tuple, int]:
    """expr := term (OP term)*, with one OP per bracket level. Returns (tree, next index)."""
    terms = []
    op: str | None = None
    while True:
        if i >= len(tokens):
            raise _Unparsed
        tok = tokens[i]
        if tok == "(":
            sub, i = _parse(tokens, i + 1)
            if i >= len(tokens) or tokens[i] != ")":
                raise _Unparsed
            terms.append(sub)
            i += 1
        elif tok in ("AND", "OR", ")"):
            raise _Unparsed
        else:
            terms.append(("CODE", tok))
            i += 1
        if i >= len(tokens) or tokens[i] == ")":
            break
        if tokens[i] not in ("AND", "OR") or (op is not None and tokens[i] != op):
            raise _Unparsed  # two codes in a row, or AND and OR mixed without brackets
        op = tokens[i]
        i += 1
    if len(terms) == 1:
        return terms[0], i
    return (op, terms), i


def _holds(tree: tuple, taken: set[str]) -> bool:
    if tree[0] == "CODE":
        return tree[1] in taken
    results = [_holds(t, taken) for t in tree[1]]
    return all(results) if tree[0] == "AND" else any(results)


def evaluate_rule(rule: str, taken: Iterable[str]) -> RuleResult:
    """Judge one ASC prerequisite rule against the courses already taken."""
    done = {normalise_code(c) for c in taken}
    try:
        tokens = _tokens(rule)
        tree, end = _parse(tokens, 0)
        if end != len(tokens):
            raise _Unparsed
    except _Unparsed:
        return RuleResult(rule=rule, status="unparsed")
    codes = list(dict.fromkeys(t for t in tokens if t not in ("(", ")", "AND", "OR")))
    if _holds(tree, done):
        return RuleResult(rule=rule, status="met")
    return RuleResult(rule=rule, status="not_met", missing=[c for c in codes if c not in done])


def check_prerequisites(course: CandidateCourse, taken: Iterable[str]) -> PrerequisiteResult:
    rules = [r for r in course.prerequisite_rules if r.strip()]
    if not rules:
        return PrerequisiteResult(course_code=course.code, status="none")
    taken = list(taken)
    results = [evaluate_rule(r, taken) for r in rules]
    statuses: set[RuleStatus] = {r.status for r in results}
    if "unparsed" in statuses:
        status = "unparsed"
    elif statuses == {"met"}:
        status = "met"
    elif statuses == {"not_met"}:
        status = "not_met"
    else:
        status = "depends_on_program"  # one rule per program group; some met, some not
    return PrerequisiteResult(course_code=course.code, status=status, rules=results)  # type: ignore[arg-type]


# ---------------------------------------------------------------- clashes


def _overlap(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start < b_end and b_start < a_end  # "HH:MM" strings compare in time order


def find_clashes(
    candidates: list[CandidateCourse], timetable: list[AscTimetableSlot]
) -> list[Clash]:
    clashes: list[Clash] = []
    chosen = {c.code for c in candidates}
    for i, course in enumerate(candidates):
        for m in course.meetings:
            for slot in timetable:
                if slot.course_code in chosen or slot.day != m.day:
                    continue  # a candidate already in the timetable is the same course
                if _overlap(m.start, m.end, slot.start, slot.end):
                    clashes.append(
                        Clash(
                            course_code=course.code, other_code=slot.course_code,
                            other_source="timetable", day=m.day, start=m.start, end=m.end,
                            other_start=slot.start, other_end=slot.end,
                        )
                    )  # fmt: skip
            for other in candidates[i + 1 :]:
                for o in other.meetings:
                    if o.day == m.day and _overlap(m.start, m.end, o.start, o.end):
                        clashes.append(
                            Clash(
                                course_code=course.code, other_code=other.code,
                                other_source="candidate", day=m.day, start=m.start, end=m.end,
                                other_start=o.start, other_end=o.end,
                            )
                        )  # fmt: skip
    return clashes


# ---------------------------------------------------------------- credits


def check_credits(
    candidates: list[CandidateCourse], registered: list[AscCourse], limit: float | None
) -> CreditCheck:
    chosen = {c.code for c in candidates}
    reg_total = 0.0
    unknown: list[str] = []
    audit: list[str] = []
    for course in registered:
        if course.code in chosen:
            continue  # counted once, as a candidate
        audit_flag = (course.credit_audit or "").casefold() == "audit"
        if course.status in _NOT_COUNTED or audit_flag:
            if course.status == "audit" or audit_flag:
                audit.append(course.code)
            continue
        if course.credits is None:
            unknown.append(course.code)
        else:
            reg_total += course.credits
    cand_total = 0.0
    for c in candidates:
        if c.credits is None:
            unknown.append(c.code)
        else:
            cand_total += c.credits
    total = reg_total + cand_total
    if limit is None:
        status = "not_checked"
    elif total > limit:
        status = "over"  # already over with the known credits alone
    elif unknown:
        status = "incomplete"
    else:
        status = "within"
    return CreditCheck(
        status=status,  # type: ignore[arg-type]
        registered_credits=reg_total,
        candidate_credits=cand_total,
        total=total,
        limit=limit,
        unknown_credit_codes=unknown,
        audit_codes=audit,
    )


# ---------------------------------------------------------------- the whole check


def candidate_from_asc(
    course: AscCourse,
    slot_text: str = "",
    detail: AscCourseDetail | None = None,
    rules: list[str] | None = None,
) -> CandidateCourse:
    """Build a candidate from a Running Courses row, its raw slot cell and its course details."""
    meetings: list[Meeting]
    meetings, untimed = parse_slot_meetings(slot_text)
    credits = course.credits if course.credits is not None else (detail.credits if detail else None)
    return CandidateCourse(
        code=normalise_code(course.code),
        title=course.title or (detail.title if detail else ""),
        credits=credits,
        slot=course.slot,
        meetings=meetings,
        untimed=untimed,
        prerequisite_rules=list(
            rules if rules is not None else (detail.prerequisites if detail else [])
        ),
    )


def _fmt(x: float) -> str:
    return f"{x:g}"


def check_feasibility(
    candidates: list[CandidateCourse],
    *,
    timetable: list[AscTimetableSlot],
    registered: list[AscCourse],
    taken: Iterable[str],
    credit_limit: float | None = None,
) -> FeasibilityResult:
    """Clash, prerequisite and credit checks for adding `candidates` this semester.

    `taken` is the list of courses the caller counts as done. ASC grades are never read, so a
    course in a past semester of the record is "taken", not "passed": callers must say so.
    """
    taken = list(taken)
    clashes = find_clashes(candidates, timetable)
    prereqs = [check_prerequisites(c, taken) for c in candidates]
    credits = check_credits(candidates, registered, credit_limit)
    untimed = [c.code for c in candidates if c.untimed or not c.meetings]

    reasons: list[str] = []
    for k in clashes:
        reasons.append(
            f"{k.course_code} ({k.day} {k.start}-{k.end}) clashes with {k.other_code} "
            f"({k.other_start}-{k.other_end})."
        )
    for p in prereqs:
        if p.status == "not_met":
            missing = sorted({c for r in p.rules for c in r.missing})
            rules = "; ".join(r.rule for r in p.rules)
            reasons.append(
                f"{p.course_code}: prerequisite not met ({rules}); not taken: {', '.join(missing)}."
            )
        elif p.status == "depends_on_program":
            reasons.append(
                f"{p.course_code}: ASC lists different prerequisites per program; some are met "
                "and some are not, so check the rule for your program."
            )
        elif p.status == "unparsed":
            reasons.append(
                f"{p.course_code}: a prerequisite rule could not be read; check it on ASC."
            )
    if credits.status == "over":
        reasons.append(
            f"Credits: {_fmt(credits.total)} would exceed the limit of {_fmt(credits.limit or 0)}."
        )
    elif credits.status == "incomplete":
        reasons.append(f"Credits unknown for {', '.join(credits.unknown_credit_codes)}.")
    elif credits.status == "not_checked":
        reasons.append(
            f"Credits total {_fmt(credits.total)}; no credit limit was given, so not checked."
        )
    for code in untimed:
        reasons.append(
            f"{code}: ASC does not list times for every meeting, so clashes are not fully checked."
        )

    if clashes or credits.status == "over" or any(p.status == "not_met" for p in prereqs):
        verdict = "not_feasible"
    elif (
        untimed
        or credits.status != "within"
        or any(p.status in ("depends_on_program", "unparsed") for p in prereqs)
    ):
        verdict = "needs_check"
    else:
        verdict = "feasible"
    return FeasibilityResult(
        verdict=verdict,  # type: ignore[arg-type]
        clashes=clashes,
        prerequisites=prereqs,
        credits=credits,
        untimed_codes=untimed,
        reasons=reasons,
    )
