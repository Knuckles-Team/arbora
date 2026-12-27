"""models.list names the models that a person may choose (ARBORA-OPS-R878)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.invoke.steps import require_scopes
from arbora.api.ops import models
from arbora.api.registry import Effect
from arbora.core.settings import RuntimeConfig
from tests.a2a._model_registry import ADDRESS, KEY, registry, session_of

pytestmark = pytest.mark.spec("ARBORA-OPS-R878")

_OP = next(op for op in models.operations() if op.id == "models.list")


async def _listed(config: RuntimeConfig, session: Any, **params: Any) -> dict[str, Any]:
    caller = SimpleNamespace(session=session, own_process=False)
    context: Any = SimpleNamespace(caller=caller, services={"config": config})
    return dict((await models.handle_models_list(context, params, _OP))["value"])


def test_the_operation_is_a_read_with_a_bounded_page() -> None:
    assert _OP.effect is Effect.READ and _OP.scopes == frozenset({"kg:read"})
    for wrong in ({"kind": "chat"}, {"limit": 201}, {"limit": 0}):
        with pytest.raises(ValidationError):
            models.ModelsListParams(**wrong)
    caller: Any = SimpleNamespace(effective_scopes=frozenset({"registry:read"}))
    refusal = require_scopes(_OP, caller)
    assert refusal is not None and refusal.code == "SCOPE_REQUIRED"


async def test_each_person_sees_the_models_that_they_may_choose(monkeypatch) -> None:
    config = registry(monkeypatch)
    hers = await _listed(config, session_of("usr:ann", "tester"))
    his = await _listed(config, session_of("usr:bob"))
    assert [one["id"] for one in hers["models"]] == [
        "dear",
        "for-ann",
        "for-role",
        "plain",
    ]
    assert his["models"] == [
        {
            "id": "dear",
            "display_name": "dear",
            "provider": "",
            "default": False,
            "price": {"input_per_million": 1.0, "output_per_million": 2.0},
        },
        {
            "id": "plain",
            "display_name": "Plain",
            "provider": "local",
            "default": True,
            "price": None,
        },
    ]


async def test_nobody_reads_an_address_a_key_or_the_readers(monkeypatch) -> None:
    text = json.dumps(await _listed(registry(monkeypatch), session_of("usr:ann")))
    assert not any(part in text for part in (ADDRESS, KEY, "usr:", "readers"))


async def test_the_pages_hold_every_model_once(monkeypatch) -> None:
    more = [{"id": f"m-{number:03d}"} for number in range(5)]
    config, seen, cursor = registry(monkeypatch, *more), [], {}
    while True:
        page = await _listed(config, session_of("usr:bob"), limit=2, **cursor)
        seen += [one["id"] for one in page["models"]]
        if page["next_cursor"] is None:
            break
        cursor = {"cursor": page["next_cursor"]}
    assert seen == ["dear", *(one["id"] for one in more), "plain"]
