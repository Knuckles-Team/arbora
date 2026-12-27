"""Arbora approves in the place of a person who switched that on (ARBORA-OPS-R918.29).

A served arbora, its engine, a provider and a connector that destroys. The connector shares
a key with arbora and takes a call only with a voucher, which says that nobody looked.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from arbora.access.bypass import BYPASS_FILE, Allowance, write_bypass
from arbora.access.bypass_switch import EVERY_SESSION, BypassSwitch
from arbora.api.ops.approval_ports import ProcessKeyValues, ProcessSwitches
from tests import test_real_boot
from tests._boot_wiping_connector import KEY, MONEY, WAITS_S
from tests.access.bypass_support import forbid
from tests.access.bypass_support import read_as_test_owner as read
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    TENANT_GRAPH,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    PAGE_CLIENT,
    TENANT,
    _booted_stack,
    _wait,
    pytestmark,
)
from tests.test_real_boot_connector_approval import once, refusal
from tests.test_real_boot_governance import PERSON_ROLES, Door, _write_rule

__all__ = ["pytestmark"]

WIPING = ("_boot_wiping_connector.py", *FIXTURES[0][1:])
#: The second person that ``enter_people`` enters.
PERSON = "usr:person-1"
HOUR_MS = 3_600_000
#: Arbora marks what a person switched on with a key made from this one.
SEAL = b"s" * 32


def _switched(
    person: BypassSwitch, allowed: Allowance, session: str, lasts_ms: int
) -> Any:
    return asyncio.run(person.on(allowed, PERSON, session, lasts_ms))


class Switch:
    """What root allows in the folder of this test, and what the person switches on.

    ``tests/identity/test_bypass_real_boot.py`` does the second part at the page.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.stack: dict[str, Any] = {}

    def allow(self, lasts_ms: int = HOUR_MS) -> None:
        self.off()
        now = int(time.time() * 1000)
        people, clients = (PERSON,), (PAGE_CLIENT,)
        held = Allowance(TENANT, people, clients, HOUR_MS, now - 1, now + lasts_ms)
        write_bypass(self.folder, held)
        (self.folder / BYPASS_FILE).chmod(0o444)
        self.folder.chmod(0o555)

    def _sender(self, tenant: str) -> Any:
        return ProcessKeyValues(Runtime(self.stack), TENANT_GRAPH, tenant).send

    def on(self, lasts_ms: int = HOUR_MS, session: str = EVERY_SESSION) -> None:
        self.allow()
        rows = ProcessSwitches(self._sender)
        person = BypassSwitch(self.folder, rows, SEAL, read=read)
        allowed = person.allowed(TENANT, PERSON)
        assert allowed is not None
        assert _switched(person, allowed, session, lasts_ms)

    def off(self) -> None:
        forbid(self.folder)


def _wanted(path: str, tool: str) -> dict[str, Any]:
    arguments = {"server": CONNECTOR, "tool": tool, "arguments": {"path": path}}
    return {**arguments, "require_plan": True}


