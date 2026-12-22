"""The broker's directory entry: created once, minimal, and never at somebody's cost."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from arbora.identity import broker_entry, cli
from arbora.identity.broker_token import BrokerUnavailable
from arbora.identity.own_keys import KeyFiles
from arbora.identity.ports import report_broker_entry

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R013.8")
BROKER = "service:fixture-broker"


class Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Directory:
    """The engine's answers for the few operations the commands send."""

    def __init__(self, *, claimed: bool = False) -> None:
        self.claimed = claimed
        self.roles: dict[str, dict[str, Any]] = {}
        self.users: dict[str, dict[str, Any]] = {}
        self.groups: list[dict[str, Any]] = []
        self.fail_on = ""
        self.writes: list[str] = []

    async def identity(
        self,
        _client: Any,
        _claims: Any,
        family: str,
        op: str,
        request: Any = None,
        *,
        expect: str,
    ) -> Any:
        assert expect
        if self.fail_on == op:
            raise Refused("IDENTITY_UNAVAILABLE")
        answer: Callable[[Any], Any] = getattr(self, f"_{family}_{op}")
        return answer(request)

    def _config_initialize(self, _request: Any) -> Any:
        if self.claimed:
            raise Refused("IDENTITY_ALREADY_INITIALIZED")
        self.claimed = True
        return {"principal_id": cli.BOOTSTRAP_PRINCIPAL}

    def _access_list_roles(self, _request: Any) -> Any:
        return list(self.roles.values())

    def _access_list_groups(self, _request: Any) -> Any:
        return self.groups

    def _access_upsert_role(self, request: Any) -> Any:
        self.writes.append("role")
        self.roles[request["role_id"]] = request

    def _user_get(self, request: Any) -> Any:
        if request["id"] not in self.users:
            raise Refused("IDENTITY_NOT_FOUND")
        return self.users[request["id"]]

    def _user_create(self, request: Any) -> Any:
        if any(u["username"] == request["username"] for u in self.users.values()):
            raise Refused("IDENTITY_COLLISION")
        self.writes.append("user")
        self.users[request["principal_id"]] = {
            **request,
            "status": "active",
            "source": "local",
        }


def _environment(
    directory: Directory,
    tmp_path: Path,
    broker: Callable[[], Awaitable[str | None]] | None = None,
) -> cli.Environment:
    async def configured() -> str | None:
        return BROKER

    return cli.Environment(
        admin=directory,
        client=object(),
        claims={},
        keys=lambda: KeyFiles(tmp_path / "ring"),
        prompt_password=lambda: "typed-at-the-prompt",
        broker=broker or configured,
    )


def _claim(directory: Directory, tmp_path: Path) -> dict[str, Any]:
    return asyncio.run(cli.claim(_environment(directory, tmp_path), "root"))


def _register(directory: Directory, tmp_path: Path) -> dict[str, Any]:
    return asyncio.run(cli.register_broker(_environment(directory, tmp_path)))


def test_claim_registers_the_broker_with_the_one_right(tmp_path: Path) -> None:
    directory = Directory()
    assert _claim(directory, tmp_path)["broker"] == "registered"
    entry = directory.users[BROKER]
    assert entry["kind"] == "service" and entry["roles"] == [broker_entry.BROKER_ROLE]
    assert "password" not in entry
    role = directory.roles[broker_entry.BROKER_ROLE]
    assert role["scopes"] == ["identity:authenticate"] and role["graph_grants"] == []

    directory.writes.clear()
    with pytest.raises(cli.CommandRefused) as refused:
        _claim(directory, tmp_path)
    assert refused.value.code == "CLAIM_ALREADY_DONE"
    assert _register(directory, tmp_path) == {"broker": BROKER, "created": False}
    assert directory.writes == []


@pytest.mark.parametrize("step", ["list_roles", "upsert_role", "get", "create"])
def test_the_next_claim_completes_one_that_stopped(tmp_path: Path, step: str) -> None:
    directory = Directory()
    directory.fail_on = step
    with pytest.raises(cli.CommandRefused) as stopped:
        _claim(directory, tmp_path)
    assert stopped.value.code == "BROKER_NOT_REGISTERED"
    assert "the store is claimed" in stopped.value.detail
    directory.fail_on = ""
    done = _claim(directory, tmp_path)
    assert (done["completed"], done["administrator"]) == (
        "broker",
        "unchanged; the name and password given now were not used",
    )
    assert BROKER in directory.users


