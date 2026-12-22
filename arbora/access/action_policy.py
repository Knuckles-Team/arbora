"""Operational action policy — the single autonomy decision point.

CONCEPT:MERISTEM-OS.governance.action-policy-decision-point — Operational ActionPolicy decision point with per-action autonomy tiers, durable rate limits, maintenance windows, and blast-radius caps consulted before any autonomous mutating fleet action

Until now every autonomy gate in the platform was a binary env flag
(``KG_GOLDEN_AUTO_MERGE``, ``FLEET_RECONCILER`` …) — an action was either
fully autonomous or fully off. This module replaces that cliff with per-action
*tiers* for operational actions (restart/scale/deploy/playbook), the
operational sibling of the AHE-3.20 promotion-governance validator — which
has since adopted this decision point too: ``GovernedAutoMerger`` consults
the reserved ``merge_promotion`` kind before any proposal→active lifecycle
flip (see ``docs/architecture/fleet_autonomy.md``).

One call decides everything::

    decision = policies.for_engine(engine).decide(
        ActionRequest(kind="restart_service", target="caddy-mcp", source="reconciler")
    )

Decision pipeline (most-specific rule wins; KG rules beat file rules):

1. **rule match** — policies load from YAML (``ACTION_POLICY_PATH``,
   default = the embedded conservative ``DEFAULT_POLICY``)
   plus KG-stored ``governance_rule`` overrides (``scope='action_policy'``).
2. **tier** — ``auto`` | ``auto_notify`` | ``approval_required`` | ``forbidden``.
3. **maintenance window** — an auto tier outside the rule's UTC window is
   downgraded to queue-approval (a human can still push it through).
4. **rate limit** — more than ``max`` allowed executions for the same
   action+target inside ``window_s`` ⇒ deny (a looping remediation is broken;
   denying is safer than flooding the approval queue).
   An automatic rule can carry ``until``, an RFC 3339 time with an offset at most 30
   days ahead. After it the next matching rule or the default decides. An automatic
   rule that lifts the target cap applies only with such an end. A rule that asks for
   approval or forbids never ends by itself.
5. **blast radius** — more than ``max_targets`` distinct targets for the same
   action kind inside ``window_s`` ⇒ queue-approval (a wide change wave needs
   a human, not a refusal).

Every decision is audit-logged as an ``ActionDecision`` KG node; rate/blast
accounting reads those same nodes back, so the ledger is durable and shared
across processes. Queue-approval files an engine ``action.approval`` control lease
(:mod:`arbora.access.approval_leases`) that ``GET /api/fleet/approvals`` and
``approvals.list`` list and ``POST /api/fleet/approvals/grant`` and
``approvals.grant``/``deny`` decide; the fleet reconciler tick
executes granted entries through the durable action-outbox fence
(CONCEPT:MERISTEM-OS.config.desired-state-fleet-reconciler).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from itertools import chain
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from scion_sdk.privacy import sanitize_tool_response

from arbora.access.action_policy_limits import (
    cap_text,
    cap_widens,
    counts_targets,
    is_rate,
    read_cap,
    rule_end,
)
from arbora.access.action_rules import StoredRules, names_action, stored_rules
from arbora.access.assurance import verify_action
from arbora.access.policy_receipt import (
    POLICY_RECEIPT_SCHEMA,
    PolicyDisposition,
    PolicyReceipt,
    canonical_policy_value,
)
from arbora.access.shipped_publications import (
    BUILTIN_CONTENT_PACKS,
    PACK_IMPORT_KIND,
    is_shipped_publication,
    shipped_rule_fields,
    spends_blast_budget,
)
from arbora.access.shown_arguments import shown_arguments
from arbora.core.environment import read_env
from arbora.unique_records import create_record

logger = logging.getLogger(__name__)

#: Action-kind tokens that name an operation that is not cleanly reversible.
_IRREVERSIBLE_TOKENS: tuple[str, ...] = (
    "delete",
    "remove",
    "destroy",
    "drop",
    "purge",
    "wipe",
    "prune",
    "merge_promotion",
    "deploy",
    "rollback",
    "rotate",
    "decommission",
    "format",
)


def is_irreversible(action_kind: str) -> bool:
    """True when an action kind names a not-cleanly-reversible operation."""
    kind = (action_kind or "").lower()
    return any(tok in kind for tok in _IRREVERSIBLE_TOKENS)


class ActionApprovalPort(Protocol):
    """Files held actions for approval and reads which of them a person approved."""

    def file(self, action: Mapping[str, Any]) -> str: ...

    def granted(self, action: Mapping[str, Any], *, spend: bool) -> str | None: ...


@dataclass(frozen=True, slots=True)
class ActionPolicyPorts:
    """Readers the composition root binds; an unbound reader never widens scope.

    ``trust_ramp(engine, actor_id, kind)`` answers whether an earned trust
    record lifts an approval to an allow (the engine owns the record).
    ``notifier(message)`` delivers an operator notice. ``approvals`` files a held action
    and answers whether a person approved exactly it (``file``/``granted``); with none
    bound nothing is held for approval and no approval counts.
    """

    trust_ramp: Callable[[Any, str, str], bool] | None = None
    notifier: Callable[[str], None] | None = None
    approvals: ActionApprovalPort | None = None


# Tiers (what a rule allows) and decisions (what the gate answers).
TIER_AUTO = "auto"
TIER_AUTO_NOTIFY = "auto_notify"
TIER_APPROVAL = "approval_required"
TIER_FORBIDDEN = "forbidden"
_TIERS = frozenset({TIER_AUTO, TIER_AUTO_NOTIFY, TIER_APPROVAL, TIER_FORBIDDEN})
#: The tiers that run without a person; only their rules can end by themselves.
_UNATTENDED_TIERS = frozenset({TIER_AUTO, TIER_AUTO_NOTIFY})

DECISION_ALLOW = "allow"
DECISION_ALLOW_NOTIFY = "allow_notify"
DECISION_QUEUE = "queue_approval"
DECISION_DENY = "deny"
DECISION_UNAVAILABLE = "unavailable"

_ALLOWING = frozenset({DECISION_ALLOW, DECISION_ALLOW_NOTIFY})

# How many recent audit rows the durable rate/blast accounting scans.
_LEDGER_SCAN_LIMIT = 500
#: How much of the parameters an approver sees; the digest covers all of them.
_SHOWN_PARAMS = 2000

#: ``ActionDecision.denial`` codes of the rate/blast pre-checks.
DENIAL_RATE_LIMITED = "rate_limited"
DENIAL_LEDGER_UNREADABLE = "ledger_unreadable"
# The policy allowed the action but its ActionDecision audit row could not be
# written, so no receipt exists and the gate fails closed (ARBORA-FLEET-R015.5).
DENIAL_AUDIT_UNRECORDED = "audit_unrecorded"
REASON_AUDIT_UNRECORDED = (
    "policy allowed but the decision could not be recorded (audit write failed)"
)

#: The persisted label of every policy decision (also the rate/blast ledger).
ACTION_DECISION_LABEL = "ActionDecision"


@dataclass(frozen=True)
class LedgerUnreadable:
    """The decision ledger for one action kind cannot be read; budgets are unknown.

    ``reason`` names the cause (an engine read failure, or ``unlabeled`` rows
    that ``MATCH (d:ActionDecision)`` cannot see) so a fail-closed denial says
    what is wrong instead of claiming the budget is spent.
    """

    reason: str
    unlabeled: int = 0


def _budget_set(limit: Any, key: str) -> bool:
    """Whether a rate/blast mapping sets a positive budget under ``key``."""
    if not isinstance(limit, dict):
        return False
    try:
        return int(limit.get(key, 0)) > 0
    except (TypeError, ValueError):
        return False


# The conservative shipped policy (kept byte-for-byte in sync with
# ``deploy/action-policy.default.yml`` — tests assert the parity) so an
# installed wheel without the repo's ``deploy/`` tree gets identical behavior.
DEFAULT_POLICY: Mapping[str, Any] = MappingProxyType(
    {
        "version": 1,
        "defaults": {
            "tier": TIER_APPROVAL,
            "rate_limit": {"max": 3, "window_s": 3600},
            "blast_radius": {"max_targets": 3, "window_s": 3600},
        },
        "rules": [
            # No-op / diagnostic kinds run automatically; everything mutating
            # falls through to the approval_required default.
            {"kind": "diagnose", "target": "*", "tier": TIER_AUTO},
            {"kind": "observe", "target": "*", "tier": TIER_AUTO},
            {"kind": "notify", "target": "*", "tier": TIER_AUTO},
            # Outbound user messaging (CONCEPT:MERISTEM-ECO.messaging.messaging-reach-service-governed): governed but default-on —
            # auto+notify so reaching the user is auditable; operators may tighten a
            # ``message.send`` rule to approval_required for a stricter posture.
            {"kind": "message.send", "target": "*", "tier": TIER_AUTO_NOTIFY},
            # Reactions/emotes (CONCEPT:MERISTEM-ECO.reactions.one-emote-registry-governance) are cosmetic, low-risk output any
            # entrypoint may render — auto by default. Tighten to forbidden to disable
            # reactions for a principal/context, or scope by target (the channel/surface).
            {"kind": "reaction", "target": "*", "tier": TIER_AUTO},
            # Agent-to-agent bus traffic (CONCEPT:MERISTEM-ECO.bus.agentbus-federated-agent-agent): a message between sessions is
            # auto+notify so it's auditable but frictionless; a dispatch (CONCEPT:MERISTEM-ORCH.routing.resolve-body-single-canonical)
            # hands an objective to the fleet — also auto+notify, since the Loop's own mutating
            # steps re-enter this gate individually (same posture as run_playbook). Tighten a
            # ``bus.send``/``bus.dispatch`` rule to approval_required for a stricter posture.
            {"kind": "bus.send", "target": "*", "tier": TIER_AUTO_NOTIFY},
            {"kind": "bus.dispatch", "target": "*", "tier": TIER_AUTO_NOTIFY},
            # Durable WorkItem execution (agent_dispatch_worker.execute_work_item_turn):
            # the assignment itself was
            # already approved into its DAG at creation time (out of scope for
            # this gate) — auto+notify so the claim->execute->outcome fleet loop
            # runs unattended while every execution is audited via the
            # AgentPolicyDecision this same gate writes. Tighten to
            # approval_required for a stricter posture.
            {"kind": "work_item.execute", "target": "*", "tier": TIER_AUTO_NOTIFY},
            {"kind": "record_dry_run", "target": "*", "tier": TIER_AUTO},
            # Sandboxed developer-workspace actions (CONCEPT:MERISTEM-OS.scaling.bridge-developer-workspace-mutating) default to
            # auto: the workspace container/process IS the containment boundary.
            # Operators override any of these to approval_required to require human
            # sign-off on in-sandbox shell/file mutations.
            {"kind": "workspace.cmd", "target": "*", "tier": TIER_AUTO},
            {"kind": "workspace.write", "target": "*", "tier": TIER_AUTO},
            {"kind": "workspace.edit", "target": "*", "tier": TIER_AUTO},
            {"kind": "workspace.browse", "target": "*", "tier": TIER_AUTO},
            # GUI computer-use (CONCEPT:MERISTEM-OS.governance.action-policy-rule): driving a desktop in a gui-sandbox
            # container. The sandbox is the containment boundary (like the other
            # workspace.* actions), but a click/type is more notable than a file write
            # and per-click approval would make the agent loop unusable — so auto+notify:
            # the loop runs, every desktop mutation is audited. (Capture is read-only and
            # bypasses the gate.) Tighten to approval_required for human sign-off on input.
            {"kind": "workspace.computer_use", "target": "*", "tier": TIER_AUTO_NOTIFY},
            # Playbook *dispatch* is auto+notify: a playbook's mutating steps
            # re-enter this gate individually with their concrete kinds.
            {"kind": "run_playbook", "target": "*", "tier": TIER_AUTO_NOTIFY},
            {"kind": "restart_service", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "rollback_service", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "scale_service", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "deploy_service", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "redeploy_stack", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "merge_promotion", "target": "*", "tier": TIER_APPROVAL},
            # Arbora provisions its first-party content packs at deploy time
            # through the pack import authority (``BUILTIN_CONTENT_PACKS``).
            # Only those exact connector targets run unattended (audited); any
            # other connector-pack import falls through to the approval_required
            # default.
            *(
                {"kind": PACK_IMPORT_KIND, "target": target, "tier": TIER_AUTO_NOTIFY}
                for target in BUILTIN_CONTENT_PACKS
            ),
            # Insight Engine closed loop (CONCEPT:MERISTEM-KG.evolution.insight-engine-closed-loop,
            # workstream C4): a mined finding (:AssociationRule/:Anomaly/:PredictedEdge)
            # that cleared its confidence floor and the promotion-governance validator
            # still requires a human before it is promoted from a proposal Claim to a
            # verified one — SAFETY-CRITICAL, this tier must never silently become
            # auto/auto_notify (see
            # tests/unit/test_action_policy.py::test_promote_mined_claim_default_never_auto).
            {"kind": "promote_mined_claim", "target": "*", "tier": TIER_APPROVAL},
            # SkillOpt-native ReflACT skill evolution (CONCEPT:MERISTEM-AHE.optimization.skillopt-native-reflact):
            # a candidate :SkillVersion that beat its incumbent on the held-out
            # benchmark still requires a human before it flips proposal -> active —
            # SAFETY-CRITICAL, this tier must never silently become auto/auto_notify
            # (see tests/unit/knowledge_graph/test_skill_evolution.py::
            # test_winning_candidate_default_never_auto_promotes).
            {"kind": "promote_skill_version", "target": "*", "tier": TIER_APPROVAL},
            # Unified evolution matrix (CONCEPT:MERISTEM-AHE.harness.unified-promotion-gate):
            # the native eg-program optimizer's system-prompt and MCP tool-description
            # candidates now flow through the SAME promotion gate as promote_skill_version
            # instead of being gated only by the bare KG_AGENT_AUTO_APPLY boolean
            # (EvolveAgent.apply_edits, previously ungoverned) — SAFETY-CRITICAL, these
            # tiers must never silently become auto/auto_notify (see
            # tests/unit/harness/test_agent_hardening_loop.py::
            # test_apply_blocked_when_action_policy_denies_even_with_auto_apply_on).
            {"kind": "promote_prompt_version", "target": "*", "tier": TIER_APPROVAL},
            {
                "kind": "promote_tool_description_version",
                "target": "*",
                "tier": TIER_APPROVAL,
            },
            # Closed-loop agent mining (CONCEPT:MERISTEM-KG.evolution.insight-engine-closed-loop,
            # workstream C6): a mined repeated-failure tool-call pattern
            # (:SequentialPattern) that cleared its confidence floor and governance
            # still requires a human before ``trace_pattern_miner`` applies any
            # routing/prompt/tool change AND records the pattern's outcome via the
            # EXISTING ``OutcomeRouter`` — SAFETY-CRITICAL, this tier must never
            # silently become auto/auto_notify (see
            # tests/unit/knowledge_graph/test_trace_pattern_miner.py::
            # test_route_policy_update_default_never_auto).
            {"kind": "route_policy_update", "target": "*", "tier": TIER_APPROVAL},
            # Spec-level review/veto (CONCEPT:MERISTEM-OS.config.autonomous-spec-develop-off): a distilled :SpecProposal must
            # clear this gate before it becomes a develop Loop — the EARLY checkpoint
            # before any code is synthesized (merge_promotion is the LATE, publish-time
            # gate). Default approval_required so the 24/7 loop holds specs for Claude/
            # human review; relax this tier to auto-develop selected specs.
            {"kind": "spec_promotion", "target": "*", "tier": TIER_APPROVAL},
            # Secret-store mutations (CONCEPT:MERISTEM-OS.identity.encrypted-secret-store): writing or deleting a secret in
            # the engine-encrypted ``__secrets__`` store is sensitive — approval_required.
            # (Reads — secret.get / secret.list — are not gated, mirroring read posture.)
            {"kind": "secret.set", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "secret.delete", "target": "*", "tier": TIER_APPROVAL},
            # Live AgentConfig mutation through ``graph_config(action="set")``
            # (CONCEPT:MERISTEM-OS.config.two-surfaces-by-default). A tool that can change
            # production configuration reaches every subsystem at once — the eager
            # MCP always-load set, auth mode, backend selection — so it is
            # approval_required and stated explicitly rather than relying on the
            # unmatched-kind fallback. Reads (get/describe/diff/reload) are not
            # gated, mirroring the read posture of the other graph surfaces.
            {"kind": "config.set", "target": "*", "tier": TIER_APPROVAL},
            # Retained run-output review gate (CONCEPT:MERISTEM-ORCH.runvcs.retained-output-gate):
            # a completed run's world delta is HELD as a proposal and materialized only on
            # accept. ``run.select`` (materialize the held fs/KG delta into the real world) is
            # the review itself — approval_required. ``run.discard`` (drop the proposal, world
            # untouched) is always safe — auto.
            {"kind": "run.select", "target": "*", "tier": TIER_APPROVAL},
            {"kind": "run.discard", "target": "*", "tier": TIER_AUTO},
            # Workload-aware data-placement mining (X-5, CONCEPT:MERISTEM-KG.evolution.placement-mining-canary-loop):
            # a mined co-occurrence/hot-access finding (:PlacementProposal — shard_split/
            # replica/cache_prewarm/materialized_join/embedding_refresh/index_change)
            # that cleared its confidence floor and the promotion-governance validator
            # still requires a human before ``placement_mining`` even ENTERS the measured
            # canary (small-scope apply → measure → promote/rollback) — SAFETY-CRITICAL,
            # this tier must never silently become auto/auto_notify (see
            # tests/unit/knowledge_graph/test_placement_mining.py::
            # test_apply_placement_change_default_never_auto).
            {"kind": "apply_placement_change", "target": "*", "tier": TIER_APPROVAL},
            # Ontology evolution as a governed proposal (CONCEPT:MERISTEM-KG.ontology.evolution-governed-loop,
            # program item 7.5): an ``:OntologyProposal`` that parsed, passed OWL-RL/SHACL
            # validation, and shadow-replayed its competency queries clean still requires
            # a human/policy decision before `ontology_evolution.promote_ontology_proposal`
            # flips it from a shadow-graph candidate to the tenant's ACTIVE ontology —
            # SAFETY-CRITICAL, this tier must never silently become auto/auto_notify (see
            # tests/unit/knowledge_graph/ontology/test_evolution.py::
            # test_promote_ontology_proposal_default_never_auto). Preserves the
            # pre-existing CONCEPT:MERISTEM-KG.ontology.do-not-auto-merge guarantee: nothing
            # auto-merges into the canonical ontology.
            {
                "kind": "ontology_proposal_promotion",
                "target": "*",
                "tier": TIER_APPROVAL,
            },
        ],
    }
)


def _now() -> float:
    return time.time()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@dataclass
class ActionRequest:
    """One proposed autonomous operational action, pre-decision."""

    kind: str
    target: str
    params: dict[str, Any] = field(default_factory=dict)
    source: str = "manual"  # reconciler | playbook | deploy_watch | manual | ...
    reason: str = ""
    actor_id: str = ""  # CONCEPT:MERISTEM-OS.governance.autonomy-change-proposer — who proposes it (for the autonomy ramp)

    def summary(self) -> str:
        return f"{self.kind}({self.target})" + (
            f" — {self.reason}" if self.reason else ""
        )

    def digest(self) -> str:
        """Stable identity of the exact intent considered by policy."""
        payload = {
            "actor_id": self.actor_id,
            "kind": self.kind,
            "params": canonical_policy_value(self.params),
            "reason": self.reason,
            "source": self.source,
            "target": self.target,
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


@dataclass
class ActionRule:
    """One policy rule: who may do what, how fast, how wide, and when."""

    kind: str = "*"
    target: str = "*"
    tier: str = TIER_APPROVAL
    rate_limit: dict[str, Any] | None = None  # {max, window_s}
    blast_radius: dict[str, Any] | None = None  # {max_targets, window_s}
    maintenance_window: str | None = None  # "HH:MM-HH:MM" UTC
    until: float | None = None  # the rule ends at this time (seconds)
    unattended: bool = False  # written to run without a person
    origin: str = "file"  # file | kg
    priority: int = 0

    def matches(self, request: ActionRequest) -> bool:
        return self._is_current() and self._names(request)

    def _names(self, request: ActionRequest) -> bool:
        return names_action(self.kind, self.target, request.kind, request.target)

    def _is_current(self) -> bool:
        return self.until is None or _now() < self.until


@dataclass
class ActionDecision:
    """The gate's answer, mirrored into the ``ActionDecision`` audit node."""

    decision: str
    tier: str
    request: ActionRequest
    reason: str = ""
    rule_origin: str = "default"
    approval_id: str | None = None
    audit_id: str | None = None
    receipt: PolicyReceipt | None = None
    # CONCEPT:MERISTEM-OS.governance.assurance-state-machine-verifier — which invariant the
    # pre-execution verifier failed ("role" | "schema" | "precondition" | "reference"),
    # empty when the verifier passed (or was never reached, e.g. an earlier fail-closed
    # error). ``verify_ms`` is the verifier's own measured latency for observability.
    invariant: str = ""
    verify_ms: float = 0.0
    # Why the safety pre-checks denied: ``DENIAL_RATE_LIMITED`` (the budget is
    # spent), ``DENIAL_AUDIT_UNRECORDED`` (allowed, but the audit row failed) or
    # ``DENIAL_LEDGER_UNREADABLE`` (the budget cannot be read, so the
    # gate fails closed). Empty for every other outcome.
    denial: str = ""
    # With ``DENIAL_RATE_LIMITED``: the budget (max runs per window) and the
    # seconds until the next run is allowed (ARBORA-DEPLOY-R019.3).
    rate_max: int = 0
    rate_window_s: float = 0.0
    retry_after_s: float = 0.0

    @property
    def allowed(self) -> bool:
        """Whether this decision carries effect-authorizing evidence."""
        return bool(getattr(self.receipt, "authorizes_effect", False))

    @property
    def disposition(self) -> PolicyDisposition:
        """Lossless closed mapping from the internal policy decision."""
        if self.decision == DECISION_UNAVAILABLE:
            return PolicyDisposition.UNAVAILABLE
        if self.decision == DECISION_QUEUE:
            return (
                PolicyDisposition.HOLD
                if self.approval_id
                else PolicyDisposition.UNAVAILABLE
            )
        if self.decision in _ALLOWING:
            return PolicyDisposition.APPROVE
        return PolicyDisposition.DENY


