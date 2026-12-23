"""Privacy-safe errors; engine codes map through arbora.api.engine_errors."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from arbora.api.sandbox_details import sandbox_details
from arbora.security.people import SENTENCES

_logger = logging.getLogger(__name__)


class ArboraErrorCode(StrEnum):
    UNAUTHENTICATED = "UNAUTHENTICATED"
    UNKNOWN_OP = "UNKNOWN_OP"
    SURFACE_NOT_ALLOWED = "SURFACE_NOT_ALLOWED"
    PRINCIPAL_NOT_ALLOWED = "PRINCIPAL_NOT_ALLOWED"
    SCOPE_REQUIRED = "SCOPE_REQUIRED"
    SUBJECT_ACCESS_DENIED = "SUBJECT_ACCESS_DENIED"
    VERB_MISMATCH = "VERB_MISMATCH"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    STEP_UP_REQUIRED = "STEP_UP_REQUIRED"
    PLAN_EXPIRED = "PLAN_EXPIRED"
    PLAN_CONSUMED = "PLAN_CONSUMED"
    PLAN_MISMATCH = "PLAN_MISMATCH"
    PLAN_STALE = "PLAN_STALE"
    POLICY_DENIED = "POLICY_DENIED"
    POLICY_UNAVAILABLE = "POLICY_UNAVAILABLE"
    LOAD_CAP_EXCEEDED = "LOAD_CAP_EXCEEDED"
    FLEET_GROUP_INVALID = "FLEET_GROUP_INVALID"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    NOT_FOUND = "NOT_FOUND"
    UNAVAILABLE = "UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    INDETERMINATE = "INDETERMINATE"
    RATE_LIMITED = "RATE_LIMITED"
    CAPACITY_THROTTLED = "CAPACITY_THROTTLED"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    INTERNAL = "INTERNAL"
    # A composed run crossed a budget the host pinned (ARBORA-PTE-R004).
    RESOURCE_LIMIT = "RESOURCE_LIMIT"
    # Surface-side elevation refusals raised before anything reaches the engine
    # (ARBORA-IDENTITY-R001.1).
    ELEVATION_STALE_VIEW = "ELEVATION_STALE_VIEW"
    ELEVATION_APPROVAL_SURFACE = "ELEVATION_APPROVAL_SURFACE"
    ELEVATION_APPROVER_DELEGATED = "ELEVATION_APPROVER_DELEGATED"
    ELEVATION_APPROVER_SCOPE = "ELEVATION_APPROVER_SCOPE"
    UNKNOWN_KIND = "UNKNOWN_KIND"
    USER_NOT_FOUND = "USER_NOT_FOUND"
    WORKSTREAM_NOT_FOUND = "WORKSTREAM_NOT_FOUND"
    USER_EXISTS = "USER_EXISTS"
    LAST_ADMIN_PROTECTED = "LAST_ADMIN_PROTECTED"
    ROLE_UNKNOWN = "ROLE_UNKNOWN"
    PROVIDER_INVALID = "PROVIDER_INVALID"
    GROUP_INVALID = "GROUP_INVALID"
    SCOPE_UNKNOWN = "SCOPE_UNKNOWN"
    STEP_OUT_OF_ORDER = "STEP_OUT_OF_ORDER"
    AUDIT_CHAIN_BROKEN = "AUDIT_CHAIN_BROKEN"
    CONSOLE_ORIGIN_REQUIRED = "CONSOLE_ORIGIN_REQUIRED"
    MFA_STALE = "MFA_STALE"
    # Second-factor enrollment (ARBORA-IDENTITY-R006.3).
    MFA_CODE_INVALID = "MFA_CODE_INVALID"
    ENROLLMENT_EXPIRED = "ENROLLMENT_EXPIRED"
    WEBAUTHN_ORIGIN_MISMATCH = "WEBAUTHN_ORIGIN_MISMATCH"
    WEBAUTHN_CHALLENGE_USED = "WEBAUTHN_CHALLENGE_USED"
    WEBAUTHN_ATTESTATION_INVALID = "WEBAUTHN_ATTESTATION_INVALID"
    MFA_ENROLLMENT_REQUIRED = "MFA_ENROLLMENT_REQUIRED"
    # A run needs the session that opened it (ARBORA-IDENTITY-R026.3).
    CLIENT_SESSION_MISSING = "CLIENT_SESSION_MISSING"
    # A shipped deployment artifact changed after the plan was shown (ARBORA-DEPLOY-R013.5).
    ARTIFACT_STALE = "ARTIFACT_STALE"
    # Child admission refusals the engine decides (ARBORA-RELEASE-R003.4.12/.13).
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    CHILD_TARGET_TERMINAL = "CHILD_TARGET_TERMINAL"
    CHILD_REVISION_STALE = "CHILD_REVISION_STALE"
    CHILD_OWNER_MISMATCH = "CHILD_OWNER_MISMATCH"
    CHILD_INPUT_TOO_LARGE = "CHILD_INPUT_TOO_LARGE"
    BUNDLE_TOO_LARGE = "BUNDLE_TOO_LARGE"
    CHILD_LIMIT_EXHAUSTED = "CHILD_LIMIT_EXHAUSTED"
    CONTINUATION_HISTORY_UNSUPPORTED = "CONTINUATION_HISTORY_UNSUPPORTED"
    CONTINUATION_LIFECYCLE_INVALID = "CONTINUATION_LIFECYCLE_INVALID"
    HISTORY_REVISION_CONFLICT = "HISTORY_REVISION_CONFLICT"
    # A paging cursor the source moved past; the caller restarts the listing.
    STALE_CURSOR = "STALE_CURSOR"
    # A summary named a transcript revision that is no longer the current one.
    STALE_REVISION = "STALE_REVISION"
    # Approval refusals (ARBORA-OPS-R918.3).
    SELF_APPROVAL = "SELF_APPROVAL"
    ALREADY_DECIDED = "ALREADY_DECIDED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVAL_DENIED = "APPROVAL_DENIED"
    # Content screening (ARBORA-OPS-R042.4).
    CONTENT_QUARANTINED = "CONTENT_QUARANTINED"
    UNSCREENED_MEMORY_WRITE = "UNSCREENED_MEMORY_WRITE"
    # Source authority (ARBORA-FLEET-R052.3): the engine omitted its sources block.
    SOURCES_BLOCK_MISSING = "SOURCES_BLOCK_MISSING"
    # Operator hooks (ARBORA-OPS-R009.9).
    HOOK_FAILED = "HOOK_FAILED"
    HOOK_REJECTED = "HOOK_REJECTED"
    # Repository write-back refusals (ARBORA-FLEET-R003.5 to R003.10).
    WRITE_BACK_UNKNOWN_FIELD = "WRITE_BACK_UNKNOWN_FIELD"
    WRITE_BACK_BINDING_CHANGED = "WRITE_BACK_BINDING_CHANGED"
    WRITE_BACK_INTENT_MISMATCH = "WRITE_BACK_INTENT_MISMATCH"
    WRITE_BACK_PRODUCER_MISSING = "WRITE_BACK_PRODUCER_MISSING"
    WRITE_BACK_CONFIG_CHANGED = "WRITE_BACK_CONFIG_CHANGED"
    WRITE_BACK_REPLAY_UNAVAILABLE = "WRITE_BACK_REPLAY_UNAVAILABLE"
    WRITE_BACK_PLAN_UNBOUND = "WRITE_BACK_PLAN_UNBOUND"
    WRITE_BACK_RECEIPT_UNBOUND = "WRITE_BACK_RECEIPT_UNBOUND"
    WRITE_BACK_EFFECT_UNCERTAIN = "WRITE_BACK_EFFECT_UNCERTAIN"
    WRITE_BACK_REPLAY_UNRESOLVED = "WRITE_BACK_REPLAY_UNRESOLVED"
    # The engine's decision record does not answer this request, caller or
    # tenant (ARBORA-RELEASE-R003.4.1, ARBORA-DEPLOY-R017.1, R017.17).
    RECEIPT_MISMATCH = "RECEIPT_MISMATCH"
    # Delivery, meeting, process and bundle refusals (ARBORA-OPS-R884, R896, R898.6).
    AGENT_REF_FORGED = "AGENT_REF_FORGED"
    PRINCIPAL_NOT_HUMAN = "PRINCIPAL_NOT_HUMAN"
    CAPTURE_DENIED = "CAPTURE_DENIED"
    EGRESS_DENIED = "EGRESS_DENIED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROJECT_MODE_REFERENCE = "PROJECT_MODE_REFERENCE"
    RUN_NOT_FOUND = "RUN_NOT_FOUND"
    DELIVERY_NOT_FOUND = "DELIVERY_NOT_FOUND"
    MACHINE_NOT_FOUND = "MACHINE_NOT_FOUND"
    # A machine refused a state and event pair (ARBORA-OPS-R960.4, R962).
    TRANSITION_REFUSED = "TRANSITION_REFUSED"
    # Inventory build refusals (ARBORA-OPS-R959.10).
    HOSTS_FILE_INVALID = "HOSTS_FILE_INVALID"
    CONNECTOR_MISSING = "CONNECTOR_MISSING"
    HOST_UNREACHABLE = "HOST_UNREACHABLE"
    PROBE_SHAPE_INVALID = "PROBE_SHAPE_INVALID"
    SNAPSHOT_INVALID = "SNAPSHOT_INVALID"
    IDENTITY_CONFLICT = "IDENTITY_CONFLICT"
    IDENTITY_DUPLICATE = "IDENTITY_DUPLICATE"
    INGEST_REFUSED = "INGEST_REFUSED"
    MERGE_APPROVAL_REQUIRED = "MERGE_APPROVAL_REQUIRED"
    MERGE_HEAD_MISMATCH = "MERGE_HEAD_MISMATCH"
    MERGE_BY_PLATFORM_REFUSED = "MERGE_BY_PLATFORM_REFUSED"
    SCM_SIGNATURE_INVALID = "SCM_SIGNATURE_INVALID"
    SCM_EVENT_UNSUPPORTED = "SCM_EVENT_UNSUPPORTED"
    # Host inventory service endpoints (ARBORA-DEPLOY-R604).
    ENDPOINT_TRANSITION_ILLEGAL = "ENDPOINT_TRANSITION_ILLEGAL"
    ROUTING_RULE_BROKEN = "ROUTING_RULE_BROKEN"
    INVENTORY_STALE = "INVENTORY_STALE"
    INVENTORY_UNCONFIGURED = "INVENTORY_UNCONFIGURED"
    ENDPOINT_NOT_FOUND = "ENDPOINT_NOT_FOUND"
    INVENTORY_ROLE_UNRESOLVED = "INVENTORY_ROLE_UNRESOLVED"
    INVENTORY_UNWRITABLE = "INVENTORY_UNWRITABLE"
    STATE_UNKNOWN = "STATE_UNKNOWN"
    FEEDBACK_EVENT_INVALID = "FEEDBACK_EVENT_INVALID"
    EFFECT_UNCERTAIN = "EFFECT_UNCERTAIN"
    PROCESS_PROMPT_UNRESOLVED = "PROCESS_PROMPT_UNRESOLVED"
    # Refusals the served operations raise through ``OperationRefused``; each has a
    # closed wire status so none reaches a caller as an untyped 500.
    AUTHORITY_UNAVAILABLE = "AUTHORITY_UNAVAILABLE"
    UNSUPPORTED_ENFORCEMENT = "UNSUPPORTED_ENFORCEMENT"
    RESOURCE_ACCESS_DENIED = "RESOURCE_ACCESS_DENIED"
    WORKBENCH_WORKSPACE_FORBIDDEN = "WORKBENCH_WORKSPACE_FORBIDDEN"
    WORKBENCH_PROTOCOL_INCOMPATIBLE = "WORKBENCH_PROTOCOL_INCOMPATIBLE"
    WORKBENCH_EXTENSION_INCOMPATIBLE = "WORKBENCH_EXTENSION_INCOMPATIBLE"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    BUS_RECIPIENT_UNKNOWN = "BUS_RECIPIENT_UNKNOWN"
    CAPACITY_ACTUATION_FAILED = "CAPACITY_ACTUATION_FAILED"
    CI_NOT_GREEN = "CI_NOT_GREEN"
    CLIENT_NOT_FOUND = "CLIENT_NOT_FOUND"
    CONNECTION_NOT_FOUND = "CONNECTION_NOT_FOUND"
    CONNECTOR_RUN_NOT_FOUND = "CONNECTOR_RUN_NOT_FOUND"
    ESCALATION_NOT_ALLOWED = "ESCALATION_NOT_ALLOWED"
    FLEET_LEASE_FENCED = "FLEET_LEASE_FENCED"
    FLEET_SCOPE_REQUIRED = "FLEET_SCOPE_REQUIRED"
    IMAGE_NOT_DIGEST_PINNED = "IMAGE_NOT_DIGEST_PINNED"
    INBOX_RECIPIENT_UNKNOWN = "INBOX_RECIPIENT_UNKNOWN"
    INBOX_SEND_DENIED = "INBOX_SEND_DENIED"
    INTERFACE_NOT_FOUND = "INTERFACE_NOT_FOUND"
    INVALID_TASK_PLAN_RECEIPT = "INVALID_TASK_PLAN_RECEIPT"
    LOCAL_MODEL_UNAVAILABLE = "LOCAL_MODEL_UNAVAILABLE"
    # No connector declares the capability a core operation asked for
    # (ARBORA-FLEET-R121); the answer names the capability and the fix.
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    # Several admitted connectors provide a sensitive capability and the operator
    # has not chosen one (ARBORA-FLEET-R126).
    AMBIGUOUS_PROVIDER = "AMBIGUOUS_PROVIDER"
    MAPPING_NOT_FOUND = "MAPPING_NOT_FOUND"
    MAPPING_UNDECLARED = "MAPPING_UNDECLARED"
    # The SDK portable-ontology interchange codec's own verdicts (ARBORA-OPS-R988.1);
    # the codec is the only converter, so each verdict is a closed wire refusal.
    ONTOLOGY_CODEC_INVALID = "ONTOLOGY_CODEC_INVALID"
    ONTOLOGY_CODEC_LOSSY = "ONTOLOGY_CODEC_LOSSY"
    ONTOLOGY_CODEC_UNSUPPORTED = "ONTOLOGY_CODEC_UNSUPPORTED"
    ONTOLOGY_DRIFT = "ONTOLOGY_DRIFT"
    ONTOLOGY_DUPLICATE = "ONTOLOGY_DUPLICATE"
    PATH_ESCAPE = "PATH_ESCAPE"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    PLAN_REQUIRED = "PLAN_REQUIRED"
    PRECONDITION_FAILED = "PRECONDITION_FAILED"
    PROFILE_UNSET = "PROFILE_UNSET"
    PROVISION_GRANT_DENIED = "PROVISION_GRANT_DENIED"
    REUSE_COMPONENT_MUTATION = "REUSE_COMPONENT_MUTATION"
    REUSE_UNREACHABLE = "REUSE_UNREACHABLE"
    RUN_LIMIT_NOT_ENFORCED = "RUN_LIMIT_NOT_ENFORCED"
    SCOPE_DENIED = "SCOPE_DENIED"
    SCOPE_MISSING = "SCOPE_MISSING"
    SECRET_INLINE_REFUSED = (
        "SECRET_INLINE_REFUSED"  # sanitizer:ignore - refusal code name  # nosec B105
    )
    STEWARD_ROLE_MISSING = "STEWARD_ROLE_MISSING"
    TASK_PLAN_CONFLICT = "TASK_PLAN_CONFLICT"
    TASK_PLAN_INVALID = "TASK_PLAN_INVALID"
    TASK_PLAN_RETRY_REQUIRES_ORIGINAL_PUBLICATION = (
        "TASK_PLAN_RETRY_REQUIRES_ORIGINAL_PUBLICATION"
    )
    #: Why a verified person may not come in (ARBORA-IDENTITY-R009.3).
    SIGN_IN_NOT_SET_UP = "SIGN_IN_NOT_SET_UP"
    PERSON_NOT_ADMITTED = "PERSON_NOT_ADMITTED"
    PERSON_REFUSED = "PERSON_REFUSED"
    CALLER_UNCLEAR = "CALLER_UNCLEAR"
    TOKEN_SUPERSEDED = "TOKEN_SUPERSEDED"
    TOKEN_TOO_LONG_LIVED = "TOKEN_TOO_LONG_LIVED"
    SECOND_FACTOR_REQUIRED = "SECOND_FACTOR_REQUIRED"
    NAME_RESERVED = "NAME_RESERVED"
    IDENTITY_UNAVAILABLE = "IDENTITY_UNAVAILABLE"
    TENANT_DENIED = "TENANT_DENIED"
    TENANT_UNRESOLVED = "TENANT_UNRESOLVED"
    TENANT_AMBIGUOUS = "TENANT_AMBIGUOUS"
    TENANT_INVALID = "TENANT_INVALID"
    TENANT_RULE_INVALID = "TENANT_RULE_INVALID"
    FORWARD_ACTOR_MISSING = "FORWARD_ACTOR_MISSING"
    FORWARD_AUDIENCE_MISSING = "FORWARD_AUDIENCE_MISSING"
    FORWARD_EXCHANGE_REFUSED = "FORWARD_EXCHANGE_REFUSED"
    FORWARD_MODE_UNKNOWN = "FORWARD_MODE_UNKNOWN"
    TRUST_BUNDLE_MISSING = "TRUST_BUNDLE_MISSING"
    TRUST_VERIFY_FAILED = "TRUST_VERIFY_FAILED"
    UPGRADE_REQUIRED = "UPGRADE_REQUIRED"
    WRITE_CONFLICT = "WRITE_CONFLICT"
    AGENT_NOT_FOUND = "AGENT_NOT_FOUND"
    PEER_CREDENTIAL_VALUE = "PEER_CREDENTIAL_VALUE"
    PEER_UNREACHABLE = "PEER_UNREACHABLE"
    PEER_ENDPOINT_INSECURE = "PEER_ENDPOINT_INSECURE"
    UPSTREAM_FAILED = "UPSTREAM_FAILED"
    SESSION_NOT_OWNED = "SESSION_NOT_OWNED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    APPROVAL_MISMATCH = "APPROVAL_MISMATCH"
    LIVE_STATE_TOOL_NOT_READ = "LIVE_STATE_TOOL_NOT_READ"
    LIVE_STATE_UNAVAILABLE = "LIVE_STATE_UNAVAILABLE"
    MANIFEST_INPUT_MISSING = "MANIFEST_INPUT_MISSING"
    MANIFEST_INVALID = "MANIFEST_INVALID"
    ROLLOUT_FAILED = "ROLLOUT_FAILED"
    # A graph store target that is not an absolute IRI (ARBORA-OPS-R978.1).
    GRAPH_IRI_INVALID = "GRAPH_IRI_INVALID"
    DESKTOP_GRANT_MISSING = "DESKTOP_GRANT_MISSING"
    DESKTOP_GRANT_CROSS_TENANT = "DESKTOP_GRANT_CROSS_TENANT"
    DESKTOP_GRANT_REVOKED = "DESKTOP_GRANT_REVOKED"
    FORK_PREFIX_UNSUPPORTED = "FORK_PREFIX_UNSUPPORTED"
    FORK_SOURCE_NOT_OWN_USER_TURN = "FORK_SOURCE_NOT_OWN_USER_TURN"
    CONFLICT = "CONFLICT"
    LISTING_NOT_FOUND = "LISTING_NOT_FOUND"
    CAPACITY_UNAVAILABLE = "CAPACITY_UNAVAILABLE"
    # A use case the bundle does not hold, and a step graph refused before any
    # step runs (ARBORA-FLEET-R099.1, R100).
    USECASE_UNKNOWN = "USECASE_UNKNOWN"
    # A use-case run is one machine; its refusals are typed (ARBORA-FLEET-R100.1).
    USECASE_PHASE_OUT_OF_ORDER = "USECASE_PHASE_OUT_OF_ORDER"
    USECASE_APPROVAL_OPEN = "USECASE_APPROVAL_OPEN"
    USECASE_APPROVAL_DENIED = "USECASE_APPROVAL_DENIED"
    USECASE_APPROVAL_UNBOUND = "USECASE_APPROVAL_UNBOUND"
    USECASE_RUN_TRANSITION_ILLEGAL = "USECASE_RUN_TRANSITION_ILLEGAL"
    USECASE_RUN_UNAVAILABLE = "USECASE_RUN_UNAVAILABLE"
    # A capacity admission is one machine (ARBORA-CAPACITY-R750.757).
    CAPACITY_TRANSITION_ILLEGAL = "CAPACITY_TRANSITION_ILLEGAL"
    CAPACITY_LIMIT_REACHED = "CAPACITY_LIMIT_REACHED"
    # A span read cites a table of contents the document no longer has (ARBORA-OPS-R868.1).
    TOC_DIGEST_STALE = "TOC_DIGEST_STALE"
    TASK_GRAPH_CYCLE = "TASK_GRAPH_CYCLE"
    TASK_GRAPH_DEPENDENCY_UNKNOWN = "TASK_GRAPH_DEPENDENCY_UNKNOWN"


# Wire status and retry posture are part of the closed Arbora vocabulary.
_ARBORA_STATUS: Mapping[ArboraErrorCode, int] = MappingProxyType(
    {
        ArboraErrorCode.UNAUTHENTICATED: 401,
        ArboraErrorCode.UNKNOWN_OP: 404,
        ArboraErrorCode.SURFACE_NOT_ALLOWED: 403,
        ArboraErrorCode.PRINCIPAL_NOT_ALLOWED: 403,
        ArboraErrorCode.SCOPE_REQUIRED: 403,
        ArboraErrorCode.SUBJECT_ACCESS_DENIED: 403,
        ArboraErrorCode.VERB_MISMATCH: 400,
        ArboraErrorCode.INVALID_ARGUMENT: 400,
        ArboraErrorCode.CONFIRMATION_REQUIRED: 428,
        ArboraErrorCode.STEP_UP_REQUIRED: 428,
        ArboraErrorCode.PLAN_EXPIRED: 409,
        ArboraErrorCode.PLAN_CONSUMED: 409,
        ArboraErrorCode.PLAN_MISMATCH: 409,
        ArboraErrorCode.PLAN_STALE: 409,
        ArboraErrorCode.POLICY_DENIED: 403,
        ArboraErrorCode.POLICY_UNAVAILABLE: 503,
        ArboraErrorCode.LOAD_CAP_EXCEEDED: 409,
        ArboraErrorCode.FLEET_GROUP_INVALID: 400,
        ArboraErrorCode.UNKNOWN_TOOL: 404,
        ArboraErrorCode.NOT_FOUND: 404,
        ArboraErrorCode.UNAVAILABLE: 503,
        ArboraErrorCode.TIMEOUT: 504,
        ArboraErrorCode.INDETERMINATE: 500,
        ArboraErrorCode.RATE_LIMITED: 429,
        ArboraErrorCode.CAPACITY_THROTTLED: 429,
        ArboraErrorCode.REVISION_CONFLICT: 409,
        ArboraErrorCode.INTERNAL: 500,
        ArboraErrorCode.RESOURCE_LIMIT: 429,
        ArboraErrorCode.ELEVATION_STALE_VIEW: 409,
        ArboraErrorCode.ELEVATION_APPROVAL_SURFACE: 403,
        ArboraErrorCode.ELEVATION_APPROVER_DELEGATED: 403,
        ArboraErrorCode.ELEVATION_APPROVER_SCOPE: 403,
        ArboraErrorCode.UNKNOWN_KIND: 400,
        ArboraErrorCode.USER_NOT_FOUND: 404,
        ArboraErrorCode.WORKSTREAM_NOT_FOUND: 404,
        ArboraErrorCode.USER_EXISTS: 409,
        ArboraErrorCode.LAST_ADMIN_PROTECTED: 409,
        ArboraErrorCode.ROLE_UNKNOWN: 400,
        ArboraErrorCode.PROVIDER_INVALID: 400,
        ArboraErrorCode.GROUP_INVALID: 400,
        ArboraErrorCode.SCOPE_UNKNOWN: 400,
        ArboraErrorCode.STEP_OUT_OF_ORDER: 409,
        ArboraErrorCode.AUDIT_CHAIN_BROKEN: 409,
        ArboraErrorCode.CONSOLE_ORIGIN_REQUIRED: 403,
        ArboraErrorCode.MFA_STALE: 403,
        ArboraErrorCode.MFA_CODE_INVALID: 400,
        ArboraErrorCode.ENROLLMENT_EXPIRED: 409,
        ArboraErrorCode.WEBAUTHN_ORIGIN_MISMATCH: 403,
        ArboraErrorCode.WEBAUTHN_CHALLENGE_USED: 409,
        ArboraErrorCode.WEBAUTHN_ATTESTATION_INVALID: 400,
        ArboraErrorCode.MFA_ENROLLMENT_REQUIRED: 403,
        ArboraErrorCode.CLIENT_SESSION_MISSING: 403,
        ArboraErrorCode.ARTIFACT_STALE: 409,
        ArboraErrorCode.STALE_CURSOR: 409,
        ArboraErrorCode.STALE_REVISION: 409,
        ArboraErrorCode.IDEMPOTENCY_CONFLICT: 409,
        ArboraErrorCode.CHILD_TARGET_TERMINAL: 409,
        ArboraErrorCode.CHILD_REVISION_STALE: 409,
        ArboraErrorCode.CHILD_OWNER_MISMATCH: 403,
        ArboraErrorCode.CHILD_INPUT_TOO_LARGE: 413,
        ArboraErrorCode.BUNDLE_TOO_LARGE: 413,
        ArboraErrorCode.CHILD_LIMIT_EXHAUSTED: 429,
        ArboraErrorCode.CONTINUATION_HISTORY_UNSUPPORTED: 409,
        ArboraErrorCode.CONTINUATION_LIFECYCLE_INVALID: 409,
        ArboraErrorCode.HISTORY_REVISION_CONFLICT: 409,
        ArboraErrorCode.SELF_APPROVAL: 403,
        ArboraErrorCode.ALREADY_DECIDED: 409,
        ArboraErrorCode.APPROVAL_REQUIRED: 403,
        ArboraErrorCode.APPROVAL_DENIED: 403,
        ArboraErrorCode.CONTENT_QUARANTINED: 422,
        ArboraErrorCode.UNSCREENED_MEMORY_WRITE: 422,
        ArboraErrorCode.SOURCES_BLOCK_MISSING: 502,
        ArboraErrorCode.HOOK_FAILED: 502,
        ArboraErrorCode.HOOK_REJECTED: 422,
        ArboraErrorCode.WRITE_BACK_UNKNOWN_FIELD: 400,
        ArboraErrorCode.WRITE_BACK_BINDING_CHANGED: 409,
        ArboraErrorCode.WRITE_BACK_INTENT_MISMATCH: 422,
        ArboraErrorCode.WRITE_BACK_PRODUCER_MISSING: 503,
        ArboraErrorCode.WRITE_BACK_CONFIG_CHANGED: 409,
        ArboraErrorCode.WRITE_BACK_REPLAY_UNAVAILABLE: 503,
        ArboraErrorCode.WRITE_BACK_PLAN_UNBOUND: 409,
        ArboraErrorCode.WRITE_BACK_RECEIPT_UNBOUND: 502,
        ArboraErrorCode.WRITE_BACK_EFFECT_UNCERTAIN: 502,
        ArboraErrorCode.WRITE_BACK_REPLAY_UNRESOLVED: 409,
        ArboraErrorCode.RECEIPT_MISMATCH: 502,
        ArboraErrorCode.AGENT_REF_FORGED: 403,
        ArboraErrorCode.PRINCIPAL_NOT_HUMAN: 403,
        ArboraErrorCode.CAPTURE_DENIED: 403,
        ArboraErrorCode.EGRESS_DENIED: 403,
        ArboraErrorCode.PROVIDER_UNAVAILABLE: 503,
        ArboraErrorCode.PROJECT_MODE_REFERENCE: 409,
        ArboraErrorCode.RUN_NOT_FOUND: 404,
        ArboraErrorCode.DELIVERY_NOT_FOUND: 404,
        ArboraErrorCode.MACHINE_NOT_FOUND: 404,
        ArboraErrorCode.TRANSITION_REFUSED: 409,
        ArboraErrorCode.HOSTS_FILE_INVALID: 422,
        ArboraErrorCode.CONNECTOR_MISSING: 503,
        ArboraErrorCode.HOST_UNREACHABLE: 502,
        ArboraErrorCode.PROBE_SHAPE_INVALID: 502,
        ArboraErrorCode.SNAPSHOT_INVALID: 422,
        ArboraErrorCode.IDENTITY_CONFLICT: 409,
        ArboraErrorCode.IDENTITY_DUPLICATE: 409,
        ArboraErrorCode.INGEST_REFUSED: 422,
        ArboraErrorCode.MERGE_APPROVAL_REQUIRED: 403,
        ArboraErrorCode.MERGE_HEAD_MISMATCH: 409,
        ArboraErrorCode.MERGE_BY_PLATFORM_REFUSED: 403,
        ArboraErrorCode.SCM_SIGNATURE_INVALID: 401,
        ArboraErrorCode.SCM_EVENT_UNSUPPORTED: 422,
        ArboraErrorCode.ENDPOINT_TRANSITION_ILLEGAL: 409,
        ArboraErrorCode.ROUTING_RULE_BROKEN: 409,
        ArboraErrorCode.INVENTORY_STALE: 409,
        ArboraErrorCode.INVENTORY_UNCONFIGURED: 503,
        ArboraErrorCode.ENDPOINT_NOT_FOUND: 404,
        ArboraErrorCode.INVENTORY_ROLE_UNRESOLVED: 409,
        ArboraErrorCode.INVENTORY_UNWRITABLE: 409,
        ArboraErrorCode.STATE_UNKNOWN: 409,
        ArboraErrorCode.FEEDBACK_EVENT_INVALID: 400,
        ArboraErrorCode.EFFECT_UNCERTAIN: 409,
        ArboraErrorCode.PROCESS_PROMPT_UNRESOLVED: 422,
        ArboraErrorCode.GRAPH_IRI_INVALID: 400,
        ArboraErrorCode.DESKTOP_GRANT_MISSING: 404,
        ArboraErrorCode.DESKTOP_GRANT_CROSS_TENANT: 404,
        ArboraErrorCode.DESKTOP_GRANT_REVOKED: 409,
        ArboraErrorCode.FORK_PREFIX_UNSUPPORTED: 422,
        ArboraErrorCode.FORK_SOURCE_NOT_OWN_USER_TURN: 422,
        ArboraErrorCode.CONFLICT: 409,
        ArboraErrorCode.LISTING_NOT_FOUND: 404,
        ArboraErrorCode.CAPACITY_UNAVAILABLE: 503,
        ArboraErrorCode.AUTHORITY_UNAVAILABLE: 503,
        ArboraErrorCode.UNSUPPORTED_ENFORCEMENT: 503,
        ArboraErrorCode.RESOURCE_ACCESS_DENIED: 403,
        ArboraErrorCode.WORKBENCH_WORKSPACE_FORBIDDEN: 403,
        ArboraErrorCode.WORKBENCH_PROTOCOL_INCOMPATIBLE: 409,
        ArboraErrorCode.WORKBENCH_EXTENSION_INCOMPATIBLE: 409,
        ArboraErrorCode.BUDGET_EXHAUSTED: 429,
        ArboraErrorCode.BUS_RECIPIENT_UNKNOWN: 404,
        ArboraErrorCode.CAPACITY_ACTUATION_FAILED: 502,
        ArboraErrorCode.CI_NOT_GREEN: 409,
        ArboraErrorCode.CLIENT_NOT_FOUND: 404,
        ArboraErrorCode.CONNECTION_NOT_FOUND: 404,
        ArboraErrorCode.CONNECTOR_RUN_NOT_FOUND: 404,
        ArboraErrorCode.ESCALATION_NOT_ALLOWED: 403,
        ArboraErrorCode.FLEET_LEASE_FENCED: 409,
        ArboraErrorCode.FLEET_SCOPE_REQUIRED: 403,
        ArboraErrorCode.IMAGE_NOT_DIGEST_PINNED: 400,
        ArboraErrorCode.INBOX_RECIPIENT_UNKNOWN: 404,
        ArboraErrorCode.INBOX_SEND_DENIED: 403,
        ArboraErrorCode.INTERFACE_NOT_FOUND: 404,
        ArboraErrorCode.INVALID_TASK_PLAN_RECEIPT: 400,
        ArboraErrorCode.LOCAL_MODEL_UNAVAILABLE: 503,
        ArboraErrorCode.CAPABILITY_UNAVAILABLE: 503,
        ArboraErrorCode.AMBIGUOUS_PROVIDER: 409,
        ArboraErrorCode.MAPPING_NOT_FOUND: 404,
        ArboraErrorCode.MAPPING_UNDECLARED: 422,
        ArboraErrorCode.ONTOLOGY_CODEC_INVALID: 422,
        ArboraErrorCode.ONTOLOGY_CODEC_LOSSY: 422,
        ArboraErrorCode.ONTOLOGY_CODEC_UNSUPPORTED: 422,
        ArboraErrorCode.ONTOLOGY_DRIFT: 409,
        ArboraErrorCode.ONTOLOGY_DUPLICATE: 409,
        ArboraErrorCode.PATH_ESCAPE: 400,
        ArboraErrorCode.PAYLOAD_TOO_LARGE: 413,
        ArboraErrorCode.PLAN_REQUIRED: 428,
        ArboraErrorCode.PRECONDITION_FAILED: 412,
        ArboraErrorCode.PROFILE_UNSET: 409,
        ArboraErrorCode.PROVISION_GRANT_DENIED: 403,
        ArboraErrorCode.REUSE_COMPONENT_MUTATION: 409,
        ArboraErrorCode.REUSE_UNREACHABLE: 503,
        ArboraErrorCode.RUN_LIMIT_NOT_ENFORCED: 501,
        ArboraErrorCode.SCOPE_DENIED: 403,
        ArboraErrorCode.SCOPE_MISSING: 403,
        ArboraErrorCode.SECRET_INLINE_REFUSED: 422,
        ArboraErrorCode.STEWARD_ROLE_MISSING: 403,
        ArboraErrorCode.TASK_PLAN_CONFLICT: 409,
        ArboraErrorCode.TASK_PLAN_INVALID: 400,
        ArboraErrorCode.TASK_PLAN_RETRY_REQUIRES_ORIGINAL_PUBLICATION: 409,
        ArboraErrorCode.SIGN_IN_NOT_SET_UP: 503,
        ArboraErrorCode.PERSON_NOT_ADMITTED: 403,
        ArboraErrorCode.PERSON_REFUSED: 403,
        ArboraErrorCode.CALLER_UNCLEAR: 403,
        ArboraErrorCode.TOKEN_SUPERSEDED: 401,
        ArboraErrorCode.TOKEN_TOO_LONG_LIVED: 401,
        ArboraErrorCode.SECOND_FACTOR_REQUIRED: 403,
        ArboraErrorCode.NAME_RESERVED: 403,
        ArboraErrorCode.IDENTITY_UNAVAILABLE: 503,
        ArboraErrorCode.TENANT_DENIED: 403,
        ArboraErrorCode.TENANT_UNRESOLVED: 403,
        ArboraErrorCode.TENANT_AMBIGUOUS: 403,
        ArboraErrorCode.TENANT_INVALID: 403,
        ArboraErrorCode.TENANT_RULE_INVALID: 500,
        ArboraErrorCode.FORWARD_ACTOR_MISSING: 401,
        ArboraErrorCode.FORWARD_AUDIENCE_MISSING: 400,
        ArboraErrorCode.FORWARD_EXCHANGE_REFUSED: 403,
        ArboraErrorCode.FORWARD_MODE_UNKNOWN: 500,
        ArboraErrorCode.TRUST_BUNDLE_MISSING: 503,
        ArboraErrorCode.TRUST_VERIFY_FAILED: 403,
        ArboraErrorCode.UPGRADE_REQUIRED: 426,
        ArboraErrorCode.WRITE_CONFLICT: 409,
        ArboraErrorCode.AGENT_NOT_FOUND: 404,
        ArboraErrorCode.PEER_CREDENTIAL_VALUE: 422,
        ArboraErrorCode.PEER_UNREACHABLE: 502,
        ArboraErrorCode.PEER_ENDPOINT_INSECURE: 400,
        ArboraErrorCode.UPSTREAM_FAILED: 502,
        ArboraErrorCode.SESSION_NOT_OWNED: 404,
        ArboraErrorCode.APPROVAL_EXPIRED: 409,
        ArboraErrorCode.APPROVAL_MISMATCH: 409,
        ArboraErrorCode.LIVE_STATE_TOOL_NOT_READ: 409,
        ArboraErrorCode.LIVE_STATE_UNAVAILABLE: 503,
        ArboraErrorCode.MANIFEST_INPUT_MISSING: 400,
        ArboraErrorCode.MANIFEST_INVALID: 400,
        ArboraErrorCode.ROLLOUT_FAILED: 502,
        ArboraErrorCode.USECASE_UNKNOWN: 404,
        ArboraErrorCode.USECASE_PHASE_OUT_OF_ORDER: 409,
        ArboraErrorCode.USECASE_APPROVAL_OPEN: 409,
        ArboraErrorCode.USECASE_APPROVAL_DENIED: 403,
        ArboraErrorCode.USECASE_APPROVAL_UNBOUND: 403,
        ArboraErrorCode.USECASE_RUN_TRANSITION_ILLEGAL: 409,
        ArboraErrorCode.USECASE_RUN_UNAVAILABLE: 503,
        ArboraErrorCode.CAPACITY_TRANSITION_ILLEGAL: 409,
        ArboraErrorCode.CAPACITY_LIMIT_REACHED: 429,
        ArboraErrorCode.TOC_DIGEST_STALE: 409,
        ArboraErrorCode.TASK_GRAPH_CYCLE: 400,
        ArboraErrorCode.TASK_GRAPH_DEPENDENCY_UNKNOWN: 400,
    }
)

_RETRYABLE = frozenset(
    {
        ArboraErrorCode.IDENTITY_UNAVAILABLE,
        ArboraErrorCode.POLICY_UNAVAILABLE,
        ArboraErrorCode.TIMEOUT,
        ArboraErrorCode.RATE_LIMITED,
        ArboraErrorCode.CAPACITY_THROTTLED,
    }
)


@dataclass(slots=True)
class ArboraRefusal(Exception):
    # Not frozen: raising sets ``__traceback__`` and context managers assign
    # it again, which a frozen slotted dataclass refuses with a TypeError.
    code: ArboraErrorCode
    message: str = "Request refused"
    details: Mapping[str, Any] = field(default_factory=dict)


def not_served(capability: str, spec_row: str, owner: str = "medulla") -> ArboraRefusal:
    """Refuse an operation whose capability its owner does not serve yet.

    ``capability`` names the deleted in-process module the operation used.
    ``spec_row`` is the owner's spec row that will serve it.
    """
    return ArboraRefusal(
        code=ArboraErrorCode.UNAVAILABLE,
        message=f"{owner} does not serve {capability} yet ({spec_row})",
        details={"owner": owner, "capability": capability, "spec_row": spec_row},
    )


@dataclass(slots=True)
class EngineRefusal(Exception):
    """An engine code whose HTTP status/retryability belong to its contract."""

    code: str
    message: str = "Engine request refused"
    details: Mapping[str, Any] = field(default_factory=dict)
    source: str = field(default="engine", init=False)


def _engine_error(code: str) -> tuple[int, bool] | None:
    """The status and repeatability of an engine code, or None for an unknown one."""
    from arbora.api.engine_errors import ENGINE_ERRORS

    return ENGINE_ERRORS.get(code)


@dataclass(slots=True)
class FleetRefusal(Exception):
    """A child's own code, with its provenance kept in details."""

    code: str
    server: str
    tool: str
    message: str = "Fleet call refused"
    retryable: bool = False
    #: The child's own error text, redacted and bounded by ``fleet_detail``
    #: before it reaches a caller (the static ``message`` never carries it).
    detail: str | None = None


