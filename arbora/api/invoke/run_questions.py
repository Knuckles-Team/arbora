"""The questions one agent run has put to its person (ARBORA-OPS-R867.14).

A run that asks the same thing again finds its open question instead of filing another one,
and a call that a person refused is not asked again. A changed call is a new question of the
same run, and a run has a bounded number of them, so that a model can not wear its person
down with variants.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any

from arbora.api.invoke.gate_class import NoPlan
from arbora.core.answer_json import answer_default

__all__ = ["MAX_QUESTIONS", "RunMayNotAsk", "RunQuestions"]

#: How many different calls one run may ask its person about.
MAX_QUESTIONS = 20
#: The runs whose number of questions this process remembers.
_MAX_RUNS = 4096

_REFUSED = (
    "A person refused this call. Do not ask for it again; say so and go on without it."
)
_TOO_MANY = (
    f"This run has already asked about {MAX_QUESTIONS} calls. Do not ask for more; "
    "say what waits for the person and end."
)


class RunMayNotAsk(NoPlan):
    """The run gets no further question for this call."""


class RunQuestions:
    """Finds the open question of a run, or the reference of a new one."""

    def __init__(self, leases: Any, key: bytes | None) -> None:
        self._leases = leases
        self._key = key or secrets.token_bytes(32)
        self._asked: OrderedDict[tuple[str, str], set[str]] = OrderedDict()

    def _reference(self, said: Mapping[str, Any], number: int) -> str:
        text = json.dumps([number, dict(said)], sort_keys=True, default=answer_default)
        digest = hmac.new(self._key, text.encode(), hashlib.sha256).hexdigest()
        return f"arbora_plan:{digest[:48]}"

    async def place(
        self,
        tenant: str,
        run: str,
        said: Mapping[str, Any],
        approval_of: Callable[[str], str],
        now_ms: int,
    ) -> tuple[str, bool]:
        """The plan reference for ``said`` and whether its question is open already.

        Raises:
            RunMayNotAsk: a person refused this call, or the run has asked enough.
        """
        for number in range(MAX_QUESTIONS):
            reference = self._reference(said, number)
            plan = await self._leases.get(tenant=tenant, lease_id=reference)
            if not isinstance(plan, Mapping):
                self._count(tenant, run, reference)
                return reference, False
            item = await self._leases.get(
                tenant=tenant, lease_id=approval_of(reference)
            )
            if isinstance(item, Mapping) and item.get("status") == "revoked":
                raise RunMayNotAsk(_REFUSED)
            if _is_live(plan, now_ms) and isinstance(item, Mapping):
                return reference, True
            # It was used, or it ended without a decision: a new one takes its place.
        raise RunMayNotAsk(_TOO_MANY)

    def _count(self, tenant: str, run: str, reference: str) -> None:
        asked = self._asked.setdefault((tenant, run), set())
        self._asked.move_to_end((tenant, run))
        while len(self._asked) > _MAX_RUNS:
            self._asked.popitem(last=False)
        if len(asked | {reference}) > MAX_QUESTIONS:
            raise RunMayNotAsk(_TOO_MANY)
        asked.add(reference)


def _is_live(plan: Mapping[str, Any], now_ms: int) -> bool:
    ends = int(plan.get("hard_expires_at_ms") or 0)
    return plan.get("status") == "active" and now_ms < ends