def action_decision_record(decision: ActionDecision) -> dict[str, Any]:
    """The properties of one ``ActionDecision`` ledger row: its only writer.

    :meth:`ActionPolicy._audit` writes exactly this through
    :func:`arbora.unique_records.create_record`, which adds the label. The
    persisted-shape gate (``tests/test_persisted_shapes.py``) fingerprints it,
    so a field change here needs a data migration in the same change.
    """
    req = decision.request
    return {
        "kind": req.kind,
        "target": req.target,
        "params_json": _shown_params(req)[:_SHOWN_PARAMS],
        "source": req.source,
        "tier": decision.tier,
        "decision": decision.decision,
        "reason": decision.reason[:500],
        "rule_origin": decision.rule_origin,
        "approval_id": decision.approval_id or "",
        "request_digest": req.digest(),
        "receipt_schema": POLICY_RECEIPT_SCHEMA,
        "decided_at": _now_iso(),
        "decided_unix": _now(),
    }


def _count(rows: Any) -> int:
    """The ``n`` of a single-row ``RETURN count(..) AS n`` read (0 when absent)."""
    for row in rows or []:
        if isinstance(row, dict):
            try:
                return int(row.get("n") or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def _policy_receipt(decision: ActionDecision) -> PolicyReceipt | None:
    """Bind one immutable receipt to the exact request audited for ``decision``."""
    if not decision.audit_id:
        return None
    try:
        return PolicyReceipt(
            receipt_id=decision.audit_id,
            request_digest=decision.request.digest(),
            disposition=decision.disposition,
            policy_origin=decision.rule_origin,
            approval_id=decision.approval_id,
        )
    except (TypeError, ValueError):
        return None


_MINUTES_OF_A_DAY = 24 * 60


def _minutes(text: str) -> int:
    """``"HH:MM"`` as minutes of the day."""
    hours, minutes = (list(map(int, text.strip().split(":"))) + [0])[:2]
    found = hours * 60 + minutes
    if not 0 <= found <= _MINUTES_OF_A_DAY:
        raise ValueError("no time of day")
    return found


def _parse_window(window: str) -> tuple[int, int] | None:
    """Parse ``"HH:MM-HH:MM"`` into start/end minutes-of-day (UTC)."""
    try:
        start_s, end_s = str(window).split("-", 1)
        return _minutes(start_s), _minutes(end_s)
    except (ValueError, AttributeError):
        logger.warning("action_policy: unparsable maintenance_window %r", window)
        return None


def in_maintenance_window(window: str | None, now: float | None = None) -> bool:
    """True when ``now`` (UTC) falls inside the ``HH:MM-HH:MM`` window.

    No window configured ⇒ always inside (no time restriction). Windows that
    wrap midnight (``22:00-04:00``) are supported.
    """
    if not window:
        return True
    parsed = _parse_window(window)
    if parsed is None:
        return True  # fail open on config typo — the tier still gates
    start, end = parsed
    t = time.gmtime(now if now is not None else _now())
    minute = t.tm_hour * 60 + t.tm_min
    if start <= end:
        return start <= minute < end
    return minute >= start or minute < end


def _readable_end(raw: dict[str, Any], tier: str) -> tuple[float | None, str, bool]:
    """The end and tier of a rule, and whether it was written to run without a person.

    An automatic rule with a refused end asks for approval. When it also widens the
    target cap it does not apply at all, and the next rule or the default decides.
    A rule that restricts keeps its tier and never ends.
    """
    unattended = tier in _UNATTENDED_TIERS
    try:
        end = rule_end(raw.get("until"), unattended=unattended, now=_now())
        return end, tier, unattended
    except ValueError as exc:
        logger.warning("action_policy: %s", exc)
        return None, TIER_APPROVAL if unattended else tier, unattended


def _applies(
    rule: ActionRule, request: ActionRequest, defaults: Mapping[str, Any]
) -> bool:
    """A wider cap needs an end; without one the next rule or the default decides."""
    if not rule.matches(request):
        return False
    if _widens_without_end(rule, defaults):
        logger.warning(
            "action_policy: the rule %s %s widens the target cap without an end and "
            "does not apply",
            rule.kind,
            rule.target,
        )
        return False
    return True


def _widens_without_end(rule: ActionRule, defaults: Mapping[str, Any]) -> bool:
    """Whether ``rule`` lifts the default target cap and names no readable end."""
    if rule.until is not None or not rule.unattended or not rule.blast_radius:
        return False
    return cap_widens(rule.blast_radius, defaults.get("blast_radius"))


def _coerce_rule(raw: dict[str, Any], origin: str) -> ActionRule | None:
    if not isinstance(raw, dict):
        return None
    tier = str(raw.get("tier") or TIER_APPROVAL)
    if tier not in _TIERS:
        logger.warning("action_policy: unknown tier %r — treating as approval", tier)
        tier = TIER_APPROVAL
    until, tier, unattended = _readable_end(raw, tier)
    return ActionRule(
        kind=str(raw.get("kind") or "*"),
        target=str(raw.get("target") or "*"),
        tier=tier,
        rate_limit=raw.get("rate_limit")
        if isinstance(raw.get("rate_limit"), dict)
        else None,
        blast_radius=raw.get("blast_radius")
        if isinstance(raw.get("blast_radius"), dict)
        else None,
        maintenance_window=raw.get("maintenance_window"),
        until=until,
        unattended=unattended,
        origin=origin,
        priority=int(raw.get("priority") or 0),
    )


#: What limits a rule, and whether a value of it has an effect at all.
_APPLIES: Mapping[str, Callable[[Any], bool]] = MappingProxyType(
    {
        "maintenance_window": lambda value: _parse_window(value) is not None,
        "rate_limit": is_rate,
        "blast_radius": lambda value: read_cap(value) is not None,
    }
)


def _require_applicable(raw: Mapping[str, Any]) -> None:
    for name in ("rate_limit", "blast_radius"):
        if not isinstance(raw.get(name), dict | None):
            raise ValueError(f"{name} is no limit")
    for name, applies in _APPLIES.items():
        if raw.get(name) and not applies(raw[name]):
            raise ValueError(f"{name} can not be applied")


def coerce_stored_rule(raw: Mapping[str, Any]) -> ActionRule:
    """The stored rule in ``raw``; a value that would be ignored makes it damaged.

    Raises:
        TypeError, ValueError: the rule is damaged.
    """
    for name in ("kind", "target"):
        if name in raw and not (isinstance(raw[name], str) and raw[name].strip()):
            raise ValueError(f"{name} is no name")
    _require_applicable(raw)
    if raw.get("tier") and raw["tier"] not in _TIERS:
        raise ValueError("the tier is unknown")
    rule = _coerce_rule(dict(raw), origin="kg")
    if rule is None:
        raise ValueError("no rule")
    return rule


def resolve_policy_path(explicit: str | None = None) -> Path | None:
    """Resolve the policy YAML: the explicit path, else ``None`` (the embedded default)."""
    return Path(explicit) if explicit else None


def _shown_params(request: ActionRequest) -> str:
    """The parameters as text for a record or a person: names kept, secrets masked."""
    return json.dumps(shown_arguments(request.params), default=str)


def _action_of(request: ActionRequest) -> dict[str, Any]:
    """The content of ``request`` that its approval has to repeat."""
    params = _shown_params(request)
    return {
        "kind": request.kind,
        "target": request.target,
        "request_digest": request.digest(),
        "actor_id": request.actor_id,
        "params_json": params[:_SHOWN_PARAMS],
        "params_shortened": len(params) > _SHOWN_PARAMS,
        "source": request.source,
    }


_FILE_UNREADABLE = (
    "The action rules of this deployment cannot be read, so this action waits. Correct "
    "the file that ACTION_POLICY_PATH names."
)


class ActionHeld(Exception):
    """An action waits because a rule that may cover it cannot be read."""


def _require_readable(stored: StoredRules, request: ActionRequest) -> None:
    held = stored.held(request.kind, request.target)
    if held:
        raise ActionHeld(held)


class ActionPolicy:
    """Single policy decision point for autonomous operational actions.

    Stateless apart from a mtime-cached parse of the policy file; all
    accounting (rate limits, blast radius) reads the durable ``ActionDecision``
    audit ledger in the KG, so N processes share one budget.
    """

    def __init__(
        self,
        engine: Any = None,
        policy_path: str | Path | None = None,
        *,
        ports: ActionPolicyPorts | None = None,
    ):
        self.engine = engine
        self._ports = ports if ports is not None else ActionPolicyPorts()
        if policy_path is None:
            policy_path = str(read_env("ACTION_POLICY_PATH") or "") or None
        self.policy_path = resolve_policy_path(
            str(policy_path) if policy_path else None
        )
        self._file_cache: tuple[float, Mapping[str, Any]] | None = None
        # CONCEPT:MERISTEM-OS.safety.irreversibility-aversion — irreversibility aversion (opt-in; default off so the
        # shipped behavior is unchanged). When on, an irreversible action that the
        # tier would auto-execute is downgraded to a human approval.
        self._irreversibility_aversion = bool(
            read_env("ACTION_IRREVERSIBILITY_AVERSION")
        )

    def qualified_source_revision(self) -> str:
        """Read explicit source evidence; this revision grants no action."""
        from arbora.access.action_policy_source import qualified_policy_source

        return qualified_policy_source(self).revision

    async def qualified_source_revision_async(self) -> str:
        """Capture source evidence without switching the native client loop."""
        from arbora.access.action_policy_source import qualified_policy_source_async

        return (await qualified_policy_source_async(self)).revision

    # ── policy loading ──────────────────────────────────────────────

    def _load_file_policy(self) -> Mapping[str, Any]:
        """The rule file of the deployment, or the shipped default without a readable one."""
        return self._read_file_policy() or DEFAULT_POLICY

    def _read_file_policy(self) -> Mapping[str, Any] | None:
        """Parse the policy YAML, mtime-cached; None when the named file cannot be read."""
        path = self.policy_path
        if path is None:
            return DEFAULT_POLICY
        import yaml

        try:
            mtime = path.stat().st_mtime
            if self._file_cache and self._file_cache[0] == mtime:
                return self._file_cache[1]
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
                raise ValueError("the file has no list of rules")
            self._file_cache = (mtime, data)
            return data
        except (OSError, ValueError, yaml.YAMLError):
            logger.warning("the action rule file cannot be read", exc_info=True)
            return None

    def option(self, name: str, default: Any = None) -> Any:
        """Read one entry from the policy file's optional ``options:`` mapping.

        Deployment-tunable behavior knobs that are policy (not config) —
        e.g. ``watch_scale_down: true`` makes the autoscaler schedule an
        OS-5.27 health watch after scale-DOWN actions too (CONCEPT:MERISTEM-OS.scaling.reactive-replica-autoscaling).
        Missing file/section/key ⇒ ``default``.
        """
        options = self._load_file_policy().get("options")
        if not isinstance(options, dict):
            return default
        return options.get(name, default)

    def stored_rules(self) -> StoredRules:
        """The rules that the engine stores: ``governance_rule`` nodes with the scope
        ``action_policy``. Every decision reads them through this one method."""
        return stored_rules(self.engine)

    def _rule_inputs(self, source: Any) -> tuple[Mapping[str, Any], StoredRules]:
        """Select live policy inputs or the already captured qualified snapshot."""
        if source is None:
            return self._live_inputs()
        document, rules = source.inputs()
        return document, StoredRules(rules=tuple(rules))

    def _live_inputs(self) -> tuple[Mapping[str, Any], StoredRules]:
        document = self._read_file_policy()
        if document is None:
            raise ActionHeld(_FILE_UNREADABLE)
        return document, self.stored_rules()

    def _match(
        self, request: ActionRequest, *, source: Any = None
    ) -> tuple[ActionRule, dict[str, Any]]:
        """First matching rule — KG overrides first, then file order — plus defaults.

        Raises:
            ActionHeld: a rule that may cover the action cannot be read.
        """
        data, stored = self._rule_inputs(source)
        _require_readable(stored, request)
        raw_defaults = data.get("defaults")
        defaults: dict[str, Any] = (
            raw_defaults if isinstance(raw_defaults, dict) else {}
        )
        file_rules = (
            _coerce_rule(raw, origin="file") for raw in data.get("rules") or []
        )
        for rule in chain(stored.rules, file_rules):
            if rule is not None and _applies(rule, request, defaults):
                return rule, defaults
        if is_shipped_publication(request):
            return (
                ActionRule(
                    kind=request.kind, target=request.target, **shipped_rule_fields()
                ),
                defaults,
            )
        tier = str(defaults.get("tier") or TIER_APPROVAL)
        return ActionRule(
            tier=tier if tier in _TIERS else TIER_APPROVAL, origin="default"
        ), defaults

    # ── durable accounting (reads the ActionDecision ledger) ────────

    def _recent_decisions(self, kind: str) -> list[dict[str, Any]] | LedgerUnreadable:
        """Recent ``ActionDecision`` rows for ``kind``, or :class:`LedgerUnreadable`.

        D-DST-6: an unreadable ledger is distinct from a genuinely empty one
        (``[]``) -- callers MUST fail CLOSED on it, never treat it as unused
        budget. Two causes are told apart: the engine read failed, or rows of
        this kind carry ``type`` without the ``node_type`` label and so are
        invisible to the labelled read (ARBORA-FLEET-R015). The startup data
        migration (:mod:`arbora.data_migrations`) labels such rows in place.
        """
        if self.engine is None:
            return []
        try:
            legacy = self.engine.query_cypher(
                "MATCH (d {type: 'ActionDecision', kind: $kind}) "
                "WHERE d.node_type IS NULL RETURN count(d) AS n",
                {"kind": kind},
            )
            unlabeled = _count(legacy)
            if unlabeled:
                return LedgerUnreadable(
                    reason=(
                        f"ledger unreadable: {unlabeled} rows lack label "
                        f"{ACTION_DECISION_LABEL} (kind {kind})"
                    ),
                    unlabeled=unlabeled,
                )
            rows = self.engine.query_cypher(
                "MATCH (d:ActionDecision {kind: $kind}) "
                "RETURN d.id AS id, d.target AS target, d.decision AS decision, "
                f"d.decided_unix AS ts LIMIT {_LEDGER_SCAN_LIMIT}",
                {"kind": kind},
            )
        except Exception as e:  # ledger read failed; callers must fail CLOSED on None, never treat it as an empty (=clear) ledger
            logger.warning(
                "action_policy: ledger scan failed, failing closed", exc_info=True
            )
            return LedgerUnreadable(
                reason=f"ledger unreadable: read failed ({type(e).__name__})"
            )
        return [r for r in rows or [] if isinstance(r, dict)]

    def _rate_exceeded(
        self,
        request: ActionRequest,
        limit: dict[str, Any],
        recent: list[dict[str, Any]] | LedgerUnreadable | None = None,
    ) -> bool:
        """True when (kind, target) already used its allowed budget in the window."""
        try:
            max_n = int(limit.get("max", 0))
            window_s = float(limit.get("window_s", 3600))
        except (TypeError, ValueError):
            return False
        if max_n <= 0:
            return False
        if recent is None:
            recent = self._recent_decisions(request.kind)
        if isinstance(recent, LedgerUnreadable):
            return True  # ledger unreadable -- fail closed
        since = _now() - window_s
        n = sum(
            1
            for d in recent
            if d.get("target") == request.target
            and d.get("decision") in _ALLOWING
            and float(d.get("ts") or 0) >= since
        )
        return n >= max_n

    def _rate_retry_after(
        self,
        request: ActionRequest,
        limit: dict[str, Any],
        recent: list[dict[str, Any]] | LedgerUnreadable,
    ) -> float:
        """Seconds until the oldest counted run leaves the window (0 when none)."""
        if isinstance(recent, LedgerUnreadable):
            return 0.0
        window_s = float(limit.get("window_s", 3600))
        now = _now()
        stamps = sorted(
            float(d.get("ts") or 0)
            for d in recent
            if d.get("target") == request.target
            and d.get("decision") in _ALLOWING
            and float(d.get("ts") or 0) >= now - window_s
        )
        max_n = int(limit.get("max", 0))
        if max_n <= 0 or len(stamps) < max_n:
            return 0.0
        # The run that frees a slot is the one that is max_n from the newest.
        return max(0.0, stamps[len(stamps) - max_n] + window_s - now)

    def _blast_exceeded(
        self,
        request: ActionRequest,
        cap: dict[str, Any],
        recent: list[dict[str, Any]] | LedgerUnreadable | None = None,
    ) -> bool:
        """True when allowing this target widens the kind's window beyond the cap.

        A cap that cannot be read admits nothing. Built-in content-pack imports neither
        count toward the cap nor meet it.
        """
        if not spends_blast_budget(request.kind, request.target):
            return False
        read = read_cap(cap)
        if read is None:
            return True
        max_targets, window_s = read
        if math.isinf(max_targets):
            return False
        if recent is None:
            recent = self._recent_decisions(request.kind)
        if isinstance(recent, LedgerUnreadable):
            return True  # ledger unreadable -- fail closed
        since = _now() - window_s
        targets = {
            d.get("target")
            for d in recent
            if d.get("decision") in _ALLOWING
            and float(d.get("ts") or 0) >= since
            and spends_blast_budget(request.kind, d.get("target"))
        }
        targets.add(request.target)
        return len(targets) > max_targets

    # ── assurance verifier (CONCEPT:MERISTEM-OS.governance.assurance-state-machine-verifier) ──

    def _verify(self, request: ActionRequest, *, source: Any = None):
        """Run the deterministic invariant verifier for ``request``.

        The reference-existence check (invariant 4) is best-effort: it only
        activates when the shipped policy's ``options:`` section declares
        ``known_tools``/``known_targets`` registries (empty/absent ⇒ skipped,
        never a false deny — CONCEPT:MERISTEM-OS.governance.fail-closed-claim-check).
        """
        if source is None:
            known_tools = self.option("known_tools")
            known_targets = self.option("known_targets")
        else:
            document, _rules = source.inputs()
            options = document.get("options") or {}
            known_tools = options.get("known_tools")
            known_targets = options.get("known_targets")
        return verify_action(
            request,
            known_tools=frozenset(known_tools) if known_tools else None,
            known_targets=frozenset(known_targets) if known_targets else None,
        )

    def evaluate(self, request: ActionRequest) -> ActionDecision:
        """Side-effect-free verdict: the assurance verifier + rule tier, no audit/approval writes.

        This is what backs the ``verify_action`` MCP/REST surface (a caller
        self-checking a routing payload before proposing it for real) — unlike
        :meth:`decide`, it writes no ``ActionDecision`` node and files no approval
        and applies no rate-limit/blast-radius accounting (those are stateful
        side effects, not a payload's structural validity). Never raises —
        fails CLOSED like every other entry point here.
        """
        try:
            verify = self._verify(request)
            if not verify.ok:
                return ActionDecision(
                    decision=DECISION_DENY,
                    tier=TIER_FORBIDDEN,
                    request=request,
                    reason=f"assurance gate ({verify.invariant}): {verify.reason}",
                    rule_origin="assurance",
                    invariant=verify.invariant,
                    verify_ms=verify.latency_ms,
                )
            rule, _defaults = self._match(request)
            tier = rule.tier
            if tier == TIER_APPROVAL and self._graduates(request):
                tier = TIER_AUTO_NOTIFY
            decision = (
                DECISION_ALLOW_NOTIFY
                if tier == TIER_AUTO_NOTIFY
                else DECISION_QUEUE
                if tier == TIER_APPROVAL
                else DECISION_DENY
                if tier == TIER_FORBIDDEN
                else DECISION_ALLOW
            )
            return ActionDecision(
                decision=decision,
                tier=tier,
                request=request,
                reason=f"tier {tier}",
                rule_origin=rule.origin,
                verify_ms=verify.latency_ms,
            )
        except Exception as e:  # evaluate fails CLOSED
            logger.warning(
                "action_policy: evaluate error for %s",
                request.summary(),
                exc_info=True,
            )
            return ActionDecision(
                decision=DECISION_UNAVAILABLE,
                tier=TIER_FORBIDDEN,
                request=request,
                reason=f"policy unavailable (fail closed): {e}",
                rule_origin="unavailable",
            )

    # ── the decision ────────────────────────────────────────────────

    def _graduates(self, request: ActionRequest) -> bool:
        """Whether the autonomy ramp lifts this ask→allow (CONCEPT:MERISTEM-OS.governance.autonomy-change-proposer).

        Requires (1) an actor, (2) the action kind on the policy's ``ramp_eligible``
        allowlist (empty by default → never graduates), and (3) an earned trust
        record. All best-effort; any failure leaves the tier unchanged."""
        if not request.actor_id:
            return False
        try:
            import fnmatch

            policy = self._load_file_policy()
            eligible = policy.get("ramp_eligible") or []
            if not any(fnmatch.fnmatch(request.kind, pat) for pat in eligible):
                return False
            reader = self._ports.trust_ramp
            if reader is None:
                return False
            return bool(reader(self.engine, request.actor_id, request.kind))
        except Exception:
            logging.getLogger(__name__).debug(
                "ramp never widens scope on error", exc_info=True
            )
            return False

    def classify(self, request: ActionRequest) -> str:
        """Return the policy *tier* for ``request`` with NO side effects.

        Unlike :meth:`decide`, this writes no ``ActionDecision`` audit node and
        files no approval — it only resolves the matching rule (file +
        KG ``governance_rule`` overrides) and returns its tier
        (``auto`` | ``auto_notify`` | ``approval_required`` | ``forbidden``).

        For surfaces that need the governed *verdict* per call without the
        durable fleet-accounting side effects — e.g. the Claude Code PreToolUse
        gate (CONCEPT:MERISTEM-OS.deployment.dynamic-two-fail-closed), which would otherwise spam the KG with an audit
        node for every IDE tool call. Never raises — fails CLOSED to
        ``forbidden`` on any internal error.

        CONCEPT:MERISTEM-OS.governance.assurance-state-machine-verifier — the deterministic
        invariant verifier runs FIRST: a payload that fails role/schema/precondition/
        reference checks classifies as ``forbidden`` regardless of the matched rule's
        tier, so the PreToolUse gate (and any other ``classify()`` caller) blocks it
        before the rule-based tier is even consulted.
        """
        try:
            verify = self._verify(request)
            if not verify.ok:
                return TIER_FORBIDDEN
            rule, _defaults = self._match(request)
            tier = rule.tier
            # CONCEPT:MERISTEM-OS.governance.autonomy-change-proposer — earned-autonomy ramp: an allowlisted action kind the
            # actor has performed verifiably correctly enough times graduates one rung
            # (ask → auto_notify). Safe by default: the allowlist is empty unless an
            # operator opts a kind in, and forbidden is never graduated.
            if tier == TIER_APPROVAL and self._graduates(request):
                return TIER_AUTO_NOTIFY
            return tier
        except Exception:  # classification fails CLOSED
            logger.warning(
                "action_policy: classify error for %s",
                request.summary(),
                exc_info=True,
            )
            return TIER_FORBIDDEN

    def decide(self, request: ActionRequest) -> ActionDecision:
        """Decide one action: allow / allow+notify / queue-approval / deny.

        Never raises — an internal error denies (fail closed) with the error
        recorded as the reason.
        """
        try:
            decision = self._decide_inner(request)
        except Exception as e:  # the gate fails CLOSED
            logger.warning(
                "action_policy: decision error for %s",
                request.summary(),
                exc_info=True,
            )
            decision = ActionDecision(
                decision=DECISION_UNAVAILABLE,
                tier=TIER_FORBIDDEN,
                request=request,
                reason=f"policy unavailable (fail closed): {e}",
                rule_origin="unavailable",
            )
        return self._finish_decision(decision)

    def decide_qualified(
        self, request: ActionRequest, *, expected_revision: str
    ) -> ActionDecision:
        """Evaluate one explicit source snapshot through the shared evaluator.

        The exact request must bind its source revision. Source evidence is
        rechecked after evaluation and audit, never inferred from shipped
        defaults. The browser owner must still recheck after its own awaits.
        """
        from arbora.access.action_policy_source import qualified_policy_source

        try:
            digest = request.digest()
            captured = replace(request, params=canonical_policy_value(request.params))
            source = qualified_policy_source(self)
            if (
                source.revision != expected_revision
                or request.params.get("policy_source_revision") != expected_revision
            ):
                raise RuntimeError("Policy source revision changed")
            self._check_qualified_request(request, captured, digest)
            decision = self._decide_inner(captured, source=source)
            self._check_qualified_request(request, captured, digest)
            if self.qualified_source_revision() != expected_revision:
                raise RuntimeError("Policy source changed during evaluation")
            decision = self._finish_decision(decision)
            if self.qualified_source_revision() != expected_revision:
                raise RuntimeError("Policy source changed during audit")
            self._check_qualified_request(request, captured, digest)
            return decision
        except Exception:
            logging.getLogger(__name__).debug(
                "qualified source absence never widens authority", exc_info=True
            )
            return self._bind_decision_receipt(
                ActionDecision(
                    decision=DECISION_UNAVAILABLE,
                    tier=TIER_FORBIDDEN,
                    request=request,
                    reason="qualified policy source unavailable or changed",
                    rule_origin="unavailable",
                )
            )

    @staticmethod
    def _check_qualified_request(
        request: ActionRequest, captured: ActionRequest, digest: str
    ) -> None:
        if request.digest() != digest or captured.digest() != digest:
            raise RuntimeError("Qualified action request changed")

    def _finish_decision(self, decision: ActionDecision) -> ActionDecision:
        request = decision.request
        decision = self._bind_decision_receipt(decision)
        if decision.decision == DECISION_ALLOW_NOTIFY:
            self._notify(
                f"[fleet-autonomy] executing {request.summary()} "
                f"(source={request.source}, tier={decision.tier})"
            )
        return decision

    def _bind_decision_receipt(self, decision: ActionDecision) -> ActionDecision:
        decision.audit_id = self._audit(decision)
        decision.receipt = _policy_receipt(decision)
        if decision.disposition is not PolicyDisposition.APPROVE or decision.receipt:
            return decision
        # An allowed decision whose audit write failed is refused with that
        # cause, never with a policy-deny reason: the policy allowed it.
        unrecorded = self.engine is not None and decision.audit_id is None
        unavailable = ActionDecision(
            decision=DECISION_UNAVAILABLE,
            tier=TIER_FORBIDDEN,
            request=decision.request,
            reason=(
                REASON_AUDIT_UNRECORDED
                if unrecorded
                else "policy receipt unavailable (fail closed)"
            ),
            rule_origin="unavailable",
            denial=DENIAL_AUDIT_UNRECORDED if unrecorded else "",
        )
        unavailable.audit_id = self._audit(unavailable)
        unavailable.receipt = _policy_receipt(unavailable)
        return unavailable

    def _hold(self, base: ActionDecision, reason: str) -> ActionDecision:
        base.decision = DECISION_QUEUE
        base.reason = reason
        base.approval_id = self.queue_approval(base.request, reason=reason)
        if base.approval_id:
            return base
        base.decision = DECISION_UNAVAILABLE
        base.reason = self._unfiled_reason()
        base.rule_origin = "unavailable"
        return base

    def _tier_decision(
        self, request: ActionRequest, rule: ActionRule, base: ActionDecision
    ) -> ActionDecision | None:
        if rule.tier == TIER_FORBIDDEN:
            base.reason = "forbidden by policy"
            return base
        granted_id = self._granted_approval_id(request, spend=True)
        if granted_id:
            base.decision = DECISION_ALLOW
            base.reason = "matching durable approval granted"
            base.approval_id = granted_id
            return base
        if rule.tier == TIER_APPROVAL:
            return self._hold(base, "tier requires human approval")
        return None

    def _verify_selected_source(self, request: ActionRequest, source: Any):
        """Preserve the legacy verifier call unless a snapshot was selected."""
        if source is None:
            return self._verify(request)
        return self._verify(request, source=source)

    def _selected_irreversibility_aversion(self, source: Any) -> bool:
        """Read the selected setting only when evaluation reaches this guard."""
        if source is None:
            return self._irreversibility_aversion
        return source.irreversibility_aversion

    def _decide_inner(
        self, request: ActionRequest, *, source: Any = None
    ) -> ActionDecision:
        # CONCEPT:MERISTEM-OS.governance.assurance-state-machine-verifier — the deterministic
        # invariant verifier runs BEFORE the rule/tier pipeline: a payload that fails
        # role/schema/precondition/reference checks is denied outright (fail-closed),
        # regardless of what tier its kind/target would otherwise match. This is the
        # enforced half of the gate — the caller's action genuinely does not execute.
        verify = self._verify_selected_source(request, source)
        if not verify.ok:
            return ActionDecision(
                decision=DECISION_DENY,
                tier=TIER_FORBIDDEN,
                request=request,
                reason=f"assurance gate ({verify.invariant}): {verify.reason}",
                rule_origin="assurance",
                invariant=verify.invariant,
                verify_ms=verify.latency_ms,
            )

        rule, defaults = self._match(request, source=source)
        base = ActionDecision(
            decision=DECISION_DENY,
            tier=rule.tier,
            request=request,
            rule_origin=rule.origin,
            verify_ms=verify.latency_ms,
        )

        tier_decision = self._tier_decision(request, rule, base)
        if tier_decision is not None:
            return tier_decision

        # auto / auto_notify — run the safety pre-checks over one ledger read.
        rate = rule.rate_limit or defaults.get("rate_limit") or {}
        blast = rule.blast_radius or defaults.get("blast_radius") or {}
        if is_shipped_publication(request):
            # Arbora's own digest-bound, idempotent start-up publication spends no
            # budget, whichever rule decided it (an operator rule names only its tier).
            rate, blast = {}, {}
        recent: list[dict[str, Any]] | LedgerUnreadable = []
        if _budget_set(rate, "max") or counts_targets(blast):
            recent = self._recent_decisions(request.kind)
        if isinstance(recent, LedgerUnreadable):
            # Fail closed, and say why: an unreadable ledger is not a spent budget.
            base.decision = DECISION_DENY
            base.reason = recent.reason
            base.denial = DENIAL_LEDGER_UNREADABLE
            return base
        if isinstance(rate, dict) and self._rate_exceeded(request, rate, recent):
            base.decision = DECISION_DENY
            base.reason = (
                f"rate limit exceeded ({rate.get('max')}/{rate.get('window_s')}s "
                "for this action+target)"
            )
            base.denial = DENIAL_RATE_LIMITED
            base.rate_max = int(rate.get("max", 0))
            base.rate_window_s = float(rate.get("window_s", 3600))
            base.retry_after_s = self._rate_retry_after(request, rate, recent)
            return base

        if self._blast_exceeded(request, blast, recent):
            return self._hold(
                base,
                f"blast-radius cap ({cap_text(blast)}) — queued for approval",
            )

        # CONCEPT:MERISTEM-OS.safety.irreversibility-aversion — irreversibility aversion (opt-in). An irreversible
        # action that would otherwise auto-execute is routed to a human, since
        # policy-gating alone is brittle as autonomy rises.
        aversion = self._selected_irreversibility_aversion(source)
        if aversion:
            if is_irreversible(request.kind):
                return self._hold(
                    base, "irreversible action — queued for approval (SAFE-1.5)"
                )

        if not in_maintenance_window(rule.maintenance_window):
            return self._hold(
                base,
                f"outside maintenance window {rule.maintenance_window} — queued",
            )

        base.decision = (
            DECISION_ALLOW_NOTIFY if rule.tier == TIER_AUTO_NOTIFY else DECISION_ALLOW
        )
        base.reason = f"tier {rule.tier}"
        return base

    # ── side effects: approval queue, audit ledger, notification ────

    def granted_approval_id(self, request: ActionRequest) -> str | None:
        """Return an approval bound to this exact request, never a target match.

        Public read-only probe (MERISTEM-SEC-R007): a caller outside this class --
        e.g. a guardrail evolution step checking for an already-approved
        loosening -- may ask whether a durable approval exists without going
        through :meth:`decide`, which has queueing/audit side effects. Shares
        the lookup in :meth:`_granted_approval_id` rather than reimplementing it.
        """
        return self._granted_approval_id(request)

    def _approval_port(self) -> ActionApprovalPort | None:
        """The host's approval check; without an engine nothing is filed or granted."""
        return None if self.engine is None else self._ports.approvals

    def _unfiled_reason(self) -> str:
        if self._ports.approvals is None:
            return "approval cannot be requested here (fail closed)"
        return "approval receipt unavailable (fail closed)"

    def _granted_approval_id(
        self, request: ActionRequest, *, spend: bool = False
    ) -> str | None:
        """Return an approval bound to this exact request, never a target match.

        The host's one approval check answers (ARBORA-OPS-R918.15); it compares the whole
        action and not only its digest.
        """
        approvals = self._approval_port()
        if approvals is None:
            return None
        try:
            return approvals.granted(_action_of(request), spend=spend)
        except Exception:  # missing evidence fails closed
            logger.debug("action_policy: granted approval probe failed", exc_info=True)
        return None

    def queue_approval(self, request: ActionRequest, reason: str = "") -> str | None:
        """File an approval item for this held request.

        The item is an ``action.approval`` control lease (ARBORA-IDENTITY-R019.8),
        listed by ``approvals.list`` and decided by ``approvals.decide``;
        executed by the fleet reconciler's approved-action drain
        (CONCEPT:MERISTEM-OS.config.desired-state-fleet-reconciler). A pending
        approval of the same request digest is reused, so a recurring request
        does not flood the queue. Returns ``None`` when nothing was filed; the
        caller then fails the hold closed.
        """
        approvals = self._approval_port()
        if approvals is None:
            return None
        grant = {
            **_action_of(request),
            "reason": sanitize_tool_response(reason or request.reason)[:2000],
            "receipt_schema": POLICY_RECEIPT_SCHEMA,
            "requested_at": _now_iso(),
        }
        try:
            approval_id = approvals.file(grant)
        except Exception as e:  # no approval: the hold fails closed
            logger.warning(
                "action_policy: approval queue write failed (%s) for kind=%s target=%s",
                type(e).__name__,
                request.kind,
                request.target,
                exc_info=True,
            )
            return None
        self._notify(
            "[fleet-autonomy] approval required: "
            f"{sanitize_tool_response(request.summary())} "
            f"(id={approval_id}, source={request.source})"
        )
        return approval_id

    def _audit(self, decision: ActionDecision) -> str | None:
        """Write the ``ActionDecision`` audit node (also the rate/blast ledger)."""
        if self.engine is None:
            return None
        audit_id = f"action_decision:{uuid.uuid4().hex}"
        try:
            created = create_record(
                self.engine,
                audit_id,
                ACTION_DECISION_LABEL,
                action_decision_record(decision),
            )
        except Exception as e:  # missing audit evidence cannot authorize
            # WARNING, not DEBUG: without this row the decision has no receipt
            # and is refused. Class, kind and target only; never params.
            logger.warning(
                "action_policy: audit write failed (%s) for kind=%s target=%s",
                type(e).__name__,
                decision.request.kind,
                decision.request.target,
                exc_info=True,
            )
            return None
        if not created:
            logger.warning(
                "action_policy: audit row %s already existed for kind=%s target=%s",
                audit_id,
                decision.request.kind,
                decision.request.target,
            )
            return None
        return audit_id

    def _notify(self, message: str) -> None:
        """Send ``message`` to the bound operator notifier, else log it."""
        notifier = self._ports.notifier
        if notifier is None:
            logger.info("action_policy notification: %s", message)
            return
        try:
            notifier(message)
        except Exception:  # a notification never blocks a decision
            logger.info(
                "action_policy notification (fallback log): %s",
                message,
                exc_info=True,
            )


# CONCEPT:MERISTEM-OS.governance.action-policy-decision-point — one host's
# ``ActionPolicy`` instance cache (``ActionPolicies``) keyed by ``id(engine)``. SCALE-P2-1 soak
# finding (``scripts/scale/loadgen.py`` MAX_MESSAGE_EVENTS comment): every
# ``AgentBus.send``/``MessagingService.send`` call — and every other
# ``policies.for_engine(engine).decide(...)`` call site — went through this
# factory, and it used to build a BRAND-NEW ``ActionPolicy()`` on every single
# call. ``ActionPolicy`` docstring already promised "stateless apart from an
# mtime-cached parse of the policy file", but that cache lives on
# ``self._file_cache`` — a throwaway instance never gets to reuse it, so a
# fresh instance re-reads + re-parses ``deploy/action-policy.default.yml``
# (pure-Python PyYAML, no C accelerator in most deployments) from disk on
# EVERY ``decide()`` call. Profiled at ~13-300ms/call (env-dependent), two-plus
# orders of magnitude above the AddNode anchor, entirely attributable to this
# repeated parse (cProfile: ``yaml.safe_load``/composer/scanner frames
# dominate cumulative time; the KG-backed rate/blast/KG-rule reads are cheap
# against a mock engine).
#
# The fix: reuse ONE ``ActionPolicy`` per distinct engine identity so its
# mtime-guarded YAML cache actually gets to do its job — the file is parsed
# once and only re-parsed if its mtime changes on disk. This changes NO
# governance semantics: KG-stored rule overrides (``ActionPolicy.stored_rules``) and the
# rate-limit/blast-radius ledger reads still hit the engine on every
# ``decide()`` call (unchanged — those must reflect live mutable state); only
# the immutable, disk-backed default/file policy is now built once and reused.
class ActionPolicies:
    """One host's policy gates, one per distinct engine identity (ARBORA-HOST-R039.3).

    The host builds one and passes it down; it owns its lock and the ports
    every gate it builds reads. The cache is bounded so a long process (or a
    test session spinning up many short-lived fake engines) cannot grow it
    without limit; the oldest entry is evicted first. Production has one or
    two engines for the life of the process, so the bound is never hit there.
    """

    max_size = 64

    def __init__(self, ports: ActionPolicyPorts | None = None) -> None:
        self._ports = ports if ports is not None else ActionPolicyPorts()
        self._lock = threading.Lock()
        self._by_engine: dict[int, tuple[Any, ActionPolicy]] = {}
        self._no_engine: ActionPolicy | None = None

    @property
    def ports(self) -> ActionPolicyPorts:
        return self._ports

    def bind_approvals(self, approvals: ActionApprovalPort) -> None:
        """Give every gate the host's approval check, once the host has composed it."""
        with self._lock:
            self._ports = replace(self._ports, approvals=approvals)
        self.invalidate()

    def for_engine(self, engine: Any = None) -> ActionPolicy:
        """The cached gate for ``engine`` (one shared gate when ``None``)."""
        with self._lock:
            if engine is None:
                if self._no_engine is None:
                    self._no_engine = ActionPolicy(engine=None, ports=self._ports)
                return self._no_engine
            key = id(engine)
            cached = self._by_engine.get(key)
            # ``cached[0] is engine`` guards against an ``id()`` reused by a
            # later object once the original engine was collected: a stale
            # hit would hand back the wrong engine's gate.
            if cached is not None and cached[0] is engine:
                return cached[1]
            policy = ActionPolicy(engine=engine, ports=self._ports)
            if len(self._by_engine) >= self.max_size and key not in self._by_engine:
                self._by_engine.pop(next(iter(self._by_engine)))
            self._by_engine[key] = (engine, policy)
            return policy

    def invalidate(self) -> None:
        """Drop every cached gate so the next call re-reads its settings."""
        with self._lock:
            self._by_engine.clear()
            self._no_engine = None
