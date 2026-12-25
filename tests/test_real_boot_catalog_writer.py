"""Who states the packs of the connectors at the real engine (ARBORA-FLEET-R041.17.12).

The statement decides which tools arbora serves, so it belongs to arbora's own process
alone. Four ways lead to it: the operator's one-shot command, the start, a server that a
person registers, and a connector that is read anew. Each process of the stack notes under
which claims the statement left it (``_boot_catalog_writes``), and the engine says which
role it holds for that principal.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.mcp_server.process_identity import role_name
from arbora.security.role_rights import ADMINISTRATOR, PERSON, role_rights
from arbora.security.scope_registry import scope_classes
from tests import test_real_boot as boot
from tests.access.test_approval_decision_real_engine import Runtime
from tests.test_real_boot_external import _boot_root, _manage, _registry_bound
from tests.test_real_boot_withdrawn_tool import COUNTED, Engine

pytestmark = boot.pytestmark

HOOK = Path(__file__).with_name("_boot_catalog_writes.py")
LATE = ("_boot_late_connector.py", "boot_late_mcp", "boot-late-mcp")
LATE_NAME = "boot-late"
COMMAND = "arbora-production-ops"
SERVED = "arbora"
#: An onboarding pass on a loaded host, with its pauses.
STATED_WITHIN_S = 300.0


class Notes:
    """What the processes of the stack noted, oldest first."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        (folder / "sitecustomize.py").write_bytes(HOOK.read_bytes())

    def path(self) -> str:
        return os.pathsep.join(
            filter(None, (str(self._folder), os.environ.get("PYTHONPATH")))
        )

    def rows(self) -> list[dict[str, Any]]:
        file = self._folder / "catalog-writes.jsonl"
        lines = file.read_text().splitlines() if file.exists() else []
        return [json.loads(line) for line in lines]

    def after(self, seen: int, connector: str, logs: Callable[[], str]) -> Any:
        """The first statement about ``connector`` that came after ``seen`` notes."""
        deadline = time.monotonic() + STATED_WITHIN_S
        while time.monotonic() < deadline:
            for row in self.rows()[seen:]:
                if connector in row["connectors"]:
                    return row
            time.sleep(1.0)
        raise AssertionError(f"nobody stated {connector}: {self.rows()}\n{logs()}")


def _allow_import(setup: dict[str, Any]) -> None:
    """The operator admits the import of the late connector, as of the other two."""
    path = setup["config_dir"] / "action_policy.json"
    policy = json.loads(path.read_text())
    rule = {"kind": "connector_pack_import", "target": LATE_NAME}
    policy["rules"].insert(0, {**rule, "tier": "auto_notify"})
    path.write_text(json.dumps(policy))


@pytest.fixture(scope="module")
def notes(tmp_path_factory: pytest.TempPathFactory) -> Notes:
    return Notes(tmp_path_factory.mktemp("catalog-writes"))


@pytest.fixture(scope="module")
def stack(notes: Notes) -> Iterator[dict[str, Any]]:
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("PYTHONPATH", notes.path())
        patched.setattr(boot, "BOOT_TIMEOUT_S", 480.0)
        patched.setattr(boot, "FIXTURES", (COUNTED, *boot.FIXTURES[1:]))
        with boot._booted_stack(
            extra_token_roles=("fleet:control",),
            private_root=_boot_root(),
            before_serve=_allow_import,
        ) as booted:
            asyncio.run(_registry_bound(booted))
            yield booted


def _as_person(stack: dict[str, Any], role: str) -> dict[str, Any]:
    """The stack for a person with this role, whom the provider's groups gave it."""
    groups = (boot.ADMINISTRATORS,) if role == ADMINISTRATOR else ()
    rights = role_rights(list(get_registry()), scope_classes())[role]
    token = stack["mint"](
        f"a-{role}", roles=(*groups, *rights), session_ref=uuid.uuid4().hex
    )
    return {**stack, "token": token}


def _do(stack: dict[str, Any], role: str, op: str, params: dict[str, Any]) -> Any:
    return asyncio.run(_manage(_as_person(stack, role), op, params))


def _read_anew(stack: dict[str, Any], connector: str) -> None:
    op, params = "fleet.catalog.refresh", {"servers": [connector]}
    done = _do(stack, ADMINISTRATOR, op, params)
    assert done["ok"] is True, f"{done}\n{stack['logs']()}"


async def _role_of(stack: dict[str, Any], principal: str) -> str | None:
    runtime = Runtime(stack)
    async with runtime.as_principal(boot.PROCESS_SUBJECT, "security:admin") as client:
        return role_name(await client.consensus.get_identity(principal))


