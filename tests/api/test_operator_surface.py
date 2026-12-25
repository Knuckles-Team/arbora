"""Operator operations are served names, not placeholders (ARBORA-OPS-R913)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.ops import operator_surface as surface
from tests._declared_call import require_declared
from tests.api._engine_double import context

pytestmark = pytest.mark.spec("ARBORA-OPS-R913")
_OPS = {op.id: op for op in surface.operations()}


def test_every_named_operation_is_registered_once() -> None:
    assert len(_OPS) == len(surface.table_ids()) == 21
    for expected in (
        "fleet.servers.register",
        "schedule.tasks.read",
        "workflows.run",
        "commands.autocomplete",
        "roles.templates.list",
        "roles.instances.retire",
    ):
        assert expected in _OPS


def test_every_non_read_operation_names_the_owner_that_replays_it() -> None:
    for op_id, op in _OPS.items():
        if op.effect.value in {"write", "destructive"}:
            assert op_id in surface.NATIVE_IDEMPOTENCY, op_id


def _model(op_id: str) -> Any:
    return _OPS[op_id].params


def test_admin_effects_need_admin_authority_and_params_are_closed() -> None:
    register = _OPS["fleet.servers.register"]
    assert register.effect.value == "admin"
    assert register.principals.value == "human_undelegated"
    with pytest.raises(ValidationError):
        _model("fleet.servers.register")(name="x", config={}, extra=1)
    with pytest.raises(ValidationError):
        _model("code.context.read")(action="other")
    assert _model("schedule.tasks.read").model_validate({"from": "a", "to": "b"})


class Pipeline:
    """The invoke pipeline: each target recorded with the arguments it received."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, _ctx: Any, op_id: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((op_id, dict(arguments)))
        return {"ok": op_id}


#: One call of each name, with every parameter that it requires.
_NAMED: dict[str, dict[str, Any]] = {
    "ingest.pipeline.status": {},
    "roles.instances.retire": {"instance_id": "r1"},
}


def test_each_name_has_a_call_here() -> None:
    assert set(_NAMED) == set(surface._ALIAS)


@pytest.mark.parametrize("op_id", sorted(_NAMED))
def test_the_target_takes_what_its_other_name_sends(op_id: str) -> None:
    require_declared(op_id, _NAMED[op_id])
    require_declared(*surface.alias_call(op_id, _NAMED[op_id]))


@pytest.mark.parametrize(
    ("op_id", "params", "target", "arguments"),
    [
        ("ingest.pipeline.status", {}, "ingest.jobs.list", {}),
        (
            "roles.instances.retire",
            {"instance_id": "r1"},
            "agents.library.delete",
            {"id": "r1"},
        ),
    ],
)
async def test_a_name_runs_its_target_through_the_invoke_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    op_id: str,
    params: dict[str, Any],
    target: str,
    arguments: dict[str, Any],
) -> None:
    pipeline = Pipeline()
    monkeypatch.setattr(surface, "invoke_registered", pipeline)
    reply = await surface.handle_alias(context(), params, _OPS[op_id])
    assert pipeline.calls == [(target, arguments)]
    assert reply == {"value": {"ok": target}}


@pytest.mark.spec("ARBORA-OPS-R913")
async def test_skill_and_tool_toggles_are_engine_enabled_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.api._engine_double import EngineDouble

    engine = EngineDouble(monkeypatch)
    engine.serve("FleetCatalog", lambda p: {"revision": 2}, "FleetOverrideEnabled")
    engine.install(surface)
    for op_id, enabled in (
        ("fleet.skills.toggle", False),
        ("fleet.tools.toggle", True),
    ):
        reply = await surface.handle_engine(
            context(), {"id": "c", "enabled": enabled}, _OPS[op_id]
        )
        assert reply == {"value": {"revision": 2}}
        method, request, idempotent = engine.sent[-1]
        assert method == "FleetCatalog" and idempotent is True
        assert request == {
            "op": {
                "op": "set_override",
                "request": {
                    "component_id": "c",
                    "value": {"field": "enabled", "enabled": enabled},
                },
            }
        }
    assert surface.NATIVE_IDEMPOTENCY["fleet.tools.toggle"] == "medulla:FleetCatalog"
