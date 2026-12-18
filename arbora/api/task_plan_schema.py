"""The task-plan feature-schema pin for ``agents.plan_run`` (ARBORA-RELEASE-R003.4.4).

``agents.plan_run`` sends the engine a ``TaskPlan`` decision request. That
request names one feature-schema component in the Agent Library. Arbora gets
that component from the engine package in two steps and never makes one up.

1. **Start-up.** Arbora reads the installed engine's exported task-plan feature
   schema (``TASK_PLAN_FEATURE_SCHEMA``: body, ``schema_version`` and content
   digest) and checks the body against its digest with the engine codec.
2. **Serving time.** If the export is present and consistent, the server lifespan publishes the
   body to the Agent Library for every served tenant under the process
   authority (:func:`publish_at_startup`). The publish is idempotent. Arbora
   then uses the ``definition_digest`` that the engine returns as the pin. If
   they differ, ``agents.plan_run`` stays ``UNAVAILABLE`` and the reason is
   logged.

Publication is process lifecycle only. A request reads the published pin
(:func:`published_pin`) and never publishes.
"""

from __future__ import annotations

import functools

import asyncio
import importlib
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any

from arbora.access.shipped_publications import TASK_PLAN_PUBLISH_KIND
from arbora.observability.boot_phases import boot_phase

logger = logging.getLogger(__name__)

COMPONENT_ID = "arbora.agents.plan_run.feature_schema"
KIND = "feature_schema"
COMPONENT_VERSION = "1.0.0"
PURPOSE_ID = TASK_PLAN_PUBLISH_KIND
EXPORT_NAME = "TASK_PLAN_FEATURE_SCHEMA"
#: Where the engine exports the schema, searched in order. Confirm the exact
#: module when medulla 2.27.5 publishes, then keep only that path.
EXPORT_MODULES = (
    "medulla.decision_client",
    "medulla.decision_stat",
    "medulla",
)
#: The fields whose drift keeps the op unavailable. ``engine_version`` is
#: informational: a newer engine that exports the same body keeps the pin.
VERIFIED_FIELDS = ("component_id", "kind", "schema_version", "content_digest")

Publish = Callable[[str, Mapping[str, Any]], Coroutine[Any, Any, str]]
BindClient = Callable[[str], AbstractAsyncContextManager[Any]]


def _stat() -> Any:
    return importlib.import_module("medulla.decision_stat")


def installed_export(
    modules: Sequence[str] = EXPORT_MODULES, stat: Any = None
) -> tuple[str, dict[str, Any]] | None:
    """``(module path, export)`` from the installed engine, or ``None``.

    An export whose body does not hash to its own content digest is refused.
    """
    for name in modules:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        export = getattr(module, EXPORT_NAME, None)
        if export is None:
            continue
        if not isinstance(export, Mapping) or not {
            "body",
            "schema_version",
            "content_digest",
        } <= set(export):
            raise ValueError(f"{name}.{EXPORT_NAME} is not body/schema_version/digest")
        digest, _attributes = (stat or _stat()).encode_body(export["body"])
        if digest != export["content_digest"]:
            raise ValueError(f"{name}.{EXPORT_NAME} body does not match its digest")
        return f"{name}.{EXPORT_NAME}", dict(export)
    return None


def generate_pin(
    *,
    modules: Sequence[str] = EXPORT_MODULES,
    stat: Any = None,
    engine_version: str | None = None,
) -> dict[str, Any]:
    """The pin from the installed engine (or from the given fixture modules)."""
    if engine_version is None:
        from importlib.metadata import version

        engine_version = version("medulla")
    found = installed_export(modules, stat)
    pin: dict[str, Any] = {
        "component_id": COMPONENT_ID,
        "kind": KIND,
        "engine_version": engine_version,
        "available": found is not None,
        "export": None,
        "schema_version": None,
        "content_digest": None,
        "body": None,
    }
    if found is not None:
        path, export = found
        pin.update(
            export=path,
            schema_version=export["schema_version"],
            content_digest=export["content_digest"],
            body=export["body"],
        )
    return pin