class Host:
    """The booted stack, the switch, and the person whose it is."""

    def __init__(self, held: dict[str, Any], switch: Switch) -> None:
        self.held, self.switch = held, switch

    def person(self, name: str = AGENT, client: str = PAGE_CLIENT) -> Door:
        def token() -> str:
            roles = PERSON_ROLES
            return str(self.held["issuer"].token(name, roles=roles, client=client))

        return Door(self.held, token)

    def ask(self, path: str, door: Door | None = None, tool: str = "wipe") -> Any:
        """A plan for this call, sent back at once by the one who asked."""
        door = door or self.person()
        return self.send(self.plan(path, door, tool), path, door, tool)

    def plan(self, path: str, door: Door, tool: str) -> str:
        preview = refusal(door.post("fleet.call", _wanted(path, tool)))
        return str(preview["details"]["plan_ref"])

    def send(self, plan: str, path: str, door: Door, tool: str) -> Any:
        given = {"Arbora-Plan-Ref": plan, **once()}
        return door.post("fleet.call", _wanted(path, tool), **given)

    def restart(self, stop: Callable[[Any], None] = test_real_boot._terminate) -> None:
        """Arbora starts again, and has read the connector."""
        self.held["restart_arbora"](stop)
        logs = self.held["logs"]
        _wait(self.read, timeout=120, what="the connector", logs=logs)
        _wait(self.is_known, timeout=120, what="its pack", logs=logs)

    def is_known(self) -> bool:
        """Until arbora has read the pack again, a destructive call asks nobody."""
        first = refusal(self.person().post("fleet.call", _wanted("/look", "wipe")))
        known = "plan_ref" in first["details"]
        assert known or first["code"] == "UNAVAILABLE", first
        return known

    def read(self) -> bool:
        wanted = {"server": CONNECTOR, "tool": "runs", "arguments": {}}
        return bool(self.person().post("fleet.call", wanted, **once()).is_success)

    def done(self) -> str:
        """What the connector says that it did, in order: ``runs:/one,/two.``"""
        wanted = {"server": CONNECTOR, "tool": "runs", "arguments": {}}
        answer = self.person().answer("fleet.call", wanted, **once())
        return str(answer["value"]["structuredContent"]["result"])


@contextmanager
def served_with_switch(
    folder: Path,
    config: dict[str, str] | None = None,
    env: Mapping[str, str] = MappingProxyType({}),
) -> Iterator[Host]:
    """The stack with the connector that destroys, and the switch in ``folder``."""
    held: dict[str, Any] = {}

    def prepared(value: dict[str, Any]) -> None:
        held.update(value)
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))
        fleet = value["config_dir"] / "mcp_config.json"
        entries = json.loads(fleet.read_text())
        named = {"voucher_key_ref": "env://BOOT_VOUCHER_KEY", "call_timeout": WAITS_S}
        entries["mcpServers"][CONNECTOR] |= named
        fleet.write_text(json.dumps(entries))

    launcher = str(Path(__file__).with_name("_boot_bypass_arbora.py"))
    switch = Switch(folder)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (WIPING, *FIXTURES[1:]))
        patched.setattr(
            test_real_boot, "ARBORA_ENTRY", (sys.executable, "-P", launcher)
        )
        with _booted_stack(
            before_serve=prepared,
            signer_grants=(f"tenant:{TENANT}",),
            extra_config=config,
            extra_env={
                "BOOT_VOUCHER_KEY": KEY,
                "BOOT_BYPASS_FOLDER": str(folder),
                "ARBORA_PLAN_SEAL_KEY_HEX": SEAL.hex(),
                **env,
            },
        ) as stack:
            switch.stack = held | stack
            yield Host(held | stack, switch)
    switch.off()


@pytest.fixture(scope="module")
def host(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Host]:
    with served_with_switch(tmp_path_factory.mktemp("bypass") / "switch") as made:
        yield made


@pytest.fixture(autouse=True)
def _off_again(host: Host) -> Iterator[None]:
    yield
    host.switch.off()


@pytest.mark.spec("ARBORA-FLEET-R103.7")
def test_a_destructive_tool_runs_once_and_is_recorded_as_approved_by_arbora(
    host: Host,
) -> None:
    waits = refusal(host.ask("/one"))
    assert waits["code"] == "APPROVAL_REQUIRED", waits
    host.switch.on()
    done = host.ask("/one")
    assert done.status_code == 200, f"{done.text}\n{host.held['logs']()}"
    assert host.done() == "runs:/one."
    listed = json.dumps(host.person().answer("approvals.list", {"limit": 20}))
    assert "auto_approved" in listed, listed


