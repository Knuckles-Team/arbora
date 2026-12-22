"""The health check of the stored action rules (ARBORA-OPS-R918.34)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.access.action_rules import stored_rules

__all__ = ["action_rules_probe"]

_NAMED = 20


def action_rules_probe(engine: Any) -> Callable[[Any], dict[str, Any]]:
    """Names each damaged rule by its id; the actions that it may cover wait."""

    def probe(session: Any) -> dict[str, Any]:
        from arbora.security.session import use_session

        with use_session(session):
            stored = stored_rules(engine)
        if not stored.readable:
            reason = "the stored action rules cannot be read; actions wait"
            return {"name": "action_rules", "status": "degraded", "reason": reason}
        if stored.damaged:
            return {
                "name": "action_rules",
                "status": "degraded",
                "reason": f"{len(stored.damaged)} damaged action rule(s); the actions "
                "that they may cover wait",
                "detail": {"damaged": [r.rule_id for r in stored.damaged[:_NAMED]]},
            }
        return {"name": "action_rules", "status": "ok"}

    return probe