@runtime_checkable
class OpErrorLike(Protocol):
    """Invocation pipeline refusal without importing its implementation."""

    @property
    def code(self) -> str: ...

    @property
    def details(self) -> Mapping[str, Any]: ...


_INDETERMINATE_MESSAGE = (
    "Outcome unknown: the request may or may not have taken effect; "
    "verify the target before retrying, using the audit reference"
)
_EFFECT_APPLIED_MESSAGE = (
    "The request took effect, but its outcome could not be recorded: do not repeat it; "
    "verify the target, using the audit reference"
)


_CODE_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        "PEER_UNREACHABLE": (
            "The peer received nothing: it is safe to send the request again, with a "
            "new idempotency key"
        ),
        # The engine's own two answers about a graph (ARBORA-OPS-R009.13).
        "PARTIAL_MATERIALIZATION": "The graph is still opening, try again",
        "GRAPH_UNREADABLE": (
            "The stored data of this graph can not be read: trying again does not help; "
            "tell the operator, the engine's log names the graph"
        ),
    }
)
_REPLY_NOT_STORED_MESSAGE = (
    "The peer answered, but its reply could not be written to the topic: do not forward "
    "the message again; ask the peer for the reply, using the message id"
)


def _public_message(default: str) -> str:
    """Only contract-owned static messages reach callers; dynamic text stays private.

    Existing engine/child messages can contain principal, tenant, credential,
    endpoint, or policy material. Their code remains precise while the public
    text is fixed until a dedicated structured privacy scrub is available.
    """

    return default


