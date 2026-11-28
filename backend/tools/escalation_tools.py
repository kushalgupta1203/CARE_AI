"""Escalation recommendation tool. It records a recommendation; it changes nothing."""

from __future__ import annotations

from typing import Any


def recommend_escalation(reasons: list[str]) -> dict[str, Any]:
    return {"escalate": bool(reasons), "reasons": reasons}
