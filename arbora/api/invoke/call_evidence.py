"""What the audit entry of one call names: counts and identifiers, never content."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.audit_evidence import (
    client_evidence,
    confirmation_evidence,
    release_evidence,
)

__all__ = ["call_evidence"]


def _class_evidence(call: Any) -> dict[str, str]:
    """The called tool of a connector call, for the audit entry (ARBORA-OPS-R867.4)."""
    judged = call.action_class
    return {} if judged == call.op.id else {"action_class": judged}


def call_evidence(call: Any, extra: Mapping[str, str] | None) -> dict[str, str]:
    """Counts and identifiers only: screening fields and the hook decisions."""
    named = {
        **_class_evidence(call),
        **client_evidence(call.caller.client),
        **release_evidence(call.decision),
        **confirmation_evidence(call.caller),
    }
    merged = {**named, **call.admission_evidence, **(extra or {})}
    if call.hook_records and "hooks" not in merged:
        merged["hooks"] = json.dumps(
            [record.as_json() for record in call.hook_records], separators=(",", ":")
        )
    return merged
