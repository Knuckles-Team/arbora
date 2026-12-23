"""Who writes the time of a person's tokens, and where (ARBORA-IDENTITY-R055)."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.identity.engine import IdentityUnavailable
from arbora.identity.token_cutoffs import CutoffAdmin, TokenCutoffs
from arbora.security.token_age import ALWAYS, Cutoff

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R055")


class Store:
    """The engine's key-value records, as its contract answers them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.held: dict[str, dict[str, Any]] = {}
        self.asked: list[dict[str, Any]] = []
        self.between: Any = None
        monkeypatch.setattr("medulla.generated.storage.send_kv_get", self.get)
        monkeypatch.setattr("medulla.generated.storage.send_kv_cas", self.cas)

    async def get(self, _client: Any, params: dict[str, Any], _graph: str) -> Any:
        self.asked.append(params)
        return SimpleNamespace(payload=self.held.get(params["key"]))

    async def cas(self, _client: Any, params: dict[str, Any], _graph: str) -> Any:
        self.asked.append(params)
        if self.between is not None:
            self.between, other = None, self.between
            other()
        version = self.held.get(params["key"], {"version": 0})["version"]
        swapped = params["expected_version"] == version
        if swapped:
            version += 1
            self.held[params["key"]] = {"value": params["new"], "version": version}
        return SimpleNamespace(payload={"swapped": swapped, "version": version})


class Admin:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def identity(
        self, _client: Any, _claims: Any, family: str, op: str, *_: Any, **__: Any
    ) -> str:
        self.calls.append((family, op))
        return "done"


def _cutoffs(process: Any = lambda: {"principal": "arbora"}) -> TokenCutoffs:
    async def connect() -> Any:
        return SimpleNamespace(use_verified_context=nullcontext)

    return TokenCutoffs(connect, "main", process)


def _change(admin: CutoffAdmin, family: str, op: str, **request: Any) -> Any:
    return asyncio.run(admin.identity(None, {}, family, op, request, expect="done"))


@pytest.mark.parametrize(
    ("family", "op", "request_"),
    [
        ("user", "set_status", {"principal_id": "usr:1", "status": "disabled"}),
        ("access", "change_user_role", {"principal_id": "usr:1", "change": "remove"}),
        ("access", "change_membership", {"principal_id": "usr:1", "change": "remove"}),
    ],
)
def test_a_lost_right_ends_the_earlier_tokens_first(
    family: str, op: str, request_: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, admin, cutoffs = Store(monkeypatch), Admin(), _cutoffs()
    monkeypatch.setattr("time.time", lambda: 1_000.0)
    assert _change(CutoffAdmin(admin, cutoffs), family, op, **request_) == "done"
    assert asyncio.run(cutoffs.read("usr:1")) == Cutoff(tokens=1_000, roles=1_000)
    assert admin.calls == [(family, op)]
    assert all(asked["shared"] is False for asked in store.asked)


def test_the_end_of_all_sessions_takes_no_right(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, cutoffs = Store(monkeypatch), _cutoffs()
    monkeypatch.setattr("time.time", lambda: 1_000.0)
    _change(CutoffAdmin(Admin(), cutoffs), "session", "revoke_all", id="usr:1")
    assert asyncio.run(cutoffs.read("usr:1")).refuses({"iat": 900})
    assert asyncio.run(cutoffs.signed_out_everywhere_at("usr:1")) == 1_000
    assert asyncio.run(cutoffs.rights_lost_at("usr:1")) is None
    assert asyncio.run(cutoffs.signed_out_everywhere_at("usr:2")) is None
    store.held["usr:1"] = {"value": b"damaged", "version": 1}
    with pytest.raises(IdentityUnavailable):
        asyncio.run(cutoffs.signed_out_everywhere_at("usr:1"))


@pytest.mark.parametrize(
    ("family", "op", "request_"),
    [
        ("user", "set_status", {"principal_id": "usr:1", "status": "active"}),
        ("access", "change_user_role", {"principal_id": "usr:1", "change": "assign"}),
        ("access", "change_membership", {"principal_id": "usr:1", "change": "add"}),
        ("user", "get", {"id": "usr:1"}),
    ],
)
def test_nothing_ends_when_nothing_is_taken(
    family: str, op: str, request_: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, admin = Store(monkeypatch), Admin()
    _change(CutoffAdmin(admin, _cutoffs()), family, op, **request_)
    assert store.asked == [] and admin.calls == [(family, op)]


def test_a_damaged_record_refuses_and_does_not_stop_a_lock_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, admin, cutoffs = Store(monkeypatch), Admin(), _cutoffs()
    store.held["usr:1"] = {"value": b"damaged", "version": 1}
    with pytest.raises(IdentityUnavailable):
        asyncio.run(cutoffs.read("usr:1"))
    off = {"principal_id": "usr:1", "status": "disabled"}
    assert _change(CutoffAdmin(admin, cutoffs), "user", "set_status", **off) == "done"
    assert asyncio.run(cutoffs.rights_lost_at("usr:1"))


def test_a_store_that_refuses_writes_does_not_stop_a_lock_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, admin = Store(monkeypatch), Admin()

    def refuse() -> None:
        raise RuntimeError("read only")

    store.between = refuse
    off = {"principal_id": "usr:1", "status": "disabled"}
    with pytest.raises(IdentityUnavailable, match="the right is taken"):
        _change(CutoffAdmin(admin, _cutoffs()), "user", "set_status", **off)
    assert admin.calls == [("user", "set_status")]


def test_a_call_that_names_nobody_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    Store(monkeypatch)
    with pytest.raises(KeyError):
        _change(CutoffAdmin(Admin(), _cutoffs()), "session", "revoke_all")


def test_two_writers_at_once_lose_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    store, cutoffs = Store(monkeypatch), _cutoffs()
    assert asyncio.run(cutoffs.read("usr:1")) == ALWAYS

    def another() -> None:
        store.held["usr:1"] = {"value": b'{"roles": 900}', "version": 1}

    store.between = another
    asyncio.run(cutoffs.move("usr:1", Cutoff(tokens=1_000)))
    assert asyncio.run(cutoffs.read("usr:1")) == Cutoff(tokens=1_000, roles=900)
