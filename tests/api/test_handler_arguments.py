"""A handler receives its admitted arguments as plain JSON values (ARBORA-OPS-R009)."""

from __future__ import annotations

import asyncio
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.operator_surface import secrets_are_references
from arbora.core.claims import freeze_claims
from tests.api._support import bound_runtime

NESTED = {"config": {"env": [{"NAME": "a"}, ["b"]], "limits": {"runs": 1}}}
SEEN: list[Any] = []


def _keep(arguments: Any) -> None:
    SEEN.append(arguments)
    arguments["config"]["env"].append("handler-owned")


async def async_handler(_context: Any, arguments: Any, _op: Any) -> None:
    _keep(arguments)


def sync_handler(_context: Any, arguments: Any, _op: Any) -> None:
    _keep(arguments)


@pytest.mark.spec("ARBORA-OPS-R009")
@pytest.mark.parametrize("handler", [async_handler, sync_handler])
def test_a_handler_gets_its_own_plain_copy_of_frozen_arguments(handler: Any) -> None:
    SEEN.clear()
    binding = SimpleNamespace(
        kind="composite", handler=f"{handler.__module__}.{handler.__name__}"
    )
    admitted = freeze_claims(NESTED)
    asyncio.run(
        bound_runtime().dispatch(
            SimpleNamespace(id="example.write", binding=binding),
            admitted,
            SimpleNamespace(),  # type: ignore[arg-type]
        )
    )
    (arguments,) = SEEN
    assert type(arguments) is dict and type(arguments["config"]) is dict
    assert type(arguments["config"]["limits"]) is dict
    assert arguments["config"]["env"] == [{"NAME": "a"}, ["b"], "handler-owned"]
    # The admitted arguments, which the audit and the journal digest, are unchanged.
    assert isinstance(admitted, MappingProxyType) and admitted == freeze_claims(NESTED)


@pytest.mark.spec("ARBORA-OPS-R913")
@pytest.mark.parametrize("own", [freeze_claims, lambda value: value])
def test_a_secret_inside_a_list_is_refused(own: Any) -> None:
    config = {"servers": [{"api_key": "plain-text"}]}
    with pytest.raises(OperationRefused) as refused:
        secrets_are_references(own(config))
    assert refused.value.details["field"].endswith("servers[0].api_key")
