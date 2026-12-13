"""docs/PILOT.md (roadmap E3): the sections the pilot needs exist, and the numbers and file links
it states match the code, so the consent text does not drift from what the server does."""

import re

from campuspilot.config import REPO_ROOT, Settings

PILOT = REPO_ROOT / "docs" / "PILOT.md"


def _text() -> str:
    return PILOT.read_text(encoding="utf-8")


def test_pilot_doc_has_required_sections():
    text = _text()
    for heading in (
        "## 2. Before the pilot starts (gates)",
        "## 5. What data goes where (hosted site)",
        "## 7. Consent text",
        "## 8. How to leave",
        "## 10. Stop rules and incidents",
        "## 12. Open decisions and sign-off",
    ):
        assert heading in text, heading
    assert "not an official IIT Bombay service" in text
    assert "**Status: draft for team sign-off.**" in text


def test_pilot_doc_limits_match_settings():
    text = _text()
    fields = Settings.model_fields
    per_min = fields["rate_limit_per_min"].default
    per_day = fields["rate_limit_per_day"].default
    turns = fields["hosted_max_history_turns"].default
    assert f"{per_min} requests per minute and {per_day} per day per IP" in text
    assert f"up to {turns} earlier turns" in text


def test_pilot_doc_access_log_claim_matches_dockerfile():
    # The doc says the server keeps no IP address in its logs because the access log is off.
    assert "the access log is off" in _text()
    dockerfile = (REPO_ROOT / "apps" / "api" / "Dockerfile").read_text(encoding="utf-8")
    assert "--no-access-log" in dockerfile


def test_pilot_doc_file_references_exist():
    refs = set(re.findall(r"`((?:docs|apps|scripts|data)/[^`\s]+)`", _text()))
    assert refs, "expected file references in docs/PILOT.md"
    # docs/ROADMAP.md arrives with pull request #1 (A1); until that merges it may be absent.
    pending = {"docs/ROADMAP.md"}
    missing = sorted(r for r in refs - pending if not (REPO_ROOT / r).exists())
    assert not missing, missing