def _approved(host: Host, path: str) -> Any:
    """A ``purge`` that waits, and that runs after another person approved it."""
    asks, decides = host.person(), host.person(OWNER)
    plan = host.plan(path, asks, "purge")
    waits = refusal(host.send(plan, path, asks, "purge"))
    assert waits["code"] == "APPROVAL_REQUIRED", waits
    wanted = {"approval_id": waits["details"]["approval_id"]}
    item = decides.answer("approvals.get", wanted)["item"]
    decision = {"decision": "approved", "reason": "looked at the target"}
    decision["plan_digest"] = item["plan_digest"]
    decides.answer("approvals.decide", {**wanted, **decision}, **once())
    return host.send(plan, path, asks, "purge")


@pytest.mark.spec("ARBORA-OPS-R918.58")
def test_a_call_with_a_lost_answer_is_not_repeated_without_a_person(host: Host) -> None:
    host.switch.on()
    assert host.ask("/first", tool="purge").status_code == 200
    lost = refusal(host.ask("/slow", tool="purge"))
    assert lost["code"] in {"INDETERMINATE", "TIMEOUT"}, lost
    host.restart()  # what arbora knows of it is in the engine
    waits = refusal(host.ask("/slow/", tool="purge"))
    assert waits["code"] == "APPROVAL_REQUIRED", f"{waits}\n{host.held['logs']()}"
    assert "Look at the target first" in waits["details"]["next_step"], waits
    # Another tool of the same connector goes on.
    assert host.ask("/other").status_code == 200
    looked = refusal(_approved(host, "/slow/"))
    assert looked["code"] in {"INDETERMINATE", "TIMEOUT"}, looked
    # That one has no answer either, so the next waits again; a quick one closes it.
    assert _approved(host, "/quick").status_code == 200
    assert host.ask("/last", tool="purge").status_code == 200, host.held["logs"]()


def _expired(host: Host) -> Any:
    host.switch.on(lasts_ms=1)
    time.sleep(0.05)
    return host.ask("/no")


def _only_allowed(host: Host) -> Any:
    """What the host allows is not on before the person switches it on."""
    host.switch.allow()
    return host.ask("/no")


def _another_session(host: Host) -> Any:
    """A call of a client is in no session, so a switch for one does not cover it."""
    host.switch.on(session="a2a-context-1")
    return host.ask("/no")


def _operators_rule(host: Host) -> Any:
    """An operator's rule for one person stands above the switch, and so does one for two."""
    kind = f"fleet.call:{CONNECTOR}:wipe"
    asyncio.run(_write_rule(Runtime(host.held), kind, 1))
    waits = refusal(host.ask("/no"))
    assert waits["code"] == "APPROVAL_REQUIRED", waits
    asyncio.run(_write_rule(Runtime(host.held), kind, 2))
    return host.ask("/no")


def _always_ask(host: Host) -> Any:
    env = host.held["env"]
    env["FLEET_ALWAYS_ASK"] = json.dumps({CONNECTOR: "changes"})
    try:
        host.restart()
        return host.ask("/no")
    finally:
        del env["FLEET_ALWAYS_ASK"]
        host.restart()


#: The operator's rule stays, so it comes last.
WAITS: dict[str, Callable[[Host], Any]] = {
    "only allowed": _only_allowed,
    "another session": _another_session,
    "money": lambda host: host.ask("/no", tool=MONEY),
    "untold consequences": lambda host: host.ask("/no", tool="untold"),
    "another client": lambda host: host.ask("/no", host.person(client="other")),
    "another person": lambda host: host.ask("/no", host.person(OWNER)),
    "expired": _expired,
    "always ask": _always_ask,
    "an operator's rule": _operators_rule,
}


@pytest.mark.spec("ARBORA-FLEET-R103.7", "ARBORA-OPS-R918.2.1")
@pytest.mark.parametrize("case", WAITS)
def test_every_other_call_waits_for_a_person(host: Host, case: str) -> None:
    host.switch.on()
    covered = host.ask(f"/{case}")
    assert covered.status_code == 200, f"{covered.text}\n{host.held['logs']()}"
    waits = refusal(WAITS[case](host))
    assert waits["code"] == "APPROVAL_REQUIRED", waits
    assert "/no" not in host.done()