async def _entries(stack: dict[str, Any], op: str) -> list[str]:
    runtime, scopes = Runtime(stack), (*boot.ROLES, "audit:operator")
    async with runtime.as_principal(boot.PROCESS_SUBJECT, *scopes) as client:
        page = await client.admin.audit_list(chain="graph", op=op)
    return [str(record["event_line"]) for record in page["records"]]


@pytest.fixture(scope="module")
def late(stack: dict[str, Any]) -> Iterator[str]:
    """The late connector: its release is recorded, and arbora does not know it yet."""
    root = stack["diagnostics"].root / "late"
    site = root / "site"
    site.mkdir(parents=True)
    wheels = boot._build_fixture_wheels(root, (LATE,))
    boot._install_fixture_wheels(wheels, site)
    boot._record_from_index(Path(stack["socket_path"]), stack["secret"], wheels)
    port = boot._free_port()
    env = {"PATH": os.environ["PATH"], "HOME": str(root), "PYTHONPATH": str(site)}
    process = subprocess.Popen([sys.executable, "-m", LATE[1], str(port)], env=env)
    try:
        boot._wait(lambda: boot._listening(port), timeout=60, what=LATE_NAME)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        boot._terminate(process)


def _by_the_process(stack: dict[str, Any], row: dict[str, Any], command: str) -> None:
    assert row["command"] == command, row
    assert (row["agent"], row["principal"]) == (boot.PROCESS_SUBJECT,) * 2, row
    assert row["failed"] == "", f"{row}\n{stack['logs']()}"
    assert asyncio.run(_role_of(stack, row["agent"])) == "System"


@pytest.mark.spec("ARBORA-FLEET-R041.17.12")
def test_the_one_shot_command_states_the_packs_as_the_process(
    stack: dict[str, Any], notes: Notes
) -> None:
    row = notes.after(0, boot.CONNECTOR, stack["logs"])
    _by_the_process(stack, row, COMMAND)


@pytest.mark.spec("ARBORA-FLEET-R041.17.12")
def test_the_start_states_a_changed_pack_as_the_process(
    stack: dict[str, Any], notes: Notes
) -> None:
    seen = len(notes.rows())

    def change_meanwhile(process: Any) -> None:
        boot._terminate(process)
        asyncio.run(Engine(stack).publish(grave=("one",)))

    stack["restart_arbora"](change_meanwhile)
    _by_the_process(stack, notes.after(seen, boot.CONNECTOR, stack["logs"]), SERVED)


@pytest.mark.spec("ARBORA-FLEET-R041.17.12")
def test_what_an_administrator_registers_is_stated_by_the_process(
    stack: dict[str, Any], notes: Notes, late: str
) -> None:
    asyncio.run(_registry_bound(stack))
    seen = len(notes.rows())
    wanted = {"url": late, "allowed_private_hosts": ["127.0.0.1"], "kind": "connector"}
    params = {"name": LATE_NAME, **wanted}
    refused = _do(stack, PERSON, "fleet.server.register", params)
    assert refused["ok"] is False, refused
    assert refused["error"]["code"] in {"SCOPE_REQUIRED", "POLICY_DENIED"}, refused
    assert LATE_NAME not in repr(notes.rows()[seen:])

    done = _do(stack, ADMINISTRATOR, "fleet.server.register", params)
    assert done["ok"] is True, f"{done}\n{stack['logs']()}"
    # Without this it is read at its first use or by the next pass, whichever is first.
    _read_anew(stack, LATE_NAME)
    _by_the_process(stack, notes.after(seen, LATE_NAME, stack["logs"]), SERVED)
    who = boot._person_id(stack, f"a-{ADMINISTRATOR}")
    assert asyncio.run(_role_of(stack, who)) != "System"
    entries = asyncio.run(_entries(stack, "fleet.server.register"))
    assert any(who in entry for entry in entries), entries


@pytest.mark.spec("ARBORA-FLEET-R041.17.12")
def test_what_an_administrator_has_read_anew_is_stated_by_the_process(
    stack: dict[str, Any], notes: Notes
) -> None:
    asyncio.run(_registry_bound(stack))
    asyncio.run(Engine(stack).publish(grave=("two",)))
    seen = len(notes.rows())
    _read_anew(stack, boot.CONNECTOR)
    _by_the_process(stack, notes.after(seen, boot.CONNECTOR, stack["logs"]), SERVED)
    assert {row["agent"] for row in notes.rows()} == {boot.PROCESS_SUBJECT}