_FLEET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_FLEET_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}\Z")


#: Credential-shaped substrings a child error text may echo back.
_DETAIL_REDACTIONS = (
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?"),
    re.compile(
        r"(?i)\b([A-Za-z0-9_-]*(?:token|secret|password|passwd|api[_-]?key|authorization)[A-Za-z0-9_-]*)"
        r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
    ),
)
FLEET_DETAIL_MAX = 240


def fleet_detail(text: object) -> str | None:
    """A child's error text fit for its authorized caller: redacted, one line, bounded."""

    if not isinstance(text, str):
        return None
    out = " ".join(text.split())
    out = _DETAIL_REDACTIONS[0].sub(lambda m: f"{m.group(1)} [redacted]", out)
    out = _DETAIL_REDACTIONS[1].sub("[redacted]", out)
    out = _DETAIL_REDACTIONS[2].sub(
        lambda m: f"{m.group(1)}{m.group(2)}[redacted]", out
    )
    if len(out) > FLEET_DETAIL_MAX:
        out = out[: FLEET_DETAIL_MAX - 1] + "\u2026"
    return out or None


def _fleet_details(code: str, details: Mapping[str, Any]) -> dict[str, str]:
    """Project only bounded child provenance and the child's redacted error text."""

    if _FLEET_CODE.fullmatch(code) is None:
        raise ValueError("invalid fleet error code")
    server = details.get("server")
    tool = details.get("tool")
    if (
        not isinstance(server, str)
        or _FLEET_NAME.fullmatch(server) is None
        or not isinstance(tool, str)
        or _FLEET_NAME.fullmatch(tool) is None
    ):
        return {}
    projected = {"server": server, "tool": tool}
    detail = fleet_detail(details.get("detail"))
    if detail is not None:
        projected["detail"] = detail
    return projected


