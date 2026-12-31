"""Deterministic, reviewable plan construction. This module never executes tools."""
from typing import Any


def build_plan(goal: str, steps: list[str]) -> dict[str, Any]:
    normalized_goal = goal.strip()
    normalized_steps = [step.strip() for step in steps if step.strip()]
    if not normalized_goal:
        raise ValueError("Plan goal must not be empty")
    if not normalized_steps:
        raise ValueError("A plan must contain at least one step")
    if len(normalized_steps) > 50:
        raise ValueError("A plan cannot contain more than 50 steps")
    return {
        "goal": normalized_goal,
        "status": "draft",
        "requires_approval": True,
        "execution_enabled": False,
        "steps": [
            {"position": index, "title": title, "status": "pending"}
            for index, title in enumerate(normalized_steps, start=1)
        ],
    }
