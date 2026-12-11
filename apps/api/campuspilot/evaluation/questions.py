"""The v2 question file: one JSON object per line, validated before any run.

Each question says what the assistant should do (`expect`), which registry sources a good
answer cites (`expected_source_ids`), a short note of the fact a good answer states
(`expected_fact`) and which split it belongs to. Prompts may be tuned on `dev`; `test` is
frozen and only run to report results (docs/ROADMAP.md, "Rules for the evaluation").
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Expect = Literal["answer", "clarify", "abstain", "moodle"]
Split = Literal["dev", "test"]


class QuestionV2(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=40)
    question: str = Field(min_length=3, max_length=600)
    expect: Expect
    expected_source_ids: list[str] = Field(default_factory=list)
    expected_fact: str = ""  # what a correct answer says; required for `answer`
    split: Split
    author: str | None = None  # who wrote it (A2: some must come from a non-tuner)
    review_status: Literal["draft", "reviewed"] = "draft"

    @model_validator(mode="after")
    def _answer_needs_a_source_and_a_fact(self) -> QuestionV2:
        if self.expect == "answer":
            if not self.expected_source_ids:
                raise ValueError("an `answer` question needs at least one expected_source_id")
            if not self.expected_fact.strip():
                raise ValueError("an `answer` question needs an expected_fact note")
        if len(set(self.expected_source_ids)) != len(self.expected_source_ids):
            raise ValueError("expected_source_ids has duplicates")
        return self


class QuestionFileError(ValueError):
    """The question file is not valid. The message names every bad line."""


def parse_questions(lines: Iterable[str], known_source_ids: set[str]) -> list[QuestionV2]:
    """Parse and check every line; raise one QuestionFileError listing all problems."""
    questions: list[QuestionV2] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            item = QuestionV2.model_validate(json.loads(line))
        except json.JSONDecodeError as exc:
            problems.append(f"line {number}: not JSON ({exc.msg})")
            continue
        except ValidationError as exc:
            fields = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'question'}: {e['msg']}"
                for e in exc.errors()
            )
            problems.append(f"line {number}: {fields}")
            continue
        if item.id in seen:
            problems.append(f"line {number}: duplicate id {item.id}")
        seen.add(item.id)
        unknown = sorted(set(item.expected_source_ids) - known_source_ids)
        if unknown:
            problems.append(f"line {number}: unknown source id(s) {', '.join(unknown)}")
        questions.append(item)
    if problems:
        raise QuestionFileError("\n".join(problems))
    return questions


def load_questions(path: Path, known_source_ids: set[str]) -> list[QuestionV2]:
    return parse_questions(path.read_text(encoding="utf-8").splitlines(), known_source_ids)


def select_split(questions: list[QuestionV2], split: str) -> list[QuestionV2]:
    """`dev`, `test` or `all`."""
    if split == "all":
        return list(questions)
    return [q for q in questions if q.split == split]