#: Field-name lists an ``INVALID_ARGUMENT`` refusal may name (ARBORA-OPS-R009.4).
_ARGUMENT_LISTS = ("fields", "unexpected", "missing", "invalid", "required")
_ENGINE_REASON = re.compile(r"\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b")
_ENGINE_AT = re.compile(r"\bat (\d{1,6}:\d{1,6})\b")


def _short_names(values: Any) -> list[str] | None:
    if not isinstance(values, (list, tuple)) or not values or len(values) > 64:
        return None
    if any(not isinstance(item, str) or len(item) > 128 for item in values):
        return None
    return list(values)


def _argument_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The field names an argument refusal names, never an input value.

    ARBORA-OPS-R009.4: the public envelope keeps ``field``, the field-name
    lists and an Arbora-authored ``reason``. Each is bounded; anything else is
    dropped.
    """
    public: dict[str, Any] = {}
    field_name = details.get("field")
    if isinstance(field_name, str) and 0 < len(field_name) <= 128:
        public["field"] = field_name
    for key in _ARGUMENT_LISTS:
        names = _short_names(details.get(key))
        if names is not None:
            public[key] = names
    reason = details.get("reason")
    if isinstance(reason, str) and 0 < len(reason) <= 200:
        public["reason"] = reason
    return public


def engine_reason_details(detail: str | None) -> dict[str, str]:
    """The engine's own reason code and source position, from its detail text.

    ARBORA-OPS-R009.4: the engine detail stays in the operator log. The public
    envelope gets only the first upper-snake reason code (``UQL_TRAILING_TOKENS``)
    and an ``at line:column`` position. Neither carries query data.
    """
    text = (detail or "")[:2_000]
    found = _ENGINE_REASON.search(text)
    if found is None:
        return {}
    public = {"reason_code": found.group(0)[:64]}
    position = _ENGINE_AT.search(text)
    if position is not None:
        public["at"] = position.group(1)
    return public


def _engine_details(details: Mapping[str, Any]) -> dict[str, Any]:
    public: dict[str, Any] = {}
    code = details.get("reason_code")
    if isinstance(code, str) and _ENGINE_REASON.fullmatch(code) and len(code) <= 64:
        public["reason_code"] = code
        at = details.get("at")
        if isinstance(at, str) and re.fullmatch(r"\d{1,6}:\d{1,6}", at):
            public["at"] = at
    return public


_FIX_CODES = frozenset(
    {
        ArboraErrorCode.INVALID_ARGUMENT,
        ArboraErrorCode.SCOPE_REQUIRED,
        ArboraErrorCode.PLAN_MISMATCH,
    }
)
_PLAN_CODES = frozenset(
    {ArboraErrorCode.CONFIRMATION_REQUIRED, ArboraErrorCode.STEP_UP_REQUIRED}
)


def _expiry(details: Mapping[str, Any]) -> dict[str, int]:
    """The plan's expiry, when it is a positive millisecond count."""
    expires = details.get("expires_at_ms")
    ok = isinstance(expires, int) and not isinstance(expires, bool) and expires > 0
    return {"expires_at_ms": expires} if ok and isinstance(expires, int) else {}


