"""Elective feasibility checker (ROADMAP D1, slice 1) over synthetic ASC fixtures. No network."""

from __future__ import annotations

import pytest

from campuspilot.asc import parsers
from campuspilot.asc.demo import fixture
from campuspilot.planner import candidate_from_asc, check_feasibility, evaluate_rule
from campuspilot.schemas.connectors import AscCourse, AscCourseDetail
from campuspilot.schemas.planner import CandidateCourse, Meeting


def _timetable():
    return parsers.parse_timetable(fixture("timetable.html"))


def _registered() -> list[AscCourse]:
    record = parsers.parse_academic_record(fixture("academic_record.html"))
    assert record.current is not None
    return list(record.current.courses)  # IE 624 (6), IE 603 (6), HS 101 (3, audit)


def _candidates(credits: dict[str, float] | None = None) -> dict[str, CandidateCourse]:
    credits = credits or {}
    rows = parsers.parse_running_courses(fixture("running_schedule.html"), "Autumn 2026")
    prereq_html = fixture("prereq.html")
    out = {}
    for row in rows:
        code = row.course.code
        detail = AscCourseDetail(code=code, credits=credits.get(code))
        rules = parsers.parse_prerequisites(prereq_html, code)
        out[code] = candidate_from_asc(row.course, row.slot_text, detail, rules)
    return out


def test_slot_cell_meetings_live_format() -> None:
    meetings, untimed = parsers.parse_slot_meetings(
        "4 Mon-4A-11:35:00-12:30:00- Thu-4C-09:30:00-10:25:00-"
    )
    assert [(m.day, m.label, m.start, m.end) for m in meetings] == [
        ("Mon", "4A", "11:35", "12:30"),
        ("Thu", "4C", "09:30", "10:25"),
    ]
    assert untimed == []
    cell = "1 Mon-1A-08:30:00-09:25:00-Class Room : LT 001 Thu-1C-Class Room : LT 001"
    meetings, untimed = parsers.parse_slot_meetings(cell)
    assert [(m.day, m.start) for m in meetings] == [("Mon", "08:30")]
    assert untimed == ["Thu 1C"]  # no times on ASC: kept as unchecked, never guessed
    assert parsers.parse_slot_meetings("FullSemester") == ([], [])
    assert parsers.parse_slot_meetings("") == ([], [])
    assert parsers.parse_slot_meetings("Mon-2A-12:00:00-11:00:00-") == ([], ["Mon 2A"])


def test_running_rows_keep_slot_text() -> None:
    rows = parsers.parse_running_courses(fixture("running_schedule.html"))
    assert [(r.course.code, r.course.slot) for r in rows] == [
        ("IE 611", "4"),
        ("IE 630", "6"),
        ("IE 640", "1"),
    ]
    assert rows[0].slot_text.startswith("4 Mon-4A-11:35:00")
    assert "slot_text" not in repr(rows[0])


@pytest.mark.parametrize(
    ("rule", "taken", "status", "missing"),
    [
        ("MA 105 OR IE 201", ["MA 105"], "met", []),
        ("MA 105 OR IE 201", [], "not_met", ["MA 105", "IE 201"]),
        ("IE 303 AND IE 304", ["ie303"], "not_met", ["IE 304"]),
        ("IE 303 AND IE 304", ["IE 303", "IE 304"], "met", []),
        ("(IE 303 OR IE 304) AND MA 105", ["IE 304", "MA 105"], "met", []),
        ("(IE 303 OR IE 304) AND MA 105", ["IE 304"], "not_met", ["IE 303", "MA 105"]),
        ("ie611 or ee325", ["EE 325"], "met", []),
        ("IE 303", ["IE 303"], "met", []),
        # Not judged: AND and OR mixed without brackets, unknown words, broken brackets.
        ("IE 303 OR IE 304 AND MA 105", ["IE 303"], "unparsed", []),
        ("IE 303 with instructor consent", ["IE 303"], "unparsed", []),
        ("IE 303, IE 304", ["IE 303"], "unparsed", []),
        ("(IE 303 OR IE 304", ["IE 303"], "unparsed", []),
        ("IE 303 IE 304", ["IE 303"], "unparsed", []),
        ("OR IE 303", ["IE 303"], "unparsed", []),
    ],
)
def test_rule_evaluation(rule: str, taken: list[str], status: str, missing: list[str]) -> None:
    result = evaluate_rule(rule, taken)
    assert result.status == status
    assert result.missing == missing


def test_clash_with_timetable_is_not_feasible() -> None:
    c = _candidates({"IE 611": 6})
    result = check_feasibility(
        [c["IE 611"]], timetable=_timetable(), registered=_registered(), taken=[], credit_limit=30
    )
    assert result.verdict == "not_feasible"
    assert [
        (k.other_code, k.other_source, k.day, k.start, k.other_start) for k in result.clashes
    ] == [("IE 603", "timetable", "Mon", "11:35", "11:05")]
    assert "IE 611 (Mon 11:35-12:30) clashes with IE 603 (11:05-12:30)." in result.reasons


