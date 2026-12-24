"""Which acts a person carries out on their own page (ARBORA-OPS-R918.27).

An act is personal when somebody approves something with it, or changes which servers, tools,
rights and policies arbora trusts. The engine methods are served as operations too, and some
of them carry the real action inside. This module judges both, and it is the only place that
does. An inner action that is not named as free counts as personal. Three things are refused
for everybody by :func:`content_refusal`: a commit that states who approved it, because the
approver is always the verified caller of the operation that approves; and an engine method
that carries another one which is no ordinary call, or that removes data without its name
saying so.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any

import msgpack

from arbora.api.registry import Confirm, OpSpec, PrincipalRule
from arbora.api.registry.removals import removes_data
from arbora.security.operation_result import OpError

__all__ = [
    "CARRIERS",
    "FREE_INNER_ACTIONS",
    "FREE_VALUES",
    "PERSONAL_OPERATIONS",
    "STATES_AN_APPROVAL",
    "content_refusal",
    "inner_action",
    "is_personal",
]

#: A test goes through every served operation: one that changes trust, rights, admission or
#: an approval is here or in the table below, or it is named there with the reason why not.
PERSONAL_OPERATIONS = frozenset(
    {
        "a2a.peer.register",
        "access.elevation.approve",
        "access_request.decide",
        "apps.admit",
        "approvals.receipt.issue",
        "approvals.rules.remove",
        "approvals.rules.set",
        "curation.proposals.review",
        "decide.recommendation.approve",
        # The caller brings the text and its digest, so neither shows that a person chose it.
        "deploy.ontology.import",
        "development.proposal.review",
        "eg.cluster.RegisterServer",
        "eg.coordination.ApproveSourceQuery",
        "eg.graph.FinanceOrderPromote",
        "eg.ingestion.LandingPolicyPut",
        "eg.ingestion.ProjectModeSet",
        "eg.ingestion.ProposalDecide",
        "eg.query.ApproveEntityLink",
        "eg.storage.AccessRequestDecide",
        "evolution.proposals.decide",
        "federation.sources.share",
        "finance.delegation.grant",
        "fleet.server.admit",
        "fleet.server.disable",
        "fleet.server.enable",
        "fleet.server.register",
        "fleet.server.remove",
        "fleet.server.set_readers",
        "fleet.server.update",
        "fleet.servers.register",
        "fleet.servers.remove",
        "fleet.servers.update",
        "fleet.skills.toggle",
        "fleet.tools.toggle",
        "identity.mode_transition",
        "ingest.sources.connections.create",
        "ontology.portable.import",
        "policy.action_rules.remove",
        "policy.bundle.bind",
        "policy.create",
        "policy.review.approve",
        "policy.source.bind",
        "policy.update",
        "project.mode.set",
        "secrets.sync",
        "write_back.proposal.approve",
    }
)


def _free(names: str) -> frozenset[str]:
    return frozenset(names.split())


#: The engine methods with a personal inner action, and the inner actions that are free.
FREE_INNER_ACTIONS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "eg.cluster.FleetCatalog": _free("record_discovery list lookup"),
        "eg.coordination.DecisionLog": _free(
            "commit evaluate get aggregate compact verify resolve harness_lessons pointer"
            " lifecycle_record lifecycle_records list provenance why_not propose_rule"
            " capability_outcome generation_space run_record writeback_audit"
            " feedback_continuation"
            " writeback.preflight writeback.propose writeback.queue writeback.release"
            " writeback.list"
            " learn.record_outcome learn.fit_adapter learn.monitor_adapter"
            " learn.evaluate_generation learn.run_generation_cycle learn.refresh_freshness"
            " learn.run_outcome learn.upload_distilled_scores learn.evaluate_drift"
            " learn.register_drift_policy learn.refresh_drift learn.fit_calibration"
            " learn.record_feedback learn.package_run learn.record_rollouts"
            " learn.record_ablation learn.record_canary learn.record_model_compile"
            " learn.fit_catalog_encoder learn.record_session_note"
        ),
        "eg.ingestion.ClassificationClaim": _free("propose"),
        "eg.ingestion.Glossary": _free("put_scheme put_term bind propose_description"),
        "eg.ingestion.SourceConnectionControl": _free(""),
        "eg.ingestion.SourceMappingControl": _free("propose"),
        "eg.ingestion.Stewardship": _free("open_change_request mark_critical"),
        "eg.security.GovernedChange": _free("propose revoke get list"),
        "eg.security.RbacElevation": _free("request revoke list"),
        "eg.storage.ConnectorPack": _free(
            "status import unbind retire reproject reconcile_bodies reconcile_catalog"
            " catalog_authority_status catalog_owner_principal catalog_binding_status"
            " catalog_request_owner_principal catalog_reconciliation_receipt"
            " conformance_evidence revoke_conformance_evidence"
        ),
    }
)
#: The operations that are personal except for the named values of one parameter.
FREE_VALUES: Mapping[str, tuple[str, frozenset[str]]] = MappingProxyType(
    {"catalog.trust_flag.set": ("flag", _free("warning deprecation"))}
)
#: The operations whose body can state the approval of a person, and the field of that body.
#: ``decide.recommendation.approve`` fills it from the verified caller; nobody else states it.
STATES_AN_APPROVAL: Mapping[str, str] = MappingProxyType(
    {
        "eg.coordination.DecisionLog": "op",
        "eg.storage.DecisionCommit": "request",
        "decide.commit": "request",
    }
)
#: The methods whose parameters hold other engine methods, and the field that leads to them.
CARRIERS: Mapping[str, str] = MappingProxyType(
    {
        "eg.cluster.BranchWrite": "mutation",
        "eg.transactions.ApplyChangeEnvelope": "envelope",
        "eg.transactions.ApplyChangeEnvelopeDraft": "draft",
        "eg.transactions.ApplyChangeEnvelopeDrafts": "drafts",
        "eg.transactions.ApplyChangeEnvelopes": "envelopes",
    }
)
#: The fields that name an inner action, and where two of them hold one more action.
_TAGS = ("op", "operation")
_DEEPER: Mapping[str, tuple[str, str]] = MappingProxyType(
    {"learn": ("write", "write"), "writeback": ("computation", "kind")}
)


def _tag(body: Any, names: tuple[str, ...]) -> str:
    """The one action that ``body`` names, empty when it names none or several."""
    if not isinstance(body, Mapping):
        return ""
    named = [body[name] for name in names if name in body]
    return named[0] if len(named) == 1 and isinstance(named[0], str) else ""


def inner_action(params: Any) -> str:
    """The action inside the parameters of an engine method, such as ``learn.run_outcome``."""
    body = params.get("op") if isinstance(params, Mapping) else None
    action = _tag(body, _TAGS)
    if not isinstance(body, Mapping) or action not in _DEEPER:
        return action
    field, name = _DEEPER[action]
    return f"{action}.{_tag(body.get(field), (name,))}"


def _is_personal_operation(op_id: str, params: Any) -> bool:
    if op_id not in FREE_VALUES:
        return op_id in PERSONAL_OPERATIONS
    name, values = FREE_VALUES[op_id]
    return _part(params, name) not in tuple(values)


def is_personal(op_id: str, params: Any) -> bool:
    """Whether only a person on their own page may carry out ``op_id`` with ``params``."""
    free = FREE_INNER_ACTIONS.get(op_id)
    if free is None:
        return _is_personal_operation(op_id, params)
    return inner_action(params) not in free


def _states_an_approval(op_id: str, params: Any) -> bool:
    """Whether a commit states who approved it, or can not be read."""
    field = STATES_AN_APPROVAL.get(op_id)
    if field is None:
        return False
    body = params.get(field) if isinstance(params, Mapping) else None
    return not isinstance(body, Mapping) or body.get("approval") is not None


def _part(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, Mapping) else None


def _carried(op_id: str, params: Any) -> list[Any]:
    """Each engine method that ``op_id`` would carry out; ``None`` for an unreadable place."""
    held = _part(params, CARRIERS[op_id])
    if op_id == "eg.cluster.BranchWrite":
        return [held]
    found: list[Any] = []
    for envelope in held if isinstance(held, list | tuple) else [held]:
        operations = _part(_part(envelope, "mutation"), "operations")
        if not isinstance(operations, list | tuple):
            return [None]
        found += [_part(operation, "method") for operation in operations]
    return found


def _is_ordinary(op: OpSpec | None, params: Any) -> bool:
    return (
        op is not None
        and op.confirm is Confirm.NONE
        and op.principals is PrincipalRule.ANY
        and op.id not in CARRIERS
        and not is_personal(op.id, params)
        and not _states_an_approval(op.id, params)
    )


def _call_it_directly(method: str) -> OpError:
    details = {"reason": "direct_call_required", "method": method[:128]}
    return OpError("POLICY_DENIED", details)


#: The methods whose operations travel packed, and the field that holds them.
_PACKED: Mapping[str, str] = MappingProxyType(
    {
        "eg.transactions.BatchUpdate": "operations_msgpack",
        "eg.transactions.MultiGraphBatchUpdate": "batches_msgpack",
    }
)


def _packed_actions(body: Any) -> list[str]:
    """Every ``op`` named in a packed batch; an unreadable batch names a removal."""
    try:
        opened = [msgpack.unpackb(bytes(body), raw=False)]
    except (ValueError, TypeError, msgpack.exceptions.UnpackException):
        return ["remove"]
    found: list[str] = []
    while opened:
        held = opened.pop()
        if isinstance(held, Mapping):
            found.append(str(held.get("op", "")))
            # An operation's own data is no further operation.
            held = [] if "op" in held else list(held.values())
        if isinstance(held, list | tuple):
            opened += held
    return found


def _hidden_removal(op_id: str, params: Any) -> str:
    """The removal inside a method that does not say so by its name, or empty.

    The inner actions of :data:`FREE_INNER_ACTIONS` have their own rule.
    """
    if not op_id.startswith("eg.") or op_id in FREE_INNER_ACTIONS:
        return ""
    if removes_data(op_id.rpartition(".")[2]):
        return ""
    if op_id in _PACKED:
        actions = _packed_actions(_part(params, _PACKED[op_id]))
    else:
        actions = [inner_action(params)]
    return next((action for action in actions if removes_data(action)), "")


def _said_openly(op_id: str, params: Any) -> OpError | None:
    """Refuse a stated approval, and a removal that the name of the method hides."""
    if _states_an_approval(op_id, params):
        details = {
            "reason": "stated_approval",
            "next_step": "approve with decide.recommendation.approve",
        }
        return OpError("POLICY_DENIED", details)
    removal = _hidden_removal(op_id, params)
    return _call_it_directly(removal) if removal else None


def content_refusal(
    op_id: str, params: Any, registry: Iterable[OpSpec]
) -> OpError | None:
    """Why nobody may send ``params`` to ``op_id``, or ``None``.

    A method that needs a confirmation, a service or a person runs only when it is called
    itself, never inside another one. One that no operation serves is not carried either.
    The same holds for an action that removes data inside a method that is no removal.
    """
    if op_id not in CARRIERS:
        return _said_openly(op_id, params)
    served = {
        op.id.rpartition(".")[2]: op for op in registry if op.id.startswith("eg.")
    }
    for inside in _carried(op_id, params):
        method = str(_part(inside, "method") or "")
        if not _is_ordinary(served.get(method), _part(inside, "params")):
            return _call_it_directly(method)
    return None