def _projected_details(
    code: ArboraErrorCode, details: Mapping[str, Any]
) -> dict[str, Any]:
    """The public details of a refusal, plus what lets the caller correct it.

    A refusal fixed by changing the call carries the fix (ARBORA-FLEET-R092.2:
    schema names and placeholders, never an input value); a preview carries the
    plan's expiry (ARBORA-FLEET-R092.4).
    """
    projected = _public_details(code, details)
    if code in _FIX_CODES:
        from arbora.api.invoke.refusal_fix import project_fix

        projected.update(project_fix(details))
    if code in _PLAN_CODES and projected:
        projected.update(_expiry(details))
    return projected


def _public_details(
    code: ArboraErrorCode, details: Mapping[str, Any]
) -> dict[str, Any]:
    """Project only reviewed, bounded fields into a Arbora refusal."""

    if code in {
        ArboraErrorCode.CONFIRMATION_REQUIRED,
        ArboraErrorCode.STEP_UP_REQUIRED,
    }:
        return _confirmation_details(code, details)
    projector = _DETAIL_PROJECTORS.get(code)
    if projector is not None:
        return projector(details)
    key = {ArboraErrorCode.SCOPE_REQUIRED: "missing_scopes"}.get(code)
    if key is None:
        return {}
    values = details.get(key)
    if not isinstance(values, (list, tuple)) or len(values) > 64:
        return {}
    if any(not isinstance(item, str) or len(item) > 128 for item in values):
        return {}
    return {key: list(values)}


_POLICY_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")
_PHRASE = re.compile(r"[a-z]{1,16}( [a-z]{1,16}){1,11}")


def _policy_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The closed reason a policy refusal names, and the connector it concerns.

    A reason is a snake_case code from the gate that refused (for example
    ``conformance_evidence_expired``); free text is never reflected.
    """
    projected: dict[str, Any] = {}
    reason = details.get("reason")
    if isinstance(reason, str) and _POLICY_REASON.fullmatch(reason):
        projected["reason"] = reason
        connector = details.get("connector")
        if isinstance(connector, str) and 0 < len(connector) <= 128:
            projected["connector"] = connector
        projected.update(_texts(details, {"next_step": _SENTENCE}))
    return projected


#: A sentence that arbora wrote: letters and plain signs, so no address and no number.
_SENTENCE = re.compile(r"[A-Za-z][A-Za-z ,.:_'-]{0,239}")
_ROLE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}")
_APPROVAL_TEXTS = MappingProxyType(
    {
        "reason": re.compile(r"[a-z][a-z0-9_]{0,63}|[a-z]{2,16}( [a-z]{2,16}){1,7}"),
        "approval_id": re.compile(r"action_approval:[A-Za-z0-9:_-]{1,128}"),
        "action_class": re.compile(r"[\x21-\x7e]{1,512}"),
        "where": _SENTENCE,
        "next_step": _SENTENCE,
    }
)


def _texts(
    details: Mapping[str, Any], shapes: Mapping[str, re.Pattern[str]]
) -> dict[str, Any]:
    """Each named text that has its shape; the others are left out."""
    found = {name: _matching_text(details.get(name), shapes[name]) for name in shapes}
    return {name: text for name, text in found.items() if text is not None}


def _approval_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """What a waiting operation needs: who can approve it, where, and why it waits.

    ARBORA-OPS-R918.27: names and sentences of arbora only, never a value of an argument.
    """
    projected = _texts(details, _APPROVAL_TEXTS)
    roles = details.get("approver_roles")
    if isinstance(roles, (list, tuple)) and 0 < len(roles) <= 16:
        named = [role for role in roles if _matching_text(role, _ROLE)]
        projected.update({"approver_roles": named} if named else {})
    return projected


_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){0,5}")
_CAPABILITY_REASON = re.compile(r"[A-Z][A-Z_]{0,63}")


def _matching_text(value: object, shape: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and shape.fullmatch(value) else None


def _refused_declarations(value: object) -> list[dict[str, str]]:
    """Each refused declaration as its server and Arbora's own reason, bounded."""
    if not isinstance(value, (list, tuple)) or len(value) > 16:
        return []
    return [
        {"server": row["server"][:128], "reason": row["reason"][:120]}
        for row in value
        if isinstance(row, Mapping)
        and isinstance(row.get("server"), str)
        and isinstance(row.get("reason"), str)
    ]


def _capability_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The capability nobody provides, why, and the declaration that fixes it.

    ARBORA-FLEET-R121: the capability id and reason are closed shapes; the
    fix text and the connector names are Arbora-authored or registry names,
    bounded; a refused declaration names its server and Arbora's own reason.
    """
    fix = details.get("fix")
    found: dict[str, Any] = {
        "capability": _matching_text(details.get("capability"), _CAPABILITY_ID),
        "reason": _matching_text(details.get("reason"), _CAPABILITY_REASON),
        "fix": fix if isinstance(fix, str) and len(fix) <= 240 else None,
        "declared_by_unadmitted": _short_names(details.get("declared_by_unadmitted")),
        "excluded": _short_names(details.get("excluded")),
        "providers": _short_names(details.get("providers")),
        "refused_declarations": _refused_declarations(
            details.get("refused_declarations")
        )
        or None,
    }
    return {key: value for key, value in found.items() if value is not None}


def _group_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The offending group name a group refusal carries, never a free text."""
    group = details.get("group")
    if not isinstance(group, str) or len(group) > 128:
        return {}
    return {"group": group}


