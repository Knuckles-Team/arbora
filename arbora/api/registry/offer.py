"""Which operations this release offers (ARBORA-OPS-R931).

An operation that would refuse every call is not offered: no transport lists it
and none can call it. Four facts decide it, and all come from the program:

* its handler carries the :func:`not_offered` mark, or
* it needs an engine permission that the pinned engine catalog does not have yet
  (:mod:`arbora.api.registry.pending_scopes`), or
* it is an engine method that no person can use yet
  (:data:`NOT_SERVED_METHODS`), or
* its admission check lets no caller through (:func:`refuses_everybody`).

An operation that only signed-in people cannot use is offered to the callers who can
(:data:`HOST_ONLY`, ARBORA-OPS-R931.3).

The registry factory applies the rules once. Removing the mark, or a pinned
engine that has the permission, offers the operation again.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import TypeVar

from arbora.api.registry.spec import Executor, OpSpec

Handler = TypeVar("Handler", bound=Callable[..., object])

_MARK = "__arbora_not_offered__"

#: Methods of the engine catalog that a person can not use, each with its row: no engine
#: serves it, nobody but arbora itself can read what it writes, or it takes no person where
#: the thing belongs to one.
NOT_SERVED_METHODS: Mapping[str, str] = MappingProxyType(
    {
        "EnrichDocument": "ARBORA-OPS-R908.1",
        # It takes no person. ``finance.receipts.list`` does, and shows a person their own.
        "FinanceReceiptList": "ARBORA-DATA-MARKET-R009.4",
        "MeasureIngestThroughput": "MEDULLA-REPO-INGEST-R006.1",
        # It puts one image in the place of a whole graph; nothing brings the graph back.
        "Reconcile": "ARBORA-OPS-R867.13",
        # A removal waits for its approver, and an open transaction does not wait so long.
        # ``TxnAddNode`` replaces a node that is there; ``eg.coordination.Batch`` creates.
        "TxnAddNode": "ARBORA-OPS-R867.13",
        "TxnRemoveEdge": "ARBORA-OPS-R867.13",
        "TxnRemoveNode": "ARBORA-OPS-R867.13",
    }
)

#: The engine refuses these to every signed-in person, also to an administrator, because
#: they need an ``Admin`` grant in the engine. That grant opens all of its administration,
#: where the fresh sign-in of arbora does not stand in front, so arbora does not give it.
HOST_ONLY: frozenset[str] = frozenset(
    {
        "agents.certify",
        "decisions.evaluations.read",
        "deploy.ontology.import",
        "eg.cluster.ListRegisteredServers",
        "eg.cluster.PlanMatViewGet",
        "eg.messaging.AwaitWatermark",
        "eg.messaging.CdcRead",
        "eg.messaging.CepPoll",
        "eg.messaging.FiredTriggers",
        "eg.messaging.ListTriggers",
        "eg.messaging.ReadContinuousQuery",
        "eg.messaging.Watch",
        "finance.delegation.grant",
        "finance.delegation.revoke",
        "fleet.servers.config.get",
        "fleet.skills.toggle",
        "fleet.tools.toggle",
        "ontology.portable.import",
        "policy.create",
        "policy.retire",
        "policy.review.approve",
        "policy.source.bind",
        "policy.update",
        "retrieval.evaluation.compare",
        "skills.eval.calibrate",
        "skills.eval.case.add",
        "skills.eval.report",
    }
)


def refuses_everybody(op: OpSpec) -> bool:
    """Whether the admission check refuses ``op`` to people and services alike.

    The service identity would carry it out for the caller. A served arbora has no
    authority yet that says for whom it may, so its check answers no to each caller
    (ARBORA-OPS-R918.16). Arbora itself still uses the handler.
    """
    return op.executor is Executor.SERVICE


def not_offered(row: str) -> Callable[[Handler], Handler]:
    """Mark a handler that cannot succeed yet with the row that will change that."""

    def mark(handler: Handler) -> Handler:
        setattr(handler, _MARK, row)
        return handler

    return mark


def not_offered_row(handler: object) -> str | None:
    """The row a marked handler waits on, or ``None`` when its operation is offered."""
    row = getattr(handler, _MARK, None)
    return row if isinstance(row, str) else None


__all__ = [
    "HOST_ONLY",
    "NOT_SERVED_METHODS",
    "not_offered",
    "not_offered_row",
    "refuses_everybody",
]
