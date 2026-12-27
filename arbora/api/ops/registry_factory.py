"""Offline declaration assembly; serving authority validation belongs to bootstrap."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import lru_cache
from inspect import iscoroutinefunction
from types import ModuleType

from arbora.api.registry import Composite, Effect, OpSpec, PrincipalRule, Registry
from arbora.api.registry.eg_binding import (
    EgContractError,
    load_catalog,
    load_eg_bindings,
    load_generated_scopes,
)
from arbora.api.registry.offer import (
    HOST_ONLY,
    NOT_SERVED_METHODS,
    not_offered_row,
    refuses_everybody,
)
from arbora.api.registry.pending_scopes import apply_pending_scopes


def _offered(module: ModuleType, op: OpSpec) -> bool:
    """Whether the operation is offered; an unbound handler is an error."""
    if not isinstance(op.binding, Composite):
        return True
    namespace, _, name = op.binding.handler.rpartition(".")
    handler = getattr(module, name, None)
    if namespace != module.__name__ or not iscoroutinefunction(handler):
        raise ValueError(
            f"{op.id}: unsupported or unbound handler {op.binding.handler}"
        )
    return not_offered_row(handler) is None


def _served_method(op: OpSpec) -> bool:
    return (
        not isinstance(op.binding, Composite)
        and op.binding.op not in NOT_SERVED_METHODS
    )


def _offered_methods(methods: Iterable[OpSpec]) -> list[OpSpec]:
    """The engine's own methods that a caller can use through arbora.

    Engine administration has no confirmation of its own, so every call would be
    refused; a curated operation with a console confirmation offers what people need.
    """
    return [
        op for op in methods if op.effect is not Effect.ADMIN and _served_method(op)
    ]


def _admitted(curated: Iterable[OpSpec]) -> list[OpSpec]:
    """The operations that the admission lets anybody use.

    This comes after the check of the scopes: a wrong scope is an error also where only
    the host uses the operation.
    """
    return [op for op in curated if not refuses_everybody(op)]


def _with_host_rule(ops: Iterable[OpSpec]) -> list[OpSpec]:
    """Keep from signed-in people what the engine gives to its administrator only."""
    ruled = [
        op.model_copy(update={"principals": PrincipalRule.HOST_ONLY})
        if op.id in HOST_ONLY
        else op
        for op in ops
    ]
    if stale := HOST_ONLY - {op.id for op in ruled}:
        raise ValueError(f"host-only rule names no operation: {sorted(stale)}")
    return ruled


@lru_cache(maxsize=1)
def _composed(compose: Callable[[], Registry]) -> Registry:
    return compose()


def served_registry() -> Registry:
    """The registry of this process, composed once (ARBORA-HOST-R046).

    It is immutable and follows from the installed packages alone.
    """
    return _composed(get_registry)


def get_registry() -> Registry:
    """Compose supported declarations and the engine's complete method catalog.

    This requires no live session or service bindings, so canonical generation
    can use the same registry as serving. Bootstrap must separately validate
    live authorities before exposing these declarations as usable operations.
    Provider failures propagate; there is no partial-registry fallback.
    """
    from . import (
        a2a_door,
        a2a_federation,
        a2a_media,
        a2a_peers,
        a2a_team,
        access,
        action_rule_admin,
        agent_library,
        agent_stop,
        agents,
        approval_receipts,
        approval_rule_admin,
        approval_rule_list,
        approvals,
        apps,
        artifacts,
        assistants,
        atlas,
        bookmarks,
        browser,
        builtin_agents,
        bundle,
        bus,
        bypass,
        capacity,
        capacity_lease,
        capacity_questions,
        catalog,
        certification,
        charts,
        chat_links,
        chats,
        code_explanations,
        composed_execution,
        config_layers,
        dashboard,
        dca,
        decide,
        decision_evaluations,
        decision_evidence,
        deploy,
        design,
        development,
        development_delivery,
        development_effects,
        development_scm,
        documents,
        domain_pack,
        ecosystem,
        ecosystem_guide,
        entity,
        evolution,
        evolution_metrics,
        federation,
        finance,
        finance_changes,
        finance_delegation,
        finance_import,
        finance_orders,
        finance_receipts,
        fleet,
        fleet_city,
        fleet_deploy_watch,
        fleet_scaling,
        fleet_server_system,
        fleet_source_readers,
        git_export,
        goals,
        governance,
        graph_changes,
        graph_limits,
        harness,
        identity,
        identity_mode,
        ingest,
        inventory,
        knowledge,
        lifecycle,
        loops,
        maintenance,
        market_compute,
        market_detail,
        media,
        meeting,
        meetings,
        memories,
        memory,
        messaging,
        messaging_channels,
        models,
        observer_events,
        ontology_objects,
        ontology_portable,
        operator_audit,
        operator_surface,
        ops,
        participants,
        policy,
        policy_review,
        preferences,
        processes,
        program,
        promote,
        prompts,
        query,
        query_engine,
        research,
        retrieval,
        retrieval_space,
        review,
        role_settings,
        run_calls,
        run_records,
        run_steps,
        runs,
        schedules,
        schema,
        secrets_sync,
        security,
        security_eval,
        semantic_bindings,
        serving_techniques,
        sessions,
        skills_discovery,
        skills_eval,
        skills_friction,
        skills_telemetry,
        skills_tier,
        source,
        specialists,
        step_admission,
        swarm,
        telemetry,
        tenant_graphs,
        usage,
        viewport,
        wire_access,
        work,
        workbench,
        workspace_files,
        workstreams,
        world,
        write_back,
    )

    curated: list[OpSpec] = []
    for module in (
        a2a_door,
        a2a_federation,
        a2a_media,
        a2a_peers,
        a2a_team,
        access,
        action_rule_admin,
        agent_library,
        agent_stop,
        agents,
        approval_receipts,
        approval_rule_admin,
        approval_rule_list,
        step_admission,
        approvals,
        apps,
        artifacts,
        assistants,
        bookmarks,
        browser,
        bypass,
        builtin_agents,
        bundle,
        bus,
        capacity,
        capacity_lease,
        capacity_questions,
        catalog,
        certification,
        charts,
        chat_links,
        chats,
        code_explanations,
        composed_execution,
        config_layers,
        decide,
        development,
        development_delivery,
        development_scm,
        development_effects,
        dashboard,
        dca,
        decision_evaluations,
        decision_evidence,
        git_export,
        deploy,
        design,
        documents,
        domain_pack,
        ecosystem,
        ecosystem_guide,
        entity,
        evolution,
        evolution_metrics,
        federation,
        finance,
        governance,
        graph_changes,
        graph_limits,
        harness,
        finance_changes,
        finance_delegation,
        finance_import,
        finance_receipts,
        secrets_sync,
        fleet,
        fleet_city,
        fleet_deploy_watch,
        fleet_scaling,
        fleet_server_system,
        fleet_source_readers,
        identity,
        identity_mode,
        atlas,
        goals,
        ingest,
        inventory,
        ontology_objects,
        ontology_portable,
        knowledge,
        lifecycle,
        loops,
        finance_orders,
        maintenance,
        market_compute,
        market_detail,
        media,
        meeting,
        meetings,
        memories,
        memory,
        messaging,
        messaging_channels,
        write_back,
        models,
        observer_events,
        operator_audit,
        operator_surface,
        ops,
        participants,
        preferences,
        processes,
        program,
        policy,
        policy_review,
        promote,
        prompts,
        query,
        query_engine,
        research,
        retrieval,
        role_settings,
        retrieval_space,
        review,
        run_calls,
        run_records,
        run_steps,
        runs,
        schedules,
        schema,
        security,
        security_eval,
        semantic_bindings,
        serving_techniques,
        sessions,
        skills_discovery,
        skills_eval,
        skills_friction,
        skills_telemetry,
        skills_tier,
        source,
        specialists,
        swarm,
        telemetry,
        tenant_graphs,
        usage,
        wire_access,
        viewport,
        work,
        workbench,
        workspace_files,
        workstreams,
        world,
    ):
        for op in module.operations():
            if _offered(module, op):
                curated.append(op)
    engine_catalog = load_catalog()
    scopes = load_generated_scopes(engine_catalog)
    curated, errors = apply_pending_scopes(curated, scopes.keys())
    if errors:
        raise EgContractError("; ".join(errors))
    generated = _offered_methods(
        load_eg_bindings(catalog=engine_catalog, curated_ops=_admitted(curated))
    )
    offered = _with_host_rule((*_admitted(curated), *generated))
    return Registry(offered, catalog=engine_catalog)