def _load_cap_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """Which cap overflowed plus the bounded id lists it names.

    A pinned-cap refusal names ``cap: pinned`` and the pinned list; a
    session-cap refusal names the loaded items (ARBORA-FLEET-R059.6)."""
    projected: dict[str, Any] = {}
    cap = details.get("cap")
    if cap in {"pinned", "session"}:
        projected["cap"] = cap
    for key in ("loaded_items", "pinned"):
        names = _short_names(details.get(key))
        if names is not None:
            projected[key] = names
    return projected


#: The closed reason vocabulary a coverage offender may carry.
_COVERAGE_REASONS = frozenset({"no_endpoint", "not_admitted"})


def _typed_reason(details: Mapping[str, Any]) -> dict[str, str]:
    """The closed snake_case reason and cause the refusing gate named, never free text.

    A refusal is never bare (ARBORA-OPS-R867.1): the reason and cause a caller can
    act on reach the envelope, and any other text stays in the operator log.
    """
    typed: dict[str, str] = {}
    for key in ("reason", "cause", "hint"):
        value = details.get(key)
        if isinstance(value, str) and _POLICY_REASON.fullmatch(value):
            typed[key] = value
        elif key == "reason" and isinstance(value, str) and _PHRASE.fullmatch(value):
            # An Arbora-authored short phrase ("plan lease unavailable") is its code.
            typed[key] = value.replace(" ", "_")
    return typed


def _coverage_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """Only the named offenders a strict coverage refusal carries.

    Healthy servers are never listed: ``missing`` holds ``{server, reason}``
    pairs over the closed reason vocabulary, ``zero_tools`` the zero-tool
    server names (ARBORA-FLEET-R060.4)."""
    projected: dict[str, Any] = {}
    missing = details.get("missing")
    if isinstance(missing, (list, tuple)) and missing and len(missing) <= 64:
        offenders: list[dict[str, str] | str] = []
        for item in missing:
            if isinstance(item, Mapping):
                server = item.get("server")
                reason = item.get("reason")
                if (
                    not isinstance(server, str)
                    or len(server) > 128
                    or reason not in _COVERAGE_REASONS
                ):
                    return {}
                offenders.append({"server": server, "reason": reason})
            elif isinstance(item, str) and 0 < len(item) <= 128:
                offenders.append(item)
            else:
                return {}
        projected["missing"] = offenders
    zero_tools = _short_names(details.get("zero_tools"))
    if zero_tools is not None:
        projected["zero_tools"] = zero_tools
    projected.update(_typed_reason(details))
    projected.update(sandbox_details(details, _short_names(details.get("layers"))))
    return projected


def _indeterminate_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """Project the fixed audit reason and a bounded reconciliation handle."""

    # The audit adapter emits this fixed reason when it cannot record the
    # outcome of an effect. Never reflect an arbitrary backend message.
    projected: dict[str, Any] = (
        {"reason": "audit outcome unavailable"}
        if details.get("reason") == "audit outcome unavailable"
        else {}
    )
    reference = _audit_reference(details.get("audit_ref"))
    if reference is not None:
        projected["audit_ref"] = reference
    projected.update(_applied_marker(details))
    projected.update(_forwarded_message(details))
    return projected


def _forwarded_message(details: Mapping[str, Any]) -> dict[str, Any]:
    """The forwarded message that a lost answer or reply is about."""
    message_id, answered = details.get("message_id"), details.get("answered")
    if not isinstance(message_id, str) or type(answered) is not int or answered < 0:
        return {}
    try:
        return {"message_id": str(uuid.UUID(message_id)), "answered": answered}
    except ValueError:
        return {}


def _applied_marker(details: Mapping[str, Any]) -> dict[str, bool]:
    """The marker of an effect that took place, and nothing else."""
    applied = details.get("effect_applied") is True
    return {"effect_applied": True} if applied else {}


def _indeterminate_message(details: Mapping[str, Any]) -> str:
    """What the caller may do after an outcome that arbora does not know."""
    if not _applied_marker(details):
        return _INDETERMINATE_MESSAGE
    if _forwarded_message(details):
        return _REPLY_NOT_STORED_MESSAGE
    return _EFFECT_APPLIED_MESSAGE


def _default_message(code: str, source: str, details: Mapping[str, Any]) -> str:
    """The fixed public text of a refusal."""
    if code == "INDETERMINATE":
        return _indeterminate_message(details)
    return (
        _CODE_MESSAGES.get(code)
        or {
            "arbora": SENTENCES.get(code, "Request refused"),
            "fleet": "Fleet call refused",
            "engine": "Engine request refused",
        }[source]
    )


_DETAIL_PROJECTORS: Mapping[
    ArboraErrorCode, Callable[[Mapping[str, Any]], dict[str, Any]]
] = MappingProxyType(
    {
        ArboraErrorCode.INDETERMINATE: _indeterminate_details,
        ArboraErrorCode.INVALID_ARGUMENT: _argument_details,
        ArboraErrorCode.RUN_LIMIT_NOT_ENFORCED: _argument_details,
        ArboraErrorCode.FLEET_GROUP_INVALID: _group_details,
        ArboraErrorCode.LOAD_CAP_EXCEEDED: _load_cap_details,
        ArboraErrorCode.UNAVAILABLE: _coverage_details,
        ArboraErrorCode.POLICY_DENIED: _policy_details,
        ArboraErrorCode.APPROVAL_REQUIRED: _approval_details,
        ArboraErrorCode.SELF_APPROVAL: _approval_details,
        ArboraErrorCode.CAPABILITY_UNAVAILABLE: _capability_details,
        ArboraErrorCode.AMBIGUOUS_PROVIDER: _capability_details,
    }
)


def _audit_reference(value: object) -> str | None:
    """Project the audit adapter's bounded pair, never arbitrary backend text.

    This reference identifies a reservation; it grants no reconciliation access.
    The reconciliation authority must independently verify caller and tenant.
    """

    if not isinstance(value, str) or len(value) > 89:
        return None
    try:
        pair = json.loads(value)
    except (ValueError, RecursionError):
        return None
    if not isinstance(pair, list) or len(pair) != 2:
        return None
    digest, sequence = pair
    if (
        not isinstance(digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        or type(sequence) is not int
        or not 0 <= sequence <= (1 << 64) - 1
    ):
        return None
    return f"arbora_audit:{digest}:{sequence}"


def _confirmation_details(
    code: ArboraErrorCode, details: Mapping[str, Any]
) -> dict[str, Any]:
    """Keep only the bounded lease reference and UI route needed to resume."""

    plan_ref = details.get("plan_ref")
    op = details.get("op")
    effect = details.get("effect")
    if plan_ref is None:
        # No plan exists yet: say why a plan is needed and how to get one.
        return _typed_reason(details)
    if (
        not isinstance(plan_ref, str)
        or re.fullmatch(r"arbora_plan:[0-9a-f]{48}", plan_ref) is None
    ):
        return {}
    if (
        not isinstance(op, str)
        or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,127}", op) is None
    ):
        return {}
    if effect not in {"read", "write", "admin", "destructive"}:
        return {}
    projected = {"plan_ref": plan_ref, "op": op, "effect": effect}
    projected.update(_typed_reason(details))
    if code == ArboraErrorCode.STEP_UP_REQUIRED:
        console_url = details.get("console_url")
        if console_url == f"/console/confirm/{plan_ref}":
            projected["console_url"] = console_url
    return projected


def _classify_arbora_refusal(
    error: ArboraRefusal,
) -> tuple[str, str, int, bool, dict[str, Any]]:
    return (
        error.code.value,
        "arbora",
        _ARBORA_STATUS[error.code],
        error.code in _RETRYABLE,
        _projected_details(error.code, error.details),
    )


def _classify_fleet_code(
    code: str, *, retryable: bool, details: Mapping[str, Any]
) -> tuple[str, str, int, bool, dict[str, Any]]:
    return code, "fleet", 502, retryable, _fleet_details(code, details)


def _classify_fleet_refusal(
    error: FleetRefusal,
) -> tuple[str, str, int, bool, dict[str, Any]]:
    if not error.code or not error.server or not error.tool:
        raise ValueError("incomplete fleet refusal")
    return _classify_fleet_code(
        error.code,
        retryable=error.retryable,
        details={"server": error.server, "tool": error.tool, "detail": error.detail},
    )


def _unmapped_code(code: str) -> tuple[str, str, int, bool, dict[str, Any]]:
    """A code without a mapping is a typed ``INTERNAL``, never an untyped 500.

    The unmapped code rides in ``details`` (bounded, code-shaped only) so the
    caller and the operator can see which refusal lacks a wire mapping.
    """
    details: dict[str, Any] = {}
    if isinstance(code, str) and _FLEET_CODE.fullmatch(code) is not None:
        details["unmapped_code"] = code
    _logger.warning(
        "refusal code %s has no wire mapping", details.get("unmapped_code", "(no code)")
    )
    return (
        ArboraErrorCode.INTERNAL.value,
        "arbora",
        _ARBORA_STATUS[ArboraErrorCode.INTERNAL],
        False,
        details,
    )


def _classify_arbora_code(
    code: str, details: Mapping[str, Any]
) -> tuple[str, str, int, bool, dict[str, Any]]:
    parsed = ArboraErrorCode(code)
    return (
        parsed.value,
        "arbora",
        _ARBORA_STATUS[parsed],
        parsed in _RETRYABLE,
        _projected_details(parsed, details),
    )


def _member(code: str) -> ArboraErrorCode | None:
    try:
        return ArboraErrorCode(code)
    except ValueError:
        return None


def _classify_open_code(
    code: str, details: Mapping[str, Any]
) -> tuple[str, str, int, bool, dict[str, Any]]:
    """An Arbora-sourced code: its mapping, or a typed ``INTERNAL`` naming the code."""
    if _member(code) is None:
        return _unmapped_code(code)
    return _classify_arbora_code(code, details)


def _classify_engine_error(
    error: OpErrorLike,
) -> tuple[str, str, int, bool, dict[str, Any]]:
    mapped = _engine_error(error.code)
    if mapped is None:
        return _unmapped_code(error.code)
    details = _engine_details(getattr(error, "details", None) or {})
    return error.code, "engine", *mapped, details