def pin_bytes(pin: Mapping[str, Any]) -> bytes:
    # The engine codec hashes body insertion order. Sort only pin metadata;
    # recursively sorting the exported body changes its content digest.
    ordered = {key: pin[key] for key in sorted(pin)}
    return (json.dumps(ordered, indent=2) + "\n").encode()


def drift(committed: Mapping[str, Any], installed: Mapping[str, Any]) -> list[str]:
    """The verified fields where the committed pin and the installed engine differ."""
    return [
        name for name in VERIFIED_FIELDS if committed.get(name) != installed.get(name)
    ]


def verify(committed: Mapping[str, Any], installed: Mapping[str, Any]) -> str | None:
    """``None`` when the committed pin may be published, else the reason."""
    if not committed.get("available"):
        return "the committed task-plan schema pin has no engine export"
    if not installed.get("available"):
        return f"the installed engine does not export {EXPORT_NAME}"
    body = committed.get("body")
    if not isinstance(body, Mapping):
        return "the committed task-plan schema body is missing or not an object"
    stat = _stat()
    try:
        digest, _attributes = stat.encode_body(body)
    except (TypeError, ValueError):
        return "the committed task-plan schema body cannot be encoded by the engine"
    if digest != committed.get("content_digest"):
        return "the committed task-plan schema body does not match its digest"
    changed = drift(committed, installed)
    if changed:
        return "task-plan schema pin drift: " + ", ".join(changed)
    return None


def publication(
    pin: Mapping[str, Any], tenant: str, context: Mapping[str, Any], stat: Any = None
) -> dict[str, Any]:
    """The ``AgentComponent`` publish params for the pinned body in ``tenant``."""
    body = (stat or _stat()).body_attributes_for_publish(pin["body"])
    if body["content_digest"] != pin["content_digest"]:
        raise ValueError("task-plan schema body does not match the pinned digest")
    component = {
        "component_id": pin["component_id"],
        "kind": pin["kind"],
        "version": COMPONENT_VERSION,
        "content_digest": body["content_digest"],
        "attributes": body["attributes"],
        "content_ref": None,
        "facts": {"facts": "opaque"},
        "provenance": {"origin": "native"},
        "summary": "Feature schema for engine-decided task plans (agents.plan_run)",
        "classification": [],
        "requires": [],
        "declared_capabilities": [],
        "required_capabilities": [],
        "declared_required_capabilities": [],
        "tenant_id": tenant,
        "actor_scope": context["actor_scope"],
        "purpose_id": context["purpose_id"],
        "policy_digest": context["policy_digest"],
        "source_revision": f"medulla-{pin['engine_version']}",
        "source_revision_digest": pin["content_digest"],
    }
    return {
        "op": {
            "op": "publish",
            "request": {
                "context": dict(context),
                "component": component,
                "evaluation_receipt_digest": None,
            },
        }
    }


def idempotency_key(pin: Mapping[str, Any], tenant: str) -> str:
    # Schemas that share one body digest (the ranking questions) are different
    # mutations, so the key names the component as well as the digest.
    return f"task-plan-schema:{tenant}:{pin['component_id']}:{pin['content_digest']}"


class TaskPlanSchemaPins:
    """The verified pin and its per-tenant publications, cached process-wide.

    :meth:`publish_for` is the process-lifecycle write. :meth:`pin_for` is
    the only call a request makes, and it never publishes.
    """

    def __init__(self, pin: Mapping[str, Any]) -> None:
        self.pin = dict(pin)
        self._published: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def pin_for(self, tenant: str) -> dict[str, Any] | None:
        """The ``ComponentDependency`` pin for ``tenant``, or ``None`` if unpublished."""
        digest = self._published.get(tenant)
        return None if digest is None else self._dependency(digest)

    def _dependency(self, digest: str) -> dict[str, Any]:
        return {
            "component_id": self.pin["component_id"],
            "kind": self.pin["kind"],
            "definition_digest": digest,
        }

    async def publish_for(self, tenant: str, publish: Publish) -> dict[str, Any]:
        """Publish ``tenant``'s pin once; the caller holds the process authority."""
        if tenant not in self._published:
            lock = self._locks.setdefault(tenant, asyncio.Lock())
            async with lock:
                if tenant not in self._published:
                    digest = await publish(tenant, self.pin)
                    if not isinstance(digest, str) or not digest:
                        raise ValueError("the engine returned no definition digest")
                    self._published[tenant] = digest
        return self._dependency(self._published[tenant])


