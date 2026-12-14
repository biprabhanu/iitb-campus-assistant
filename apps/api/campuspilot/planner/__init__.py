"""Deterministic study-planning checks (ROADMAP D1). No network, no model."""

from campuspilot.planner.feasibility import (
    candidate_from_asc,
    check_feasibility,
    evaluate_rule,
)

__all__ = ["candidate_from_asc", "check_feasibility", "evaluate_rule"]