def test_clash_between_candidates() -> None:
    a = CandidateCourse(
        code="IE 700", credits=6, meetings=[Meeting(day="Sat", start="10:00", end="11:00")]
    )
    b = CandidateCourse(
        code="IE 701", credits=6, meetings=[Meeting(day="Sat", start="10:55", end="12:00")]
    )
    touching = CandidateCourse(
        code="IE 702", credits=6, meetings=[Meeting(day="Sat", start="12:00", end="13:00")]
    )
    result = check_feasibility(
        [a, b, touching], timetable=[], registered=[], taken=[], credit_limit=30
    )
    assert [(k.course_code, k.other_code, k.other_source) for k in result.clashes] == [
        ("IE 700", "IE 701", "candidate")
    ]  # back-to-back (12:00 end, 12:00 start) is not a clash


def test_missing_prerequisite_is_not_feasible() -> None:
    c = _candidates({"IE 630": 6})
    course = c["IE 630"].model_copy(update={"prerequisite_rules": ["MA 105 OR IE 201"]})
    result = check_feasibility(
        [course],
        timetable=_timetable(),
        registered=_registered(),
        taken=["HS 599"],
        credit_limit=30,
    )
    assert result.clashes == []
    assert result.prerequisites[0].status == "not_met"
    assert result.verdict == "not_feasible"
    assert any("prerequisite not met (MA 105 OR IE 201)" in r for r in result.reasons)

    ok = check_feasibility(
        [course],
        timetable=_timetable(),
        registered=_registered(),
        taken=["IE 201"],
        credit_limit=30,
    )
    assert ok.prerequisites[0].status == "met"
    assert ok.verdict == "feasible"


def test_prerequisite_rules_per_program_from_fixture() -> None:
    rules = parsers.parse_prerequisites(fixture("prereq.html"), "IE 603")  # two program groups
    course = CandidateCourse(code="IE 603", credits=6, prerequisite_rules=rules,
                             meetings=[Meeting(day="Sat", start="09:00", end="10:00")])  # fmt: skip
    res = check_feasibility(
        [course], timetable=[], registered=[], taken=["IE 304"], credit_limit=30
    )
    assert res.prerequisites[0].status == "depends_on_program"
    assert res.verdict == "needs_check"
    res = check_feasibility(
        [course], timetable=[], registered=[], taken=["IE 303"], credit_limit=30
    )
    assert res.prerequisites[0].status == "met"
    no_rule = course.model_copy(update={"code": "IE 624", "prerequisite_rules": []})
    res = check_feasibility([no_rule], timetable=[], registered=[], taken=[], credit_limit=30)
    assert res.prerequisites[0].status == "none" and res.verdict == "feasible"


def test_credit_overflow_is_not_feasible() -> None:
    c = _candidates({"IE 630": 6, "IE 611": 6})
    within = check_feasibility(
        [c["IE 630"]], timetable=_timetable(), registered=_registered(), taken=[], credit_limit=18
    )
    # 12 registered credits (the audit course is not counted) + 6 = 18, exactly the limit
    assert within.credits.status == "within"
    assert (within.credits.registered_credits, within.credits.total) == (12, 18)
    assert within.credits.audit_codes == ["HS 101"]
    assert within.verdict == "feasible"

    over = check_feasibility(
        [c["IE 630"]], timetable=_timetable(), registered=_registered(), taken=[], credit_limit=17.5
    )
    assert over.credits.status == "over"
    assert over.verdict == "not_feasible"
    assert "Credits: 18 would exceed the limit of 17.5." in over.reasons


def test_credit_limit_unknown_or_credits_unknown_needs_check() -> None:
    c = _candidates({"IE 630": 6})
    res = check_feasibility(
        [c["IE 630"]], timetable=_timetable(), registered=_registered(), taken=[]
    )
    assert (
        res.credits.status == "not_checked"
    )  # no built-in limit: the official rule is unconfirmed
    assert res.verdict == "needs_check"
    no_credits = _candidates()["IE 630"]
    res = check_feasibility(
        [no_credits], timetable=_timetable(), registered=_registered(), taken=[], credit_limit=30
    )
    assert res.credits.status == "incomplete"
    assert res.credits.unknown_credit_codes == ["IE 630"]
    assert res.verdict == "needs_check"


def test_untimed_meeting_needs_check() -> None:
    c = _candidates({"IE 640": 6})
    res = check_feasibility(
        [c["IE 640"]], timetable=_timetable(), registered=_registered(), taken=[], credit_limit=30
    )
    assert res.clashes == []  # Mon 08:30-09:25 ends before IE 624 starts at 09:30
    assert res.untimed_codes == ["IE 640"]
    assert res.verdict == "needs_check"


def test_registered_candidate_not_double_counted_or_self_clashing() -> None:
    again = CandidateCourse(
        code="IE 624", credits=6, meetings=[Meeting(day="Mon", start="09:30", end="10:55")]
    )
    res = check_feasibility(
        [again], timetable=_timetable(), registered=_registered(), taken=[], credit_limit=12
    )
    assert res.clashes == []
    assert res.credits.total == 12
    assert res.verdict == "feasible"