def _classify_op_error(
    error: OpErrorLike,
) -> tuple[str, str, int, bool, dict[str, Any]]:
    source = getattr(error, "source", "arbora")
    if source == "engine":
        return _classify_engine_error(error)
    if source == "fleet":
        return _classify_fleet_code(error.code, retryable=False, details=error.details)
    if source != "arbora":
        raise ValueError("unknown operation error source")
    return _classify_open_code(error.code, error.details)


def _classified_error(
    error: ArboraRefusal | FleetRefusal | OpErrorLike | Exception,
) -> tuple[str, str, int, bool, dict[str, Any]]:
    if isinstance(error, ArboraRefusal):
        return _classify_arbora_refusal(error)
    if isinstance(error, FleetRefusal):
        return _classify_fleet_refusal(error)
    if isinstance(error, OpErrorLike):
        return _classify_op_error(error)
    return ArboraErrorCode.INTERNAL.value, "arbora", 500, False, {}


_RPC_CODES: Mapping[ArboraErrorCode, int] = MappingProxyType(
    {
        ArboraErrorCode.UNAUTHENTICATED: -32001,
        ArboraErrorCode.UNKNOWN_OP: -32601,
        ArboraErrorCode.SURFACE_NOT_ALLOWED: -32004,
        ArboraErrorCode.PRINCIPAL_NOT_ALLOWED: -32004,
        ArboraErrorCode.SCOPE_REQUIRED: -32003,
        ArboraErrorCode.SUBJECT_ACCESS_DENIED: -32003,
        ArboraErrorCode.VERB_MISMATCH: -32602,
        ArboraErrorCode.INVALID_ARGUMENT: -32602,
        ArboraErrorCode.PLAN_EXPIRED: -32009,
        ArboraErrorCode.PLAN_CONSUMED: -32009,
        ArboraErrorCode.PLAN_MISMATCH: -32009,
        ArboraErrorCode.PLAN_STALE: -32009,
        ArboraErrorCode.POLICY_DENIED: -32003,
        ArboraErrorCode.POLICY_UNAVAILABLE: -32050,
        ArboraErrorCode.LOAD_CAP_EXCEEDED: -32009,
        ArboraErrorCode.FLEET_GROUP_INVALID: -32602,
        ArboraErrorCode.UNKNOWN_TOOL: -32601,
        ArboraErrorCode.NOT_FOUND: -32002,
        ArboraErrorCode.UNAVAILABLE: -32050,
        ArboraErrorCode.TIMEOUT: -32051,
        ArboraErrorCode.INDETERMINATE: -32052,
        ArboraErrorCode.RATE_LIMITED: -32029,
        ArboraErrorCode.CAPACITY_THROTTLED: -32029,
        ArboraErrorCode.REVISION_CONFLICT: -32005,
        ArboraErrorCode.INTERNAL: -32603,
        ArboraErrorCode.RESOURCE_LIMIT: -32029,
        ArboraErrorCode.ELEVATION_STALE_VIEW: -32003,
        ArboraErrorCode.ELEVATION_APPROVAL_SURFACE: -32003,
        ArboraErrorCode.ELEVATION_APPROVER_DELEGATED: -32003,
        ArboraErrorCode.ELEVATION_APPROVER_SCOPE: -32003,
        ArboraErrorCode.UNKNOWN_KIND: -32602,
        ArboraErrorCode.USER_NOT_FOUND: -32002,
        ArboraErrorCode.WORKSTREAM_NOT_FOUND: -32002,
        ArboraErrorCode.USER_EXISTS: -32009,
        ArboraErrorCode.LAST_ADMIN_PROTECTED: -32009,
        ArboraErrorCode.ROLE_UNKNOWN: -32602,
        ArboraErrorCode.PROVIDER_INVALID: -32602,
        ArboraErrorCode.GROUP_INVALID: -32602,
        ArboraErrorCode.SCOPE_UNKNOWN: -32602,
        ArboraErrorCode.STEP_OUT_OF_ORDER: -32009,
        ArboraErrorCode.AUDIT_CHAIN_BROKEN: -32009,
        ArboraErrorCode.CONSOLE_ORIGIN_REQUIRED: -32003,
        ArboraErrorCode.MFA_STALE: -32003,
        ArboraErrorCode.MFA_CODE_INVALID: -32602,
        ArboraErrorCode.ENROLLMENT_EXPIRED: -32009,
        ArboraErrorCode.WEBAUTHN_ORIGIN_MISMATCH: -32003,
        ArboraErrorCode.WEBAUTHN_CHALLENGE_USED: -32009,
        ArboraErrorCode.WEBAUTHN_ATTESTATION_INVALID: -32602,
        ArboraErrorCode.MFA_ENROLLMENT_REQUIRED: -32003,
        ArboraErrorCode.CLIENT_SESSION_MISSING: -32003,
        ArboraErrorCode.ARTIFACT_STALE: -32009,
        ArboraErrorCode.STALE_CURSOR: -32009,
        ArboraErrorCode.STALE_REVISION: -32009,
        ArboraErrorCode.IDEMPOTENCY_CONFLICT: -32009,
        ArboraErrorCode.CHILD_TARGET_TERMINAL: -32009,
        ArboraErrorCode.CHILD_REVISION_STALE: -32009,
        ArboraErrorCode.CHILD_OWNER_MISMATCH: -32003,
        ArboraErrorCode.CHILD_INPUT_TOO_LARGE: -32602,
        ArboraErrorCode.BUNDLE_TOO_LARGE: -32602,
        ArboraErrorCode.CHILD_LIMIT_EXHAUSTED: -32029,
        ArboraErrorCode.CONTINUATION_HISTORY_UNSUPPORTED: -32009,
        ArboraErrorCode.CONTINUATION_LIFECYCLE_INVALID: -32009,
        ArboraErrorCode.RECEIPT_MISMATCH: -32603,
        ArboraErrorCode.AGENT_REF_FORGED: -32003,
        ArboraErrorCode.PRINCIPAL_NOT_HUMAN: -32003,
        ArboraErrorCode.CAPTURE_DENIED: -32003,
        ArboraErrorCode.EGRESS_DENIED: -32003,
        ArboraErrorCode.PROVIDER_UNAVAILABLE: -32050,
        ArboraErrorCode.PROJECT_MODE_REFERENCE: -32009,
        ArboraErrorCode.RUN_NOT_FOUND: -32002,
        ArboraErrorCode.DELIVERY_NOT_FOUND: -32002,
        ArboraErrorCode.MACHINE_NOT_FOUND: -32002,
        ArboraErrorCode.TRANSITION_REFUSED: -32009,
        ArboraErrorCode.HOSTS_FILE_INVALID: -32602,
        ArboraErrorCode.CONNECTOR_MISSING: -32001,
        ArboraErrorCode.HOST_UNREACHABLE: -32001,
        ArboraErrorCode.PROBE_SHAPE_INVALID: -32001,
        ArboraErrorCode.SNAPSHOT_INVALID: -32602,
        ArboraErrorCode.IDENTITY_CONFLICT: -32009,
        ArboraErrorCode.IDENTITY_DUPLICATE: -32009,
        ArboraErrorCode.INGEST_REFUSED: -32602,
        ArboraErrorCode.MERGE_APPROVAL_REQUIRED: -32003,
        ArboraErrorCode.MERGE_HEAD_MISMATCH: -32009,
        ArboraErrorCode.MERGE_BY_PLATFORM_REFUSED: -32003,
        ArboraErrorCode.SCM_SIGNATURE_INVALID: -32001,
        ArboraErrorCode.SCM_EVENT_UNSUPPORTED: -32602,
        ArboraErrorCode.ENDPOINT_TRANSITION_ILLEGAL: -32602,
        ArboraErrorCode.ROUTING_RULE_BROKEN: -32602,
        ArboraErrorCode.INVENTORY_STALE: -32009,
        ArboraErrorCode.INVENTORY_UNCONFIGURED: -32603,
        ArboraErrorCode.ENDPOINT_NOT_FOUND: -32602,
        ArboraErrorCode.INVENTORY_ROLE_UNRESOLVED: -32602,
        ArboraErrorCode.INVENTORY_UNWRITABLE: -32603,
        ArboraErrorCode.STATE_UNKNOWN: -32602,
        ArboraErrorCode.FEEDBACK_EVENT_INVALID: -32602,
        ArboraErrorCode.EFFECT_UNCERTAIN: -32009,
        ArboraErrorCode.PROCESS_PROMPT_UNRESOLVED: -32602,
        ArboraErrorCode.HISTORY_REVISION_CONFLICT: -32009,
        ArboraErrorCode.AUTHORITY_UNAVAILABLE: -32050,
        ArboraErrorCode.UNSUPPORTED_ENFORCEMENT: -32050,
        ArboraErrorCode.RESOURCE_ACCESS_DENIED: -32003,
        ArboraErrorCode.WORKBENCH_WORKSPACE_FORBIDDEN: -32003,
        ArboraErrorCode.WORKBENCH_PROTOCOL_INCOMPATIBLE: -32009,
        ArboraErrorCode.WORKBENCH_EXTENSION_INCOMPATIBLE: -32009,
        ArboraErrorCode.BUDGET_EXHAUSTED: -32029,
        ArboraErrorCode.BUS_RECIPIENT_UNKNOWN: -32002,
        ArboraErrorCode.CAPACITY_ACTUATION_FAILED: -32603,
        ArboraErrorCode.CI_NOT_GREEN: -32009,
        ArboraErrorCode.CLIENT_NOT_FOUND: -32002,
        ArboraErrorCode.CONNECTION_NOT_FOUND: -32002,
        ArboraErrorCode.CONNECTOR_RUN_NOT_FOUND: -32002,
        ArboraErrorCode.ESCALATION_NOT_ALLOWED: -32003,
        ArboraErrorCode.FLEET_LEASE_FENCED: -32009,
        ArboraErrorCode.FLEET_SCOPE_REQUIRED: -32003,
        ArboraErrorCode.IMAGE_NOT_DIGEST_PINNED: -32602,
        ArboraErrorCode.INBOX_RECIPIENT_UNKNOWN: -32002,
        ArboraErrorCode.INBOX_SEND_DENIED: -32003,
        ArboraErrorCode.INTERFACE_NOT_FOUND: -32002,
        ArboraErrorCode.INVALID_TASK_PLAN_RECEIPT: -32602,
        ArboraErrorCode.LOCAL_MODEL_UNAVAILABLE: -32050,
        ArboraErrorCode.CAPABILITY_UNAVAILABLE: -32050,
        ArboraErrorCode.AMBIGUOUS_PROVIDER: -32602,
        ArboraErrorCode.MAPPING_NOT_FOUND: -32002,
        ArboraErrorCode.MAPPING_UNDECLARED: -32602,
        ArboraErrorCode.ONTOLOGY_CODEC_INVALID: -32602,
        ArboraErrorCode.ONTOLOGY_CODEC_LOSSY: -32602,
        ArboraErrorCode.ONTOLOGY_CODEC_UNSUPPORTED: -32602,
        ArboraErrorCode.ONTOLOGY_DRIFT: -32009,
        ArboraErrorCode.ONTOLOGY_DUPLICATE: -32009,
        ArboraErrorCode.PATH_ESCAPE: -32602,
        ArboraErrorCode.PAYLOAD_TOO_LARGE: -32602,
        ArboraErrorCode.PLAN_REQUIRED: -32009,
        ArboraErrorCode.PRECONDITION_FAILED: -32009,
        ArboraErrorCode.PROFILE_UNSET: -32009,
        ArboraErrorCode.PROVISION_GRANT_DENIED: -32003,
        ArboraErrorCode.REUSE_COMPONENT_MUTATION: -32009,
        ArboraErrorCode.REUSE_UNREACHABLE: -32050,
        ArboraErrorCode.RUN_LIMIT_NOT_ENFORCED: -32004,
        ArboraErrorCode.SCOPE_DENIED: -32003,
        ArboraErrorCode.SCOPE_MISSING: -32003,
        ArboraErrorCode.SECRET_INLINE_REFUSED: -32602,
        ArboraErrorCode.SOURCES_BLOCK_MISSING: -32603,
        ArboraErrorCode.STEWARD_ROLE_MISSING: -32003,
        ArboraErrorCode.TASK_PLAN_CONFLICT: -32009,
        ArboraErrorCode.TASK_PLAN_INVALID: -32602,
        ArboraErrorCode.TASK_PLAN_RETRY_REQUIRES_ORIGINAL_PUBLICATION: -32009,
        ArboraErrorCode.SIGN_IN_NOT_SET_UP: -32050,
        ArboraErrorCode.PERSON_NOT_ADMITTED: -32003,
        ArboraErrorCode.PERSON_REFUSED: -32003,
        ArboraErrorCode.CALLER_UNCLEAR: -32003,
        ArboraErrorCode.TOKEN_SUPERSEDED: -32003,
        ArboraErrorCode.TOKEN_TOO_LONG_LIVED: -32003,
        ArboraErrorCode.SECOND_FACTOR_REQUIRED: -32003,
        ArboraErrorCode.NAME_RESERVED: -32003,
        ArboraErrorCode.IDENTITY_UNAVAILABLE: -32050,
        ArboraErrorCode.TENANT_DENIED: -32003,
        ArboraErrorCode.TENANT_UNRESOLVED: -32003,
        ArboraErrorCode.TENANT_AMBIGUOUS: -32003,
        ArboraErrorCode.TENANT_INVALID: -32003,
        ArboraErrorCode.TENANT_RULE_INVALID: -32003,
        ArboraErrorCode.FORWARD_ACTOR_MISSING: -32003,
        ArboraErrorCode.FORWARD_AUDIENCE_MISSING: -32003,
        ArboraErrorCode.FORWARD_EXCHANGE_REFUSED: -32003,
        ArboraErrorCode.FORWARD_MODE_UNKNOWN: -32003,
        ArboraErrorCode.TRUST_BUNDLE_MISSING: -32050,
        ArboraErrorCode.TRUST_VERIFY_FAILED: -32003,
        ArboraErrorCode.UPGRADE_REQUIRED: -32009,
        ArboraErrorCode.WRITE_CONFLICT: -32009,
        ArboraErrorCode.AGENT_NOT_FOUND: -32002,
        ArboraErrorCode.PEER_CREDENTIAL_VALUE: -32602,
        ArboraErrorCode.PEER_UNREACHABLE: -32050,
        ArboraErrorCode.PEER_ENDPOINT_INSECURE: -32602,
        ArboraErrorCode.UPSTREAM_FAILED: -32603,
        ArboraErrorCode.SESSION_NOT_OWNED: -32002,
        ArboraErrorCode.APPROVAL_EXPIRED: -32009,
        ArboraErrorCode.APPROVAL_MISMATCH: -32009,
        ArboraErrorCode.LIVE_STATE_TOOL_NOT_READ: -32009,
        ArboraErrorCode.LIVE_STATE_UNAVAILABLE: -32050,
        ArboraErrorCode.MANIFEST_INPUT_MISSING: -32602,
        ArboraErrorCode.MANIFEST_INVALID: -32602,
        ArboraErrorCode.ROLLOUT_FAILED: -32603,
        ArboraErrorCode.ALREADY_DECIDED: -32009,
        ArboraErrorCode.APPROVAL_DENIED: -32003,
        ArboraErrorCode.APPROVAL_REQUIRED: -32003,
        ArboraErrorCode.CONTENT_QUARANTINED: -32602,
        ArboraErrorCode.HOOK_FAILED: -32603,
        ArboraErrorCode.HOOK_REJECTED: -32602,
        ArboraErrorCode.SELF_APPROVAL: -32003,
        ArboraErrorCode.UNSCREENED_MEMORY_WRITE: -32602,
        ArboraErrorCode.WRITE_BACK_BINDING_CHANGED: -32009,
        ArboraErrorCode.WRITE_BACK_CONFIG_CHANGED: -32009,
        ArboraErrorCode.WRITE_BACK_EFFECT_UNCERTAIN: -32603,
        ArboraErrorCode.WRITE_BACK_INTENT_MISMATCH: -32602,
        ArboraErrorCode.WRITE_BACK_PLAN_UNBOUND: -32009,
        ArboraErrorCode.WRITE_BACK_PRODUCER_MISSING: -32050,
        ArboraErrorCode.WRITE_BACK_RECEIPT_UNBOUND: -32603,
        ArboraErrorCode.WRITE_BACK_REPLAY_UNAVAILABLE: -32050,
        ArboraErrorCode.WRITE_BACK_REPLAY_UNRESOLVED: -32009,
        ArboraErrorCode.WRITE_BACK_UNKNOWN_FIELD: -32602,
        ArboraErrorCode.GRAPH_IRI_INVALID: -32602,
        ArboraErrorCode.DESKTOP_GRANT_MISSING: -32002,
        ArboraErrorCode.DESKTOP_GRANT_CROSS_TENANT: -32002,
        ArboraErrorCode.DESKTOP_GRANT_REVOKED: -32009,
        ArboraErrorCode.FORK_PREFIX_UNSUPPORTED: -32602,
        ArboraErrorCode.FORK_SOURCE_NOT_OWN_USER_TURN: -32602,
        ArboraErrorCode.CONFLICT: -32009,
        ArboraErrorCode.LISTING_NOT_FOUND: -32002,
        ArboraErrorCode.CAPACITY_UNAVAILABLE: -32050,
        ArboraErrorCode.USECASE_UNKNOWN: -32002,
        ArboraErrorCode.USECASE_PHASE_OUT_OF_ORDER: -32009,
        ArboraErrorCode.USECASE_APPROVAL_OPEN: -32009,
        ArboraErrorCode.USECASE_APPROVAL_DENIED: -32003,
        ArboraErrorCode.USECASE_APPROVAL_UNBOUND: -32003,
        ArboraErrorCode.USECASE_RUN_TRANSITION_ILLEGAL: -32009,
        ArboraErrorCode.USECASE_RUN_UNAVAILABLE: -32050,
        ArboraErrorCode.CAPACITY_TRANSITION_ILLEGAL: -32009,
        ArboraErrorCode.CAPACITY_LIMIT_REACHED: -32050,
        ArboraErrorCode.TOC_DIGEST_STALE: -32009,
        ArboraErrorCode.TASK_GRAPH_CYCLE: -32602,
        ArboraErrorCode.TASK_GRAPH_DEPENDENCY_UNKNOWN: -32602,
    }
)


