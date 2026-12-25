"""A connector redeems the proof of its own running call, end to end (ARBORA-FLEET-R103.2)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from arbora.api.http.approval_redeem import mount_approval_redeem_route
from arbora.security import connector_identity
from tests.fleet.test_approval_proof import Host, _entry
from tests.identity._bearer_fixture import JWKS, mint
from tests.security.test_connector_identity import _token

pytestmark = pytest.mark.spec("ARBORA-FLEET-R103.2")

AUDIENCE = "redeem"


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> Host:
    async def download(_issuer: Any) -> Any:
        return JWKS

    monkeypatch.setattr(connector_identity, "_download", download)
    return Host()


async def _post(host: Host, body: Any, token: str | None) -> httpx.Response:
    app = FastAPI()
    mount_approval_redeem_route(
        app, digest="d1", identities=host.proofs.identities, proofs=host.proofs
    )
    headers = {} if token is None else {"authorization": f"Bearer {token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://door") as http:
        return await http.post("/ops/approvals.redeem", json=body, headers=headers)


def _workload(name: str = "files", **changes: Any) -> str:
    return _token(sub=_entry(name).subject, aud=[AUDIENCE], **changes)


def _body(reference: str) -> dict[str, Any]:
    return {**json.loads(reference), "redemption_id": "try-1"}


async def test_the_connector_of_the_call_gets_one_answer(host: Host) -> None:
    async with host.opened() as reference:
        first = await _post(host, _body(reference), _workload())
        again = await _post(host, _body(reference), _workload())
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    assert first.json()["result"] == {
        "verdict": "approved",
        "approval_id": "action_approval:1",
        "redemption_id": "try-1",
        "approver": "usr:ada",
        "person": "person-7",
        "own_approval": False,
        "sole_approver_in_person": False,
        "standing_approval": False,
    }
    assert again.json()["error"]["code"] == "APPROVAL_REQUIRED"


async def test_a_refusal_says_nothing_about_another_approval(host: Host) -> None:
    async with host.opened() as reference:
        known, unknown = _body(reference), _body(reference)
        unknown["approval_id"] = "action_approval:none"
        answers = [
            (await _post(host, body, _workload("mail"))).json()
            for body in (known, unknown, {"approval_id": "action_approval:1"})
        ]
        served = await _post(host, known, _workload())
    for answer in answers:
        for part in ("meta", "error"):
            answer[part].pop("request_id", None)
    assert answers[0] == answers[1] == answers[2]
    assert served.status_code == 200, "a foreign request uses nothing up"


async def test_only_the_token_of_a_workload_opens_the_route(host: Host) -> None:
    async with host.opened() as reference:
        for token in (
            None,
            mint(),  # a signed-in caller of the other doors
            _workload("default"),
            _token(sub=_entry().subject, aud=[AUDIENCE, "another"]),
        ):
            answer = await _post(host, _body(reference), token)
            assert answer.status_code == 401
            assert answer.json()["error"]["code"] == "UNAUTHENTICATED"


async def test_a_body_that_is_too_large_is_refused(host: Host) -> None:
    answer = await _post(host, {"approval_id": "x" * 20_000}, _workload())
    assert answer.json()["error"]["code"] == "APPROVAL_REQUIRED"


async def test_a_redemption_in_parallel_with_the_end_of_the_call(host: Host) -> None:
    async def call() -> str:
        async with host.opened() as reference:
            pending.append(
                asyncio.create_task(_post(host, _body(reference), _workload()))
            )
            await asyncio.sleep(0)
        return reference

    pending: list[asyncio.Task[httpx.Response]] = []
    reference = await call()
    raced = await pending[0]
    late = await _post(host, _body(reference), _workload())
    assert raced.json().get("error", {}).get("code") == "APPROVAL_REQUIRED"
    assert late.json()["error"]["code"] == "APPROVAL_REQUIRED"
    assert host.engine.proof()["status"] != "active"
