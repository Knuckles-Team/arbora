"""A run whose memory is not there goes on and says why (ARBORA-FLEET-R170.6).

One arbora without an embedding model, and one where nobody signs in.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from arbora.core.kept_text import DELETED
from tests._boot_embeddings import embeddings
from tests.test_ecosystem_memory_served import (
    TITLE,
    _asking,
    _has_read_the_notice,
    _message,
    _post,
    _run,
    _token,
    _told,
)
from tests.test_real_anonymous_boot import _agent_is_set_up, anonymous_boot
from tests.test_real_boot import _booted_stack, pytestmark
from tests.test_real_boot_second_try import _agents_published

__all__ = ["pytestmark"]


@pytest.fixture(scope="module")
def without_a_model() -> Iterator[dict[str, Any]]:
    with _booted_stack(signer_grants=("tenant:boot",)) as booted:
        _agents_published(booted)
        yield booted


@pytest.mark.spec("ARBORA-FLEET-R170.6")
def test_without_an_embedding_model_the_run_goes_on_and_says_so(
    without_a_model: dict[str, Any],
) -> None:
    stack, ada = without_a_model, f"ada-{uuid.uuid4().hex[:8]}"
    text = _asking("which beverage should I order")
    _run(stack, ada, text)
    told = _told(stack, text)
    assert TITLE not in told
    assert "Not available in this run: the memory of earlier work" in told
    assert "The operator has to serve an embedding model" in told
    _has_read_the_notice(stack, ada)
    token = _token(stack, ada)
    kept = _post(stack, token, "memories.keep", {"text": "I like tea"})
    if kept.status_code == 428:
        plan = {"Arbora-Plan-Ref": kept.json()["error"]["details"]["plan_ref"]}
        kept = _post(stack, token, "memories.keep", {"text": "I like tea"}, **plan)
    assert kept.status_code == 503, kept.text
    assert "The operator has to serve an embedding model" in kept.text


@pytest.fixture(scope="module")
def nobody_signs_in(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[dict[str, Any]]:
    root = tmp_path_factory.mktemp("memory-without-sign-in")
    with embeddings() as model, anonymous_boot(root, engine_env=model) as stack:
        _agent_is_set_up(stack)
        yield stack


def _value(stack: dict[str, Any], op_id: str, **params: Any) -> Any:
    """A call of the local person, with their yes where a preview asks for it."""
    url = f"{stack['url']}/api/v1/ops/{op_id}"
    headers = {**stack["proof"], "Idempotency-Key": uuid.uuid4().hex}
    with httpx.Client(trust_env=False, timeout=120, headers=headers) as client:
        answer = client.post(url, json=params)
        if answer.status_code == 428:
            plan = answer.json()["error"]["details"]["plan_ref"]
            answer = client.post(url, json=params, headers={"Arbora-Plan-Ref": plan})
    assert answer.status_code == 200, answer.text
    return answer.json()["result"]["value"]


def _chat(stack: dict[str, Any], text: str) -> str:
    """One message as the chat page sends it; what the model was given for it."""
    asked = {"message": _message(text, {})}
    answer = httpx.post(
        f"{stack['url']}/a2a",
        json={"jsonrpc": "2.0", "id": "1", "method": "message/stream", "params": asked},
        headers={**stack["proof"], "Idempotency-Key": uuid.uuid4().hex},
        timeout=120,
        trust_env=False,
    )
    assert '"completed"' in answer.text, answer.text[-1500:]
    rows = (stack["root"] / "model-requests.jsonl").read_text().splitlines()
    told = [row for row in map(json.loads, rows) if text in json.dumps(row["user"])]
    return json.dumps(told[0]["user"])


@pytest.mark.spec("ARBORA-FLEET-R170.15")
def test_without_sign_in_the_author_is_stated_and_marked_so(
    nobody_signs_in: dict[str, Any],
) -> None:
    stack = nobody_signs_in
    assert _value(stack, "memories.keep", text="I like tea")["kept"] is False
    assert _value(stack, "memories.keep", text="I like tea")["kept"] is True
    assert "I like tea" in _chat(stack, _asking("which beverage should I order"))
    kept = _value(stack, "memories.list")["memories"]
    assert len(kept) == 3  # with the result of the first greeting
    by = {one["about"]: one["author"] for one in kept}
    assert by["statement"] == {"kind": "person"}
    assert by["result of a run"]["kind"] == "agent"
    assert by["result of a run"]["verified"] is False
    for one in kept:
        gone = _value(stack, "memories.delete", memory_id=one["memory_id"])
        assert gone["afterwards"] == DELETED
    assert _value(stack, "memories.recall", request="tea")["memories"] == []
