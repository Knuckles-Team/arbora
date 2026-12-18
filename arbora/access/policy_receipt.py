"""The policy receipt: durable, request-bound evidence for one policy disposition.

The closed disposition used at every effect boundary, the deterministic
canonical form a request is digested in, and the receipt that binds one
disposition to one request digest. The action policy decides; this module only
states and validates what it decided.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar

__all__ = [
    "POLICY_RECEIPT_SCHEMA",
    "PolicyDisposition",
    "PolicyReceipt",
    "canonical_policy_value",
]

POLICY_RECEIPT_SCHEMA = "policy-receipt.v1"


class PolicyDisposition(StrEnum):
    """Closed policy outcome used at every effect boundary.

    ``deny`` is an explicit policy refusal, ``unavailable`` means the policy or
    its receipt authority could not answer, ``hold`` names a durable approval
    wait, and ``approve`` is the only outcome that can authorize an effect.
    """

    DENY = "deny"
    UNAVAILABLE = "unavailable"
    HOLD = "hold"
    APPROVE = "approve"


def canonical_policy_value(value: Any) -> Any:
    """Return a deterministic JSON value or reject an unbound identity."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return _canonical_policy_number(value)
    if isinstance(value, dict):
        return _canonical_policy_mapping(value)
    if isinstance(value, (list, tuple)):
        return [canonical_policy_value(item) for item in value]
    raise TypeError(f"unsupported policy request value: {type(value).__name__}")


def _canonical_policy_number(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("policy request numbers must be finite")
    return value


def _canonical_policy_mapping(value: dict[Any, Any]) -> dict[str, Any]:
    if not all(isinstance(key, str) for key in value):
        raise TypeError("policy request parameter keys must be strings")
    return {key: canonical_policy_value(item) for key, item in sorted(value.items())}


def _bounded_identity(value: str | None, *, label: str) -> str:
    if not value or len(value) > 256:
        raise ValueError(f"{label} must be present and bounded")
    return value


def _sha256_identity(value: str) -> str:
    if len(value) != 64 or set(value) - set("0123456789abcdef"):
        raise ValueError("policy receipt request digest must be lowercase sha256")
    return value


@dataclass(frozen=True)
class PolicyReceipt:
    """Durable, request-bound evidence for one policy disposition."""

    receipt_id: str
    request_digest: str
    disposition: PolicyDisposition
    policy_origin: str
    approval_id: str | None = None
    schema: ClassVar[str] = POLICY_RECEIPT_SCHEMA

    def __post_init__(self) -> None:
        _bounded_identity(self.receipt_id, label="policy receipt id")
        _sha256_identity(self.request_digest)
        if not self.policy_origin or len(self.policy_origin) > 128:
            raise ValueError("policy receipt origin must be present and bounded")
        if self.approval_id is not None:
            _bounded_identity(self.approval_id, label="policy approval id")

    @property
    def authorizes_effect(self) -> bool:
        return self.disposition is PolicyDisposition.APPROVE