def _taken(directory: Directory, **changes: Any) -> None:
    directory.users[BROKER] = {
        "principal_id": BROKER,
        "username": "somebody",
        "kind": "service",
        "status": "active",
        "source": "local",
        "roles": [broker_entry.BROKER_ROLE],
        **changes,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "human"},
        {"roles": ["admin"]},
        {"roles": [broker_entry.BROKER_ROLE, "admin"]},
        {"status": "disabled"},
        {"has_password": True},
        {"totp_enrolled": True},
        {"recovery_codes_left": 3},
        {"is_bootstrap": True},
        {"source": "oidc"},
    ],
)
def test_an_account_of_somebody_else_refuses_and_stays(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    directory = Directory(claimed=True)
    _register(directory, tmp_path)
    _taken(directory, **changes)
    before = dict(directory.users[BROKER])
    directory.writes.clear()
    with pytest.raises(cli.CommandRefused) as refused:
        _register(directory, tmp_path)
    assert refused.value.code == "BROKER_NAME_TAKEN"
    assert directory.users[BROKER] == before and directory.writes == []


def test_a_group_or_a_wider_role_refuses(tmp_path: Path) -> None:
    directory = Directory(claimed=True)
    _register(directory, tmp_path)
    directory.groups = [{"group_id": "staff", "members": [BROKER]}]
    with pytest.raises(cli.CommandRefused, match="BROKER_NAME_TAKEN"):
        _register(directory, tmp_path)

    wider = Directory(claimed=True)
    wider.roles[broker_entry.BROKER_ROLE] = {
        "role_id": broker_entry.BROKER_ROLE,
        "scopes": ["identity:authenticate", "identity:admin"],
        "graph_grants": [],
    }
    with pytest.raises(cli.CommandRefused, match="BROKER_ROLE_DIFFERS"):
        _register(wider, tmp_path)
    assert wider.writes == []


def test_a_taken_username_refuses(tmp_path: Path) -> None:
    directory = Directory(claimed=True)
    _register(directory, tmp_path)
    entry = directory.users.pop(BROKER)
    directory.users["usr:other"] = {**entry, "principal_id": "usr:other"}
    with pytest.raises(cli.CommandRefused, match="BROKER_NAME_TAKEN"):
        _register(directory, tmp_path)


def test_without_a_broker_claim_says_so_and_the_command_refuses(tmp_path: Path) -> None:
    async def none() -> None:
        return None

    directory = Directory()
    env = _environment(directory, tmp_path, none)
    assert asyncio.run(cli.claim(env, "root"))["broker"] == "not configured"
    with pytest.raises(cli.CommandRefused, match="BROKER_NOT_CONFIGURED"):
        asyncio.run(cli.register_broker(env))


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (Refused("IDENTITY_NOT_FOUND"), "has no entry"),
        (Refused("IDENTITY_NOT_AUTHORIZED"), "IDENTITY_NOT_AUTHORIZED"),
        ({"principal_id": BROKER, "kind": "human"}, "another account"),
        (Refused("IDENTITY_NOT_INITIALIZED"), ""),
        (
            {
                "principal_id": BROKER,
                "kind": "service",
                "status": "active",
                "source": "local",
                "roles": [broker_entry.BROKER_ROLE],
            },
            "",
        ),
    ],
)
def test_the_start_names_the_missing_entry_and_the_command(
    caplog: pytest.LogCaptureFixture, answer: Any, said: str
) -> None:
    async def read(principal: str) -> Any:
        assert principal == BROKER
        if isinstance(answer, Exception):
            raise answer
        return answer

    with caplog.at_level(logging.WARNING):
        asyncio.run(broker_entry.report_missing_entry(read, BROKER))
    assert (said in caplog.text) if said else not caplog.records
    if said:
        assert broker_entry.REGISTER_COMMAND in caplog.text


def test_the_start_goes_on_while_the_broker_has_no_token_and_checks_with_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    down = True

    async def broker() -> dict[str, Any]:
        if down:
            raise BrokerUnavailable
        return {"principal": BROKER}

    async def connect() -> object:
        return object()

    def start() -> None:
        asyncio.run(report_broker_entry(broker, Directory(claimed=True), connect, dict))

    with caplog.at_level(logging.WARNING):
        start()
        assert not caplog.records
        down = False
        start()
    assert "has no entry" in caplog.text
