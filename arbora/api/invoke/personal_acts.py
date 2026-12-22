"""Which acts a person carries out on their own page (ARBORA-OPS-R918.27).

An act is personal when somebody approves something with it, or changes which servers, tools,
rights and policies arbora trusts. The engine methods are served as operations too, and some
of them carry the real action inside. This module judges both, and it is the only place that
does. An inner action that is not named as free counts as personal.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

__all__ = ["FREE_INNER_ACTIONS", "PERSONAL_OPERATIONS", "inner_action", "is_personal"]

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
        "fleet.server.update",
        "fleet.servers.register",
        "fleet.servers.remove",
        "fleet.servers.update",
        "fleet.skills.toggle",
        "fleet.tools.toggle",
        "ingest.drift.repair_approve",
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
        "eg.ingestion.SourceConnectionControl": _free("put"),
        "eg.ingestion.SourceMappingControl": _free("propose"),
        "eg.ingestion.Stewardship": _free(
            "open_change_request mark_critical set_trust_flag"
        ),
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


def is_personal(op_id: str, params: Any) -> bool:
    """Whether only a person on their own page may carry out ``op_id`` with ``params``."""
    free = FREE_INNER_ACTIONS.get(op_id)
    if free is None:
        return op_id in PERSONAL_OPERATIONS
    return inner_action(params) not in free
