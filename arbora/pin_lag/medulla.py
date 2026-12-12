"""The medulla capability guard (PIN-LAG: remove after the medulla re-pin).

Arbora pins released medulla. Medulla ``main`` serves engine methods and request
shapes the pinned release lacks. Every Arbora use of such a method goes through this
module, so a pinned release without it refuses ``UNAVAILABLE`` naming exactly the
method or shape that is missing, and nothing falls back to a local stand-in.

Guards held here (delete each with the re-pin that carries it):

- ``ApprovalGateResolve``: the approval gate question at plan mint.
- ``DeployRecordPut`` and ``DeployRecordGet``: the promotion deploy record.
- ``DelegationRecord`` agent-run fields (``kind``, ``run_id``, ``operations``) and
  ``DelegationKind``: the A2A run delegation and its reclaim (``ARBORA-A2A-R001.2.2``).
- ``MutationOutbox`` pull and acknowledge: the approval and trust-flag consumers.
- ``FileDefect``, ``TransitionDefect``, ``RecordRelease``, ``RecordDeployment``,
  ``SpecStatus``, ``LifecycleTrace`` (ARBORA-OPS-R853), ``RetrievalFeedbackRecord``
  (R854), ``QualityRulePut`` and ``ColumnLineage`` (R856), ``ApproveEntityLink``
  (R887): methods engine ``main`` serves and the pinned release lacks. They go through
  :func:`send_main`.
- ``AutonomyRequest``, ``IrreversibilityClass`` and ``FamilyAnswerAutonomy`` (R867): the typed
  autonomy question body and answer; the gate composes only once the contract names them.
- ``QuestionKind`` members ``autonomy_verdict`` (R867), ``tool_relevance`` (R866) and
  ``team_coordination`` (R877): the host composes each gate only once the pinned contract
  names the question (:func:`question_kind_served`).
- ``ResourceProtocol`` members ``ssh``, ``database``, ``web`` and ``rdp``
  (ARBORA-IDENTITY-R019.3): the resource gate sends the real protocol on the wire.
- ``FamilyAnswerCredentialReuse`` (ARBORA-IDENTITY-R023.3): the typed ``credential_reuse``
  ``Decide`` answer.
- ``AuditList`` (ARBORA-OPS-R052.5): the operator-only audit chain read
  (:func:`operator_audit_missing`).
- ``MethodSparqlParams.graph_media_type`` (R857.3): the graph body serialized by the engine.
- ``ingestion.send_meeting_transcript_read`` and ``ingestion.send_meeting_summary_get``
  (MEDULLA-MEDIA-VOCAB-R001.101.7) and ``decision_client.scale_intent_request``
  (MEDULLA-DECISION-ENGINE-R833): generated senders and builders, checked by
  :func:`require_symbol`.
- ``IdentityOpWireLoginGrant`` and ``IdentityOpWireLoginRevoke`` (R858),
  ``JobKindProgramOptimize`` and ``LearningWriteMovePointer`` (R860): request shapes the
  pinned release lacks, checked by :func:`require_models`.
- ``MACHINE_FUNCTIONS`` (ARBORA-OPS-R959.2): the machine identity, digest and lifecycle
  functions the inventory build calls, checked by :func:`require_machine_functions`.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterable
from typing import Any

from arbora.pin_lag.unavailable import PinLagUnavailable

__all__ = [
    "ADMISSION_MODELS",
    "AUTONOMY_MODELS",
    "AGENT_RUN_DELEGATION_FIELDS",
    "CLAIM_IDENTITY_FIELDS",
    "MACHINE_FUNCTIONS",
    "agent_run_delegation_served",
    "require_agent_run_delegation",
    "admission_models",
    "require_claim_identity",
    "OUTBOX_MODELS",
    "PinLagUnavailable",
    "accepts_parameter",
    "missing_model",
    "operator_audit_missing",
    "question_kind_served",
    "require_methods",
    "require_enum_member",
    "require_machine_functions",
    "require_model_field",
    "require_models",
    "require_question_kind",
    "guard_skill_upgrade",
    "require_symbol",
]

#: The request shapes of the engine outbox pull and acknowledge.
OUTBOX_MODELS: tuple[str, ...] = ("MutationOutboxOpPull", "MutationOutboxOpAck")

#: The typed ``Decide`` answers the confirm deciders read, and the identity digests a
#: ``ClaimWorkItem`` result carries for the run trace (engine ``main``, unreleased).
ADMISSION_MODELS: tuple[str, ...] = (
    "ToolActionAnswer",
    "HeldItemAnswer",
    "FamilyAnswerToolActionAdmission",
    "FamilyAnswerHeldItemAdmission",
)
CLAIM_IDENTITY_FIELDS: tuple[str, ...] = (
    "capability_digest",
    "catalog_digest",
    "model_digest",
    "policy_digest",
    "delegator_id",
    "selected_agent_id",
    "delegation_id",
)
#: The fields an agent-run ``DelegationRecord`` carries (engine ``main``, unreleased).
AGENT_RUN_DELEGATION_FIELDS: tuple[str, ...] = ("kind", "run_id", "operations")


def require_methods(*names: str) -> None:
    """Return once the pinned engine declares every method, else name the first missing."""
    from medulla.generated import METHOD_IDS

    for name in names:
        if name not in METHOD_IDS:
            raise PinLagUnavailable(name)


def require_symbol(module: str, name: str) -> None:
    """Return once the pinned engine package defines ``module.name``, else name ``tail.name``.

    PIN-LAG: engine ``main`` ships generated senders and request builders the pinned
    release lacks (``ingestion.send_meeting_transcript_read``,
    ``decision_client.scale_intent_request``). The refusal names the module tail and the
    symbol, so a guard names the exact piece the re-pin must carry.
    """
    try:
        loaded = importlib.import_module(module)
    except ImportError:
        loaded = None
    if not callable(getattr(loaded, name, None)):
        raise PinLagUnavailable(f"{module.rsplit('.', 1)[-1]}.{name}")


def question_kind_served(kind: str) -> bool:
    """Whether the pinned engine contract names the ``Decide`` question kind ``kind``.

    The wire kinds are the snake_case members of ``QuestionKind``. A host composes a
    gate over a question only when the pinned contract publishes it, so a release that
    lacks the question never fails every call closed (ARBORA-OPS-R866, R867, R877).
    """
    import typing

    from medulla.generated import models

    members = typing.get_args(models.QuestionKind)
    return any(kind in typing.get_args(member) for member in members)


#: The typed autonomy question body and answer (R867), engine ``main``, unreleased.
AUTONOMY_MODELS: tuple[str, ...] = (
    "AutonomyRequest",
    "IrreversibilityClass",
    "FamilyAnswerAutonomy",
)


def missing_model(names: Iterable[str]) -> str | None:
    """The first request shape the pinned engine lacks, or ``None`` when all are declared."""
    from medulla.generated import models

    return next((name for name in names if not hasattr(models, name)), None)


def require_models(names: Iterable[str]) -> None:
    """Return once the pinned engine declares every request shape, else name the first missing."""
    from medulla.generated import models

    for name in names:
        if not hasattr(models, name):
            raise PinLagUnavailable(name)


def require_model_field(model: str, field: str) -> None:
    """Return once the pinned request shape carries ``field``, else name ``Model.field``."""
    from medulla.generated import models

    declared = getattr(getattr(models, model, None), "model_fields", {})
    if field not in declared:
        raise PinLagUnavailable(f"{model}.{field}")


#: The machine identity, digest and lifecycle functions of engine ``main`` that
#: the inventory build calls (ARBORA-OPS-R959.2); the pinned release lacks them all.
MACHINE_FUNCTIONS: tuple[str, ...] = (
    "canonical_digest",
    "normalize_hosts_file",
    "machine_normalize_key",
    "machine_iri",
    "machine_key_ref",
    "machine_host_entity",
    "machine_component_ids",
    "machine_probe_id",
    "machine_transition_id",
    "machine_hosts_digest",
    "machine_lifecycle_derive",
    "machine_lifecycle_apply",
    "machine_check_shapes",
    "machine_canonical_json",
)


def require_machine_functions() -> None:
    """Return once the pinned engine defines every machine function, else name the first.

    PIN-LAG (ARBORA-OPS-R959.2): the inventory build calls the machine identity,
    digest and lifecycle functions of engine ``main``. A pinned release without
    one refuses ``UNAVAILABLE`` naming it, so no build falls back to a local
    stand-in; delete with the re-pin that carries them.
    """
    for name in MACHINE_FUNCTIONS:
        require_symbol("medulla.engine", name)


def operator_audit_missing() -> str | None:
    """The first capability the operator-only audit chain lacks, or ``None`` when served.

    The chain is written by ``AuditAppend`` of class ``operator`` and read by
    ``AuditList`` under ``audit:operator`` (ARBORA-OPS-R052.5). A pinned release
    without ``AuditList`` leaves the ``operator_audit`` port inactive and
    ``ops.doctor`` says so by name.
    """
    try:
        require_methods("AuditList")
    except PinLagUnavailable as missing:
        return missing.missing
    return None


def require_enum_member(model: str, value: str) -> None:
    """Return once the pinned enum ``model`` declares ``value``, else name ``Model.value``."""
    from medulla.generated import models

    declared = getattr(models, model, None)
    members = {str(getattr(item, "value", item)) for item in declared or ()}
    if value not in members:
        raise PinLagUnavailable(f"{model}.{value}")


def accepts_parameter(method: Any, name: str) -> bool:
    """Whether the installed client method takes ``name`` (a request field the pin may lack).

    ``AuditAppend`` gained ``evidence`` on the engine's main branch; until the
    pin carries it the field is withheld and this answers ``False``.
    """
    import inspect

    return name in inspect.signature(method).parameters


def admission_models() -> Any:
    """The typed admission answer models, or refuse naming the first one missing."""
    from types import SimpleNamespace

    require_models(ADMISSION_MODELS)
    from medulla.generated import models

    return SimpleNamespace(**{name: getattr(models, name) for name in ADMISSION_MODELS})


def require_claim_identity() -> None:
    """Return once the claim answer carries every identity digest, else name the first missing."""
    from medulla.generated import models

    claim = getattr(models, "ClaimWorkItemResult", None)
    if claim is None:
        raise PinLagUnavailable("ClaimWorkItemResult")
    declared = getattr(claim, "model_fields", {})
    for name in CLAIM_IDENTITY_FIELDS:
        if name not in declared:
            raise PinLagUnavailable(f"ClaimWorkItemResult.{name}")


def require_agent_run_delegation() -> None:
    """Return once the engine serves agent-run delegations, else name what is missing.

    The record must declare ``kind``, ``run_id`` and ``operations``, and the kind
    enumeration must exist; the claim answer must carry ``delegation_id``.
    """
    from medulla.generated import models

    require_models(("DelegationKind", "DelegationRecord"))
    declared = getattr(models.DelegationRecord, "model_fields", {})
    for name in AGENT_RUN_DELEGATION_FIELDS:
        if name not in declared:
            raise PinLagUnavailable(f"DelegationRecord.{name}")
    claim = getattr(models, "ClaimWorkItemResult", None)
    if "delegation_id" not in getattr(claim, "model_fields", {}):
        raise PinLagUnavailable("ClaimWorkItemResult.delegation_id")


def require_seed_parts() -> None:
    """Return once the engine imports seed parts and receipts them (ARBORA-FLEET-R054).

    PIN-LAG: the seed travels as ``PackEntryKind.SEED_PART`` entries of the pack
    index (MEDULLA-TYPED-PACKS-R104.3), and the import receipt carries
    ``seed.content_digest``. A release without either refuses ``UNAVAILABLE``
    naming it, so a seeded pack is never imported with its seed dropped.
    """
    require_enum_member("PackEntryKind", "seed_part")
    require_model_field("PackImportReceipt", "seed")


#: The request fields an engine component search needs to page one server's tools
#: by name without reading content (ARBORA-FLEET-R073; engine ``main`` lacks both).
COMPONENT_SEARCH_FILTER_FIELDS: tuple[str, ...] = ("server_name", "upstream_name")


def require_component_search_filters() -> None:
    """Return once the engine component search filters by server and name.

    Refuses ``UNAVAILABLE`` naming ``AgentComponentSearchRequest.<field>`` until
    the pinned engine carries it; nothing pages the catalog from a process copy.
    """
    for field in COMPONENT_SEARCH_FILTER_FIELDS:
        require_model_field("AgentComponentSearchRequest", field)


def world_view_layout_rules() -> Any | None:
    """The engine's world-view layout module, or ``None`` on a release without it.

    PIN-LAG (MEDULLA-WORLD-VIEW-R002): ``medulla.world_view`` is on engine ``main`` and
    absent from the pinned release. Arbora's own copy of the derived-layout rules
    (``arbora/fleet/city_layout.py``) answers only while this returns ``None``; delete
    the copy with the re-pin that carries the module.
    """
    try:
        return importlib.import_module("medulla.world_view")
    except ImportError:
        return None


def component_search_filters_served() -> bool:
    """Whether the installed engine's component search filters by server and name."""
    try:
        require_component_search_filters()
    except PinLagUnavailable:
        return False
    return True


