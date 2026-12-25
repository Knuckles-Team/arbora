"""The tools of an application that starts late, on a served arbora (ARBORA-FLEET-R041.32).

The connector brings a finished pack without them. They are in the engine after one pass,
ask although the server says that they only read, and are still there after a restart of
arbora with the applications closed; that start writes nothing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from arbora.fleet.listed_tools import NAMESPACE, ORIGIN
from arbora.semantic_content import read_pack_status
from tests import _boot_late_connector as late
from tests import test_real_boot
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
    restore_operators,
)
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door

__all__ = ["pytestmark"]

APPLICATIONS = ("carve", "paint", "solder")


async def _document() -> bytes:
    """The finished pack, built before any application runs."""
    from scion_sdk.artifacts.delivered_pack import DeliveredPack, pack_document
    from scion_sdk.artifacts.served_pack import build_served_pack
    from scion_sdk.ports.session import TransportEndpoint
    from scion_sdk.transports.mcp import McpTransport

    endpoint = TransportEndpoint(in_process=late.server())
    async with McpTransport().session(endpoint) as session:
        pack = await build_served_pack(session, connector=CONNECTOR)
    return pack_document(DeliveredPack(pack))


def _record(files: dict[str, bytes], record: str) -> bytes:
    def row(name: str, data: bytes) -> str:
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode()
        return f"{name},sha256={digest.rstrip('=')},{len(data)}\n"

    rows = "".join(row(*file) for file in files.items())
    return (rows + f"{record},,\n").encode()


def _with_its_pack(wheel: Path, module: str) -> None:
    """Make the module of a fixture wheel a package that brings its finished pack."""
    from scion_sdk.artifacts.delivered_pack import PACK_FILE, pack_file

    with zipfile.ZipFile(wheel) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    (record,) = (name for name in files if name.endswith("/RECORD"))
    del files[record]
    points = f"[scion_sdk.connector]\n{CONNECTOR} = {module}.__main__:main\n"
    files |= {
        f"{module}/__init__.py": b"",
        f"{module}/__main__.py": files.pop(f"{module}.py"),
        f"{module}/{PACK_FILE}": pack_file(asyncio.run(_document())),
        record.replace("RECORD", "entry_points.txt"): points.encode(),
    }
    files[record] = _record(files, record)
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}
    build = test_real_boot._build_fixture_wheels
    script = ("_boot_late_connector.py", *FIXTURES[0][1:])

    def wheels(root: Path, fixtures: Any) -> dict[str, Path]:
        built = build(root, fixtures)
        _with_its_pack(built[script[2]], script[1])
        return built

    def people(value: dict[str, Any]) -> None:
        held.update(value)
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))
        asyncio.run(restore_operators(Runtime(value)))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (script, *FIXTURES[1:]))
        patched.setattr(test_real_boot, "_build_fixture_wheels", wheels)
        with _booted_stack(
            before_serve=people, signer_grants=(f"tenant:{TENANT}",)
        ) as served:
            yield held | served


class _Workshop:
    """The connector itself, the engine, and a person who works through arbora."""

    def __init__(self, stack: dict[str, Any]) -> None:
        fleet = json.loads((stack["config_dir"] / "mcp_config.json").read_text())
        self.url = fleet["mcpServers"][CONNECTOR]["url"]
        self.logs = stack["logs"]
        self._runtime = Runtime(stack)

        def door(name: str, *more: str) -> Door:
            roles = (*PERSON_ROLES, *more)
            return Door(stack, lambda: stack["issuer"].token(name, roles=roles))

        self.person, self.operator = door(AGENT), door(OWNER, "fleet:control")

    def switch(self, how: str, *names: str) -> None:
        async def tell() -> None:
            async with Client(self.url) as client:
                for name in names:
                    await client.call_tool(how, {"name": name})

        asyncio.run(tell())

    def stored(self) -> tuple[Any, int]:
        """The head of the pack, and the version of the record beside it."""
        from medulla.generated.connector_pack import ConnectorPackStatusRequest
        from medulla.generated.storage import decode_kv_get, send_kv_get

        async def ask() -> tuple[Any, int]:
            async with self._runtime.as_principal(PROCESS_SUBJECT, *ROLES) as client:
                request = ConnectorPackStatusRequest(
                    connector=CONNECTOR, tenant_id=TENANT
                )
                status = await read_pack_status(client, request, TENANT_GRAPH)
                where = {"namespace": NAMESPACE, "key": CONNECTOR}
                row = decode_kv_get(await send_kv_get(client, where, TENANT_GRAPH))
            return status.head, 0 if row is None else row.version

        return asyncio.run(ask())

    def found(self, name: str) -> dict[str, Any]:
        """What a search says about a tool."""
        question = {"query": f"{name} application workshop", "limit": 20}
        answer = self.person.answer("fleet.catalog.search", question)
        rows = answer.get("items", answer.get("results", []))
        mine = [r for r in rows if r["id"] == f"fleet:tool:{CONNECTOR}/{name}"]
        return dict(mine[0]) if mine else {}

    def until(self, there: Any, what: str) -> None:
        test_real_boot._wait(there, timeout=120, what=what, logs=self.logs)


def _is_there(workshop: _Workshop, name: str, availability: str | None) -> bool:
    seen = workshop.found(name)
    return seen.get("origin") == ORIGIN and seen.get("availability") == availability


@pytest.mark.spec("ARBORA-FLEET-R041.32")
def test_the_tools_of_a_late_application_stay_found(stack: dict[str, Any]) -> None:
    workshop = _Workshop(stack)
    before, version = workshop.stored()
    assert before is not None and version == 0

    workshop.switch("opens", *APPLICATIONS)
    refresh = ("fleet.catalog.refresh", {"servers": [CONNECTOR]})
    once = {"Idempotency-Key": uuid.uuid4().hex}
    shown = workshop.operator.post(*refresh, **once)
    assert shown.status_code == 428, shown.text
    once["Arbora-Plan-Ref"] = shown.json()["error"]["details"]["plan_ref"]
    workshop.operator.answer(*refresh, **once)
    for name in APPLICATIONS:
        workshop.until(lambda n=name: _is_there(workshop, n, None), f"{name} found")
    after, version = workshop.stored()
    assert version == 1, "three applications made one pass"
    assert after.pack_digest != before.pack_digest

    call = {"server": CONNECTOR, "tool": "carve", "arguments": {}}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    asked = workshop.person.post("fleet.call", call, **key)
    assert asked.json()["error"]["code"] == "CONFIRMATION_REQUIRED", asked.text

    workshop.switch("closes", *APPLICATIONS)
    stack["restart_arbora"]()
    workshop.until(
        lambda: _is_there(workshop, "carve", "not_available_now"),
        "carve shown as not available now",
    )
    again, version = workshop.stored()
    assert again == after and version == 1, "the second start wrote nothing"
