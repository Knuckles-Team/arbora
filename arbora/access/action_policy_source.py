"""Strict source snapshots for the canonical ActionPolicy owner.

A source revision is descriptive evidence, never an action grant. Legacy
best-effort policy loading remains unchanged; opted-in boundaries use this
stricter source contract before requesting an exact canonical decision.
"""

import asyncio
import contextvars
import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from arbora.access.action_rules import (
    StoredRules,
    stored_rules,
    stored_rules_async,
)

_MAX_POLICY_BYTES = 1_048_576


@dataclass(frozen=True, slots=True)
class _QualifiedPolicySource:
    revision: str
    configuration_origin: str
    normalized_document: str = field(repr=False)

    @property
    def irreversibility_aversion(self) -> bool:
        return bool(json.loads(self.normalized_document)["irreversibility_aversion"])

    def inputs(self) -> tuple[dict[str, Any], list[Any]]:
        from arbora.access.action_policy import ActionRule

        data = json.loads(self.normalized_document)
        return data["file"], [ActionRule(**rule) for rule in data["graph_overrides"]]


def _configured_document(path: Path | None) -> dict[str, Any]:
    if path is None:
        raise RuntimeError("Explicitly configured action policy required")
    import yaml

    with path.open("rb") as stream:
        raw = stream.read(_MAX_POLICY_BYTES + 1)
    if len(raw) > _MAX_POLICY_BYTES:
        raise RuntimeError("Configured action policy exceeds the size bound")
    data = yaml.safe_load(raw.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise RuntimeError("Configured action policy rules are unavailable")
    return data


def _required(engine: Any) -> Any:
    if engine is None:
        raise RuntimeError("Canonical policy override authority required")
    return engine


def _override_rules(stored: StoredRules) -> list[Any]:
    if not stored.complete:
        raise RuntimeError("Complete policy overrides required")
    return list(stored.rules)


def _validate_rule(raw: Any) -> None:
    from arbora.access.action_policy import _TIERS, TIER_APPROVAL

    if not isinstance(raw, dict):
        raise RuntimeError("Malformed configured policy rule")
    tier = raw.get("tier") or TIER_APPROVAL
    if not isinstance(tier, str) or tier not in _TIERS:
        raise RuntimeError("Unknown configured policy tier")
    _validate_end(raw, tier)


def _validate_end(raw: dict[str, Any], tier: str) -> None:
    from arbora.access.action_policy import _UNATTENDED_TIERS, _now
    from arbora.access.action_policy_limits import rule_end

    try:
        rule_end(raw.get("until"), unattended=tier in _UNATTENDED_TIERS, now=_now())
    except ValueError as exc:
        raise RuntimeError(f"Refused end of a configured policy rule: {exc}") from exc


def _validated_document(path: Path | None) -> dict[str, Any]:
    from arbora.access.action_policy import _coerce_rule

    document = _configured_document(path)
    for raw in document["rules"]:
        _validate_rule(raw)
        if _coerce_rule(raw, origin="file") is None:
            raise RuntimeError("Malformed configured policy rule")
    return document


def _source_from_inputs(
    document: dict[str, Any], overrides: list[Any], aversion: bool
) -> _QualifiedPolicySource:
    from arbora.access.policy_receipt import canonical_policy_value

    normalized = json.dumps(
        canonical_policy_value(
            {
                "schema": "action-policy-source.v1",
                "configuration_origin": "configured_file",
                "file": document,
                "graph_overrides": [asdict(rule) for rule in overrides],
                "irreversibility_aversion": aversion,
            }
        ),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return _QualifiedPolicySource(
        revision="sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        configuration_origin="configured_file",
        normalized_document=normalized,
    )


def qualified_policy_source(policy: Any) -> _QualifiedPolicySource:
    """Capture complete source evidence without changing decisions or state."""
    try:
        source = _source_from_inputs(
            _validated_document(policy.policy_path),
            _override_rules(stored_rules(_required(policy.engine))),
            policy._irreversibility_aversion,
        )
    except Exception:
        logging.getLogger(__name__).debug(
            "redact source failures before refusal", exc_info=True
        )
        source = None
    if source is None:
        raise RuntimeError("Qualified configured action policy unavailable")
    return source


async def _retained_file_document(path: Path | None) -> dict[str, Any]:
    """Cancellation retains this task until its exact file worker completes."""
    context = contextvars.copy_context()
    worker = asyncio.get_running_loop().run_in_executor(
        None, context.run, _validated_document, path
    )
    cancelled = None
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError as error:
            cancelled = error
        except Exception:
            logging.getLogger(__name__).debug(
                "retrieve and redact in source owner", exc_info=True
            )
            break
    if cancelled is not None:
        # Retrieve any failure without leaking it through the cancellation chain.
        if not worker.cancelled():
            worker.exception()
        raise cancelled
    return worker.result()


def _check_selection(policy: Any, engine: Any, path: Any, aversion: bool) -> None:
    if (
        policy.engine is not engine
        or policy.policy_path != path
        or policy._irreversibility_aversion != aversion
    ):
        raise RuntimeError("Configured policy selection changed")


async def qualified_policy_source_async(policy: Any) -> _QualifiedPolicySource:
    """Use one captured caller and source selection; issue no effect authority.

    Callers must retain capacity until this task completes, even if cancelled.
    A stalled file worker therefore denies capacity rather than accumulating
    detached workers. File latency and parsing CPU are not wall-clock bounded.
    """
    from arbora.security.session import resolve_session

    try:
        engine, path = policy.engine, policy.policy_path
        aversion = policy._irreversibility_aversion
        caller = resolve_session(None, required_scope="kg:read")
        document = await _retained_file_document(path)
        _check_selection(policy, engine, path, aversion)
        resolve_session(caller, required_scope="kg:read")
        stored = await stored_rules_async(_required(engine), session=caller)
        _check_selection(policy, engine, path, aversion)
        resolve_session(caller, required_scope="kg:read")
        source = _source_from_inputs(document, _override_rules(stored), aversion)
    except Exception:
        logging.getLogger(__name__).debug(
            "redact source failures before refusal", exc_info=True
        )
        source = None
    if source is None:
        raise RuntimeError("Qualified configured action policy unavailable")
    return source