def agent_run_delegation_served() -> bool:
    """Whether the installed engine serves agent-run delegations."""
    try:
        require_agent_run_delegation()
    except PinLagUnavailable:
        return False
    return True


def _literal_members(annotation: Any) -> set[str]:
    """Every string a (possibly nested) ``Literal`` union names."""
    import typing

    found: set[str] = set()
    for member in typing.get_args(annotation):
        if typing.get_origin(member) is typing.Literal:
            found.update(str(value) for value in typing.get_args(member))
        else:
            found |= _literal_members(member)
    return found


def require_question_kind(kind: str) -> None:
    """Return once the pinned engine declares the ``Decide`` question ``kind``, else name it.

    PIN-LAG: engine ``main`` serves question kinds the pinned release does not list
    (the wire type also accepts any string, so only the declared members count).
    """
    from medulla.generated import models

    if kind not in _literal_members(getattr(models, "QuestionKind", None)):
        raise PinLagUnavailable(f"QuestionKind.{kind}")


def guard_skill_upgrade() -> None:
    """Refuse when the pinned release lacks the skill upgrade shapes.

    Delegates to :func:`require_models` which raises :class:`PinLagUnavailable`
    when the pinned engine lacks the model.  Callers in the ``api`` layer wrap
    that into a served refusal (ARBORA-FLEET-R034.13).
    """
    require_models(("SkillUpgradeRequest", "SkillUpgradeReceipt"))
