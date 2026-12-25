"""Arbora approves in the place of one person who switched that on (ARBORA-OPS-R918.29).

A served arbora, its engine, a provider and a connector that destroys. The connector shares
a key with arbora and takes a call only with a voucher, which says that nobody looked.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.access.bypass import BYPASS_FILE, Bypass, remove_bypass, write_bypass
from tests import test_real_boot
from tests._boot_wiping_connector import KEY, MONEY
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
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


class Switch:
    """What ``arbora-identity bypass`` does as root, in the folder of this test."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def on(self, lasts_ms: int = HOUR_MS) -> None:
        self.off()
        now = int(time.time() * 1000)
        held = Bypass(TENANT, PERSON, (PAGE_CLIENT,), now - 1, now + lasts_ms)
        write_bypass(self.folder, held)
        (self.folder / BYPASS_FILE).chmod(0o444)
        self.folder.chmod(0o555)

    def off(self) -> None:
        if self.folder.exists():
            self.folder.chmod(0o755)
        remove_bypass(self.folder)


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
        arguments = {"server": CONNECTOR, "tool": tool, "arguments": {"path": path}}
        wanted = {**arguments, "require_plan": True}
        plan = refusal(door.post("fleet.call", wanted))["details"]["plan_ref"]
        return door.post("fleet.call", wanted, **{"Arbora-Plan-Ref": plan}, **once())

    def restart(self) -> None:
        """Arbora starts again, and has read the connector."""
        self.held["restart_arbora"]()
        _wait(self.read, timeout=120, what="the connector", logs=self.held["logs"])

    def read(self) -> bool:
        wanted = {"server": CONNECTOR, "tool": "runs", "arguments": {}}
        return bool(self.person().post("fleet.call", wanted, **once()).is_success)

    def done(self) -> str:
        """What the connector says that it did, in order: ``runs:/one,/two.``"""
        wanted = {"server": CONNECTOR, "tool": "runs", "arguments": {}}
        answer = self.person().answer("fleet.call", wanted, **once())
        return str(answer["value"]["structuredContent"]["result"])


@pytest.fixture(scope="module")
def host(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Host]:
    folder = tmp_path_factory.mktemp("bypass") / "switch"
    held: dict[str, Any] = {}

    def prepared(value: dict[str, Any]) -> None:
        held.update(value)
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))
        fleet = value["config_dir"] / "mcp_config.json"
        entries = json.loads(fleet.read_text())
        named = {"voucher_key_ref": "env://BOOT_VOUCHER_KEY"}
        entries["mcpServers"][CONNECTOR] |= named
        fleet.write_text(json.dumps(entries))

    launcher = str(Path(__file__).with_name("_boot_bypass_arbora.py"))
    switch = Switch(folder)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (WIPING, *FIXTURES[1:]))
        patched.setattr(test_real_boot, "ARBORA_ENTRY", (sys.executable, launcher))
        with _booted_stack(
            before_serve=prepared,
            signer_grants=(f"tenant:{TENANT}",),
            extra_env={"BOOT_VOUCHER_KEY": KEY, "BOOT_BYPASS_FOLDER": str(folder)},
        ) as stack:
            yield Host(held | stack, switch)
    switch.off()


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


def _expired(host: Host) -> Any:
    host.switch.on(lasts_ms=1)
    time.sleep(0.05)
    return host.ask("/no")


def _two_people(host: Host) -> Any:
    kind = f"fleet.call:{CONNECTOR}:wipe"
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


#: The rule for two people stays, so it comes last.
WAITS: dict[str, Callable[[Host], Any]] = {
    "money": lambda host: host.ask("/no", tool=MONEY),
    "another client": lambda host: host.ask("/no", host.person(client="other")),
    "another person": lambda host: host.ask("/no", host.person(OWNER)),
    "expired": _expired,
    "always ask": _always_ask,
    "two people": _two_people,
}


@pytest.mark.spec("ARBORA-FLEET-R103.7")
@pytest.mark.parametrize("case", WAITS)
def test_every_other_call_waits_for_a_person(host: Host, case: str) -> None:
    host.switch.on()
    covered = host.ask(f"/{case}")
    assert covered.status_code == 200, f"{covered.text}\n{host.held['logs']()}"
    waits = refusal(WAITS[case](host))
    assert waits["code"] == "APPROVAL_REQUIRED", waits
    assert "/no" not in host.done()
