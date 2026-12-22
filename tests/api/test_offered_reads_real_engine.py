"""Each read that arbora offers answers on a real engine (ARBORA-OPS-R931).

The registry is the list. Every read is called once with its own example, so an
operation that its owner does not serve yet cannot be offered unnoticed. A refusal for
another reason, such as a record that does not exist, is an answer.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from arbora.api.mcp.examples import example_params
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, Surface
from tests.test_real_boot import _booted_stack, pytestmark

__all__ = ["pytestmark"]


def _unserved(reply: httpx.Response) -> str:
    """Why the reply says that nobody serves the operation, or an empty text."""
    try:
        error = reply.json().get("error") or {}
    except ValueError:
        return f"HTTP {reply.status_code} without a JSON answer"
    details = error.get("details") or {}
    if details.get("spec_row"):
        return f"{error.get('code')}: waits on {details['spec_row']}"
    if error.get("code") in {"UNKNOWN_OP", "UNKNOWN_METHOD", "METHOD_NOT_YET_SERVED"}:
        return str(error["code"])
    return ""


async def _ask_all(stack: dict[str, Any], reads: list[Any]) -> dict[str, str]:
    slots = asyncio.Semaphore(4)
    headers = {"Authorization": f"Bearer {stack['token']}"}
    async with httpx.AsyncClient(
        base_url=stack["base_url"], headers=headers, timeout=60
    ) as client:

        async def ask(op: Any) -> tuple[str, str]:
            async with slots:
                try:
                    reply = await client.post(
                        f"/api/v1/ops/{op.id}", json=example_params(op)
                    )
                except httpx.TimeoutException:
                    return str(op.id), "no answer in 60 seconds"
            return str(op.id), _unserved(reply)

        return dict(await asyncio.gather(*(ask(op) for op in reads)))


@pytest.mark.spec("ARBORA-OPS-R931")
def test_every_offered_read_answers_on_a_real_engine() -> None:
    reads = [
        op
        for op in get_registry()
        if op.effect is Effect.READ and Surface.HTTP in op.surfaces
    ]
    assert len(reads) > 500
    roles = tuple(sorted({scope for op in reads for scope in op.scopes}))
    with _booted_stack(extra_token_roles=roles) as stack:
        answers = asyncio.run(_ask_all(stack, reads))
    assert {op_id: why for op_id, why in answers.items() if why} == {}