async def publish_at_startup(
    pins: TaskPlanSchemaPins,
    publish: Publish,
    tenants: Sequence[str],
    *,
    attempts: int = 4,
    initial_delay_s: float = 0.5,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> dict[str, bool]:
    """Publish every served tenant's pin, with bounded retry and backoff.

    The server lifespan awaits this under the process authority. A tenant that
    still fails is logged, and ``agents.plan_run`` refuses ``UNAVAILABLE`` for
    it. Start-up continues.
    """
    published: dict[str, bool] = {}
    for tenant in dict.fromkeys(tenants):
        published[tenant] = False
        for attempt in range(1, attempts + 1):
            try:
                with boot_phase("task_plan_schema_publish", tenant=tenant):
                    await pins.publish_for(tenant, publish)
            except Exception as exc:  # logged; the op stays UNAVAILABLE
                if attempt == attempts:
                    logger.error(
                        "task-plan schema not published for %s after %d attempts "
                        "(%s: %s); agents.plan_run refuses UNAVAILABLE",
                        tenant,
                        attempts,
                        type(exc).__name__,
                        exc,
                        exc_info=True,
                    )
                    break
                delay = initial_delay_s * 2 ** (attempt - 1)
                logger.warning(
                    "task-plan schema publish for %s failed (%s: %s); retry in %.1fs",
                    tenant,
                    type(exc).__name__,
                    exc,
                    delay,
                    exc_info=True,
                )
                await sleep(delay)
            else:
                published[tenant] = True
                break
    return published


#: The closed causes a refusal names when the task-plan schema pin is not in force.
CAUSE_UNVERIFIED = "task_plan_schema_unverified"
CAUSE_UNPUBLISHED = "task_plan_schema_unpublished"


def published_pin(pins: TaskPlanSchemaPins | None, tenant: str) -> dict[str, Any]:
    """The caller tenant's published pin; read-only, never publishes.

    Refuses with the retryable ``UNAVAILABLE`` when no pin is verified or the
    tenant's publication has not completed.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    if pins is None:
        raise OperationRefused(
            "UNAVAILABLE",
            {
                "reason": "no verified task-plan schema pin",
                "cause": CAUSE_UNVERIFIED,
            },
        )
    pin = pins.pin_for(tenant)
    if pin is None:
        raise OperationRefused(
            "UNAVAILABLE",
            {
                "reason": "the task-plan schema is not yet published for this tenant",
                "cause": CAUSE_UNPUBLISHED,
            },
        )
    return pin


RANK_EXPORT_NAME = "CATALOG_RANK_FEATURE_SCHEMAS"


def _found_export(export_name: str, modules: Sequence[str]) -> Mapping[str, Any]:
    """The first installed module's export named ``export_name``, or empty."""
    for name in modules:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        found = getattr(module, export_name, None)
        if isinstance(found, Mapping):
            return found
    return {}


def _entry_pin(entry: Mapping[str, Any], stat: Any) -> TaskPlanSchemaPins:
    """The pin publisher of one export entry; a body that misses its digest raises."""
    from importlib.metadata import version

    digest, _attributes = (stat or _stat()).encode_body(entry["body"])
    if (
        digest != entry["content_digest"]
        and "sha256:" + digest != entry["content_digest"]
    ):
        raise ValueError("body does not match its digest")
    return TaskPlanSchemaPins(
        {
            "component_id": entry["component_id"],
            "kind": entry["kind"],
            "engine_version": version("medulla"),
            "available": True,
            "schema_version": entry["schema_version"],
            "content_digest": entry["content_digest"],
            "body": entry["body"],
        }
    )


def _export_pins(
    export_name: str,
    modules: Sequence[str],
    stat: Any,
    question_ids: Sequence[str] | None = None,
) -> dict[str, TaskPlanSchemaPins]:
    """One pin publisher per question of the engine export named ``export_name``.

    An entry whose body does not hash to its own digest is refused and logged; with
    ``question_ids`` an entry outside that closed set is ignored.
    """
    pins: dict[str, TaskPlanSchemaPins] = {}
    for question_id, entry in _found_export(export_name, modules).items():
        if question_ids is not None and question_id not in question_ids:
            continue
        try:
            pins[question_id] = _entry_pin(entry, stat)
        except (KeyError, TypeError, ValueError) as exc:
            logger.error("schema for %s not bound: %s", question_id, exc)
    return pins


def catalog_rank_pins(
    *, modules: Sequence[str] = EXPORT_MODULES, stat: Any = None
) -> dict[str, TaskPlanSchemaPins]:
    """One pin publisher per ranking question, from the engine's exported schemas.

    The engine exports ``CATALOG_RANK_FEATURE_SCHEMAS`` (``MEDULLA-DECISION-ENGINE-R829.4``);
    a module that exports none contributes no pin.
    """
    return _export_pins(RANK_EXPORT_NAME, modules, stat)


PROCESS_EXPORT_NAME = "PROCESS_CONTROL_FEATURE_SCHEMAS"
#: The closed set of process control-step questions (ARBORA-OPS-R898.5).
PROCESS_QUESTION_IDS: tuple[str, ...] = (
    "process.branch_select",
    "process.decision_table_eval",
)


def process_schema_pins(
    *, modules: Sequence[str] = EXPORT_MODULES, stat: Any = None
) -> dict[str, TaskPlanSchemaPins]:
    """One pin publisher per process control-step question (ARBORA-OPS-R898.5).

    The engine does not publish ``decide.schema.process.branch_select`` or
    ``decide.schema.process.decision_table_eval`` itself (coordinator decision): the
    host publishes the engine's exported bodies once per tenant, as it does the
    catalog ranking schemas, and the control-step decision port pins each digest.
    The engine client exports ``PROCESS_CONTROL_FEATURE_SCHEMAS``; with none exported
    nothing is published and every control step refuses ``decide_request_incomplete``.
    """
    return _export_pins(PROCESS_EXPORT_NAME, modules, stat, PROCESS_QUESTION_IDS)


def rank_pin(
    pins: Mapping[str, TaskPlanSchemaPins] | None, tenant: str, question_id: str
) -> dict[str, Any] | None:
    """The tenant's published pin of one ranking question, or ``None`` (read-only)."""
    pin = (pins or {}).get(question_id)
    return None if pin is None else pin.pin_for(tenant)


async def publish_all(
    pins: TaskPlanSchemaPins | None,
    rank_pins: Mapping[str, TaskPlanSchemaPins],
    publish: Publish,
    tenants: Sequence[str],
) -> dict[str, bool]:
    """Publish the ranking schemas and the task-plan schema, once per tenant each."""
    done: dict[str, bool] = {}
    for rank in rank_pins.values():
        done.update(await publish_at_startup(rank, publish, tenants))
    if pins is not None:
        done.update(await publish_at_startup(pins, publish, tenants))
    return done


def shipped_publication_digests() -> dict[str, str]:
    """``component id -> content digest`` of every schema Arbora ships and publishes.

    These are the installed engine's exports whose body hashes to its own digest:
    the task-plan schema, the ranking schemas and the control-step schemas. The
    action policy runs a publication unattended only at one of these digests.
    """
    digests: dict[str, str] = {}
    try:
        pin = generate_pin()
    except Exception:
        logger.warning("task-plan schema pin unreadable", exc_info=True)
        pin = {"available": False}
    if pin.get("available"):
        digests[str(pin["component_id"])] = str(pin["content_digest"])
    for published in (*catalog_rank_pins().values(), *process_schema_pins().values()):
        digests[str(published.pin["component_id"])] = str(
            published.pin["content_digest"]
        )
    return digests


@functools.cache
def _shipped_ids() -> frozenset[str]:
    """The component ids of the schemas the installed engine exports.

    The engine's exports do not change while the process runs. A read that found
    none raises, so it is never remembered.
    """
    found = frozenset(shipped_publication_digests())
    if not found:
        raise LookupError("the installed engine exports no schema")
    return found


def is_shipped_target(target: Any) -> bool:
    """Whether ``target`` is the component id of a schema Arbora ships and publishes."""
    try:
        return isinstance(target, str) and target in _shipped_ids()
    except LookupError:
        return False


def is_shipped_schema(request: Any) -> bool:
    """Whether ``request`` publishes a schema at the digest Arbora ships for its target."""
    digest = request.params.get("content_digest")
    return isinstance(digest, str) and (
        shipped_publication_digests().get(request.target) == digest
    )


def startup_pins() -> TaskPlanSchemaPins | None:
    """Build and verify the pin from the installed engine at start-up.

    Returns the publisher for the verified pin, or ``None`` after logging why
    ``agents.plan_run`` stays unavailable.
    """
    try:
        committed = generate_pin()
        reason = verify(committed, committed)
    except Exception as exc:
        logger.warning("task-plan schema pin unreadable", exc_info=True)
        reason = f"task-plan schema pin unreadable: {exc}"
    if reason is not None:
        logger.error(
            "task-plan schema pin not bound (%s); agents.plan_run refuses UNAVAILABLE",
            reason,
        )
        return None
    return TaskPlanSchemaPins(committed)


def engine_publish(
    client_for: Callable[[str], Awaitable[Any]],
    context_for: Callable[[str, Mapping[str, Any]], Awaitable[Mapping[str, Any]]],
    graph: str | None = None,
    *,
    bind_client: BindClient | None = None,
) -> Publish:
    """Publish through the engine; reuse a current entry with the same body.

    A restart reads the current entry first, so a re-publish never collides
    with the earlier publish under a fresh mutation context.
    Only a new write resolves the async authority provider for this exact pin.
    """

    async def _publish(client: Any, tenant: str, pin: Mapping[str, Any]) -> str:
        from medulla.generated.agent_component import AgentComponentOpCurrent
        from medulla.generated.storage import (
            send_agent_component,
            send_agent_component_current,
        )

        current = await send_agent_component_current(
            client,
            AgentComponentOpCurrent(
                op="current", component_id=pin["component_id"], tenant_id=tenant
            ),
            graph,
        )
        if current is not None and current.content_digest == pin["content_digest"]:
            return str(current.definition_digest)
        # Agent Library publishes are compare-and-swapped by the native
        # ``expected_revision`` in the mutation context.  The current read is
        # authoritative for this tenant: a missing head names revision zero,
        # while a mismatching head must be published against the exact
        # revision we observed.  The native write then refuses a concurrent
        # change instead of allowing this bootstrap to overwrite it.
        expected_revision = 0 if current is None else int(current.entry_revision)
        if expected_revision < 0:
            raise ValueError("AgentComponent current entry revision cannot be negative")
        context = dict(await context_for(tenant, pin))
        context["expected_revision"] = expected_revision
        result = await send_agent_component(
            client,
            publication(pin, tenant, context),
            graph,
            idempotency_key=idempotency_key(pin, tenant),
        )
        payload: Any = getattr(result, "payload", result)
        return str(payload["component"]["definition_digest"])

    async def publish(tenant: str, pin: Mapping[str, Any]) -> str:
        if bind_client is None:
            return await _publish(await client_for(tenant), tenant, pin)
        async with bind_client(tenant) as client:
            return await _publish(client, tenant, pin)

    return publish


__all__ = [
    "CAUSE_UNPUBLISHED",
    "CAUSE_UNVERIFIED",
    "COMPONENT_ID",
    "EXPORT_MODULES",
    "EXPORT_NAME",
    "KIND",
    "TaskPlanSchemaPins",
    "drift",
    "engine_publish",
    "generate_pin",
    "idempotency_key",
    "is_shipped_schema",
    "installed_export",
    "pin_bytes",
    "publication",
    "publish_at_startup",
    "published_pin",
    "shipped_publication_digests",
    "startup_pins",
    "verify",
]
