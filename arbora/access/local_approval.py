"""Who decides an approval in an installation without sign-in (ARBORA-IDENTITY-R004.6).

There is one local person and no directory. The engine does not tell its callers apart in
this mode: whoever may write to it could write a decision record too. So arbora marks each
record with a key that only its process holds, and a record without the mark is no decision.
The mark covers the whole request, so nothing can be changed after the person has decided.

Everything else is the ordinary check: the person decides over one open item, once, and the
engine closes it by compare-and-set.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from collections.abc import Collection, Mapping
from typing import Any

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    DecisionRecords,
    Gate,
    Way,
    _Person,
)
from arbora.core.answer_json import answer_default
from arbora.security.anonymous import PRINCIPAL, another_page

logger = logging.getLogger(__name__)

__all__ = ["LocalApprovalAuthority"]

_MARK = "mark"
_DECIDE_THERE = (
    "decide on the page of the arbora that asked. Send the call there again, and the "
    "answer names the page"
)
_ASK_AGAIN = "send the call again without its plan. The answer names the page that decides about it"
#: A port, as ``asked_at`` holds it.
_PORT = re.compile(r"[1-9][0-9]{0,4}", re.ASCII)
_PERSON = _Person(PRINCIPAL, "the local person", frozenset())


def _text(value: Mapping[str, Any]) -> bytes:
    return json.dumps(dict(value), sort_keys=True, default=answer_default).encode()


class _MarkedRecords:
    """Decision records that count only with the mark of this process."""

    def __init__(self, records: DecisionRecords, key: bytes) -> None:
        self._records = records
        self._key = hmac.digest(key, b"arbora local approval", "sha256")

    def _mark(self, node_id: str, properties: Mapping[str, Any]) -> str:
        said = {**properties, "record": node_id}
        return hmac.new(self._key, _text(said), hashlib.sha256).hexdigest()

    async def guarded(self, _tenant: str) -> bool:
        """The mark stands for the engine's guard, which knows no identities here."""
        return True

    async def create(
        self, tenant: str, node_id: str, properties: Mapping[str, Any]
    ) -> None:
        said = dict(properties)
        marked = {
            **said,
            _MARK: self._mark(node_id, said),
            "marked": sorted(said),
        }
        await self._records.create(tenant, node_id, marked)

    async def read(self, tenant: str, node_id: str) -> Mapping[str, Any] | None:
        found = await self._records.read(tenant, node_id)
        # The engine adds fields of its own; the mark covers the ones that arbora wrote.
        said = {
            name: (found or {}).get(name) for name in (found or {}).get("marked", ())
        }
        mark = str((found or {}).get(_MARK) or "")
        if hmac.compare_digest(mark, self._mark(node_id, said)):
            return said
        if found is not None:
            logger.warning("a decision record without the mark of arbora is ignored")
        return None

    async def newest_auto(
        self, tenant: str, person: str, since_ms: int, limit: int
    ) -> list[dict[str, Any]]:
        return await self._records.newest_auto(tenant, person, since_ms, limit)


def _require_asked_here(expected: Mapping[str, Any]) -> None:
    """Refuse what another running arbora asked: it does not know this process's mark."""
    if another_page(_page_asked_at(str(expected.get("asked_at") or ""))):
        raise ApprovalRefusal(
            "APPROVAL_REQUIRED", "asked_by_another_arbora", _DECIDE_THERE
        )


def _page_asked_at(asked_at: str) -> int:
    """The port of the page that a request names.

    One that names none may come from another arbora too, and its call would go on waiting
    after a decision here.
    """
    if _PORT.fullmatch(asked_at):
        return int(asked_at)
    reason = "asked_at_unreadable" if asked_at else "asked_without_a_page"
    raise ApprovalRefusal("APPROVAL_REQUIRED", reason, _ASK_AGAIN)


class LocalApprovalAuthority(ApprovalAuthority):
    """The one check of approvals, with the local person as the only decider."""

    def __init__(self, identity: Any, records: DecisionRecords, *, key: bytes) -> None:
        super().__init__(identity, _MarkedRecords(records, key), provider="")

    def _request_facts(self, expected: Mapping[str, Any] | None) -> dict[str, Any]:
        """What the record says about the request, because the engine guards none here."""
        return {"request": hashlib.sha256(_text(expected or {})).hexdigest()}

    async def _admit(
        self,
        tenant: str,
        subject: str,
        expected: Mapping[str, Any],
        gate: Gate,
        way: Way,
        at_ms: int,
    ) -> tuple[_Person, bool]:
        if gate.two_person:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "two_people_not_recordable")
        if gate.money:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "money_needs_a_signed_in_person")
        _require_asked_here(expected)
        if not (way.here and subject == PRINCIPAL):
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_a_person")
        # Nobody signs in here, so a request that names a way in came from a run.
        by_a_run = expected.get("asked_over") or expected.get("asked_by_run")
        return _PERSON, not by_a_run

    async def person_of(self, tenant: str, subject: str, *, here: bool) -> str | None:
        """The local person, who has no entry in a directory."""
        return PRINCIPAL if subject == PRINCIPAL else None

    async def require_approver(self, _tenant: str, _roles: Collection[str]) -> None:
        """The local person is always there."""