def _arbora_rpc_pair(code: str) -> tuple[int, int]:
    """JSON-RPC and HTTP status of an Arbora code; one outside the enum is ``INTERNAL``."""
    typed = _member(code) or ArboraErrorCode.INTERNAL
    return _RPC_CODES[typed], _ARBORA_STATUS[typed]


def _engine_rpc_pair(code: str) -> tuple[int, int]:
    """JSON-RPC and HTTP status of an engine code; an unknown one is ``INTERNAL``."""
    mapped = _engine_error(code)
    if mapped is None:
        return _arbora_rpc_pair(ArboraErrorCode.INTERNAL)
    return -32000, mapped[0]


def a2a_error_status(
    code: ArboraErrorCode | str, *, source: str = "arbora"
) -> tuple[int, int]:
    """Return JSON-RPC and HTTP status without reclassifying engine codes."""

    if source == "engine":
        return _engine_rpc_pair(str(code))
    if source == "fleet":
        if _FLEET_CODE.fullmatch(str(code)) is None:
            raise ValueError("invalid fleet error code")
        return -32000, 502
    if source != "arbora":
        raise ValueError("unknown operation error source")
    return _arbora_rpc_pair(str(code))


def to_envelope(
    error: ArboraRefusal | FleetRefusal | OpErrorLike | Exception,
    *,
    op: str,
    request_id: str,
    registry_digest: str,
) -> tuple[int, dict[str, Any]]:
    """Return an HTTP status and a surface-independent failure envelope."""

    if not op or not request_id or not registry_digest:
        raise ValueError("error envelope requires op, request_id, registry_digest")
    code, source, status, retryable, details = _classified_error(error)
    if code in {"UNAVAILABLE", "INTERNAL"}:
        # The envelope carries only reviewed fields; the operator log keeps
        # the internal cause of a refusal the caller cannot act on.
        _logger.warning(
            "operation %s refused %s (%s): %r",
            op,
            code,
            request_id,
            getattr(error, "details", None) or type(error).__name__,
            exc_info=isinstance(error, Exception)
            and not isinstance(error, (ArboraRefusal, FleetRefusal)),
        )
    message = _public_message(_default_message(code, source, details))
    envelope = {
        "ok": False,
        "error": {
            "code": code,
            "source": source,
            "message": message,
            "retryable": retryable,
            "op": op,
            "request_id": request_id,
            "details": details,
        },
        "meta": {"registry_digest": registry_digest, "api_version": "v1"},
    }
    return status, envelope
