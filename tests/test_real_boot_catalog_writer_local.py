"""Who states the packs of the connectors without sign-in (ARBORA-FLEET-R041.17.12).

Such an engine gets no name with a request, so it can not tell arbora's process from the
person or a program by the statement alone. What holds here is that arbora sends it for
nobody: a program that asks for a registration is refused, and nothing is stated.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from arbora.access.action_policy import DEFAULT_POLICY
from arbora.security.local_access import issue_code
from tests import test_real_anonymous_boot as unsigned
from tests import test_real_boot as boot
from tests.identity.test_local_person_mode import _Local
from tests.test_real_boot_catalog_writer import (
    COMMAND,
    LATE,
    LATE_NAME,
    SERVED,
    Notes,
)

pytestmark = [pytest.mark.real_boot, pytest.mark.spec("ARBORA-FLEET-R041.17.12")]

GRAPH = "tenant__local"
FIXTURES = (*boot.FIXTURES, LATE)
NAMES = (boot.CONNECTOR, boot.INGEST_CONNECTOR, LATE_NAME)


class _Installed:
    """The three connectors, running, with their releases recorded in the engine."""

    def __init__(self, stack: dict[str, Any], patched: pytest.MonkeyPatch) -> None:
        self._stack, root = stack, Path(stack["root"]) / "connectors"
        self._running: list[subprocess.Popen[bytes]] = []
        site = root / "site"
        site.mkdir(parents=True)
        wheels = boot._build_fixture_wheels(root, FIXTURES)
        boot._install_fixture_wheels(wheels, site)
        engine = {"auth_mode": "none", "tcp_addr": stack["engine_addr"]}
        patched.setattr(
            boot, "_process_connection", lambda *_: {**engine, "graph_name": GRAPH}
        )
        patched.setattr(boot, "TENANT_GRAPH", GRAPH)
        boot._record_from_index(Path(), "", wheels)
        self.urls = {
            name: self._start(root, site, module)
            for name, (_, module, _) in zip(NAMES, FIXTURES, strict=True)
        }

    def _start(self, root: Path, site: Path, module: str) -> str:
        port = boot._free_port()
        env = {"PATH": os.environ["PATH"], "HOME": str(root), "PYTHONPATH": str(site)}
        command = [sys.executable, "-m", module, str(port)]
        self._running.append(subprocess.Popen(command, env=env))
        boot._wait(lambda: boot._listening(port), timeout=60, what=module)
        return f"http://127.0.0.1:{port}/mcp"

    def configure(self, *names: str) -> None:
        """Write these connectors into the fleet file."""
        folder = Path(self._stack["root"]) / "config"
        servers = {name: {"url": self.urls[name]} for name in names}
        (folder / "mcp_config.json").write_text(json.dumps({"mcpServers": servers}))

    def stop(self) -> None:
        for process in self._running:
            boot._terminate(process)


@pytest.fixture(scope="module")
def notes(tmp_path_factory: pytest.TempPathFactory) -> Notes:
    return Notes(tmp_path_factory.mktemp("catalog-writes-local"))


@pytest.fixture(scope="module")
def stack(
    notes: Notes, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[dict[str, Any]]:
    port = boot._free_port()
    settings = {
        "ENABLE_WEB_UI": True,
        "WEBUI_AUTH_MODE": "none",
        "ARBORA_WEBUI_PORT": str(port),
    }
    said = {"kind": "connector_pack_import", "tier": "auto_notify"}
    rules = [{**said, "target": name} for name in NAMES]
    policy = {**DEFAULT_POLICY, "rules": [*rules, *DEFAULT_POLICY["rules"]]}
    importers = [unsigned.OWN_PACKS, *(f"{name}=anonymous" for name in NAMES)]
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("PYTHONPATH", notes.path())
        patched.setattr(unsigned, "OWN_PACKS", ",".join(importers))
        root = tmp_path_factory.mktemp("local-writer")
        rules_file = tmp_path_factory.mktemp("rules") / "action_policy.json"
        rules_file.write_text(json.dumps(policy))
        settings["ACTION_POLICY_PATH"] = str(rules_file)
        with unsigned.anonymous_boot(root, **settings) as booted:
            connectors = _Installed(booted, patched)
            try:
                yield {**booted, "page_port": port, "connectors": connectors}
            finally:
                connectors.stop()


def _logs(stack: dict[str, Any]) -> str:
    logs = sorted(Path(stack["root"]).glob("arbora*.log"))
    return logs[-1].read_text(errors="replace")[-9000:]


@pytest.fixture
def page(stack: dict[str, Any]) -> Iterator[_Local]:
    """The person of this installation, on their page."""
    port = stack["page_port"]
    address = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=address, timeout=120, trust_env=False) as client:
        client.headers["origin"] = address
        code = issue_code(port, Path(stack["root"]) / "xdg-data/arbora/access")
        session = client.post("/local/session", json={"code": code})
        assert session.status_code == 200, session.text
        client.headers["x-arbora-page-session"] = session.json()["session"]
        yield _Local(stack, client)


def _unnamed(row: dict[str, Any], command: str) -> None:
    assert (row["command"], row["failed"]) == (command, ""), row
    assert (row["agent"], row["principal"]) == (None, None), row


def _asked_first(page: _Local, name: str) -> dict[str, Any]:
    """The row of an entry that is newer than the first start; nobody asked it yet."""
    rows = page.ask("fleet.servers", {})["result"]["value"]["servers"]
    row = next(row for row in rows if row["name"] == name)
    assert row["reachable"] is False, row
    return dict(row["approve_endpoint"])


def test_the_one_shot_command_and_a_confirmed_entry_state_the_packs(
    stack: dict[str, Any], notes: Notes, request: pytest.FixtureRequest
) -> None:
    connectors = stack["connectors"]
    connectors.configure(boot.CONNECTOR)
    ops = shutil.which(COMMAND, path=str(Path(sys.executable).parent))
    assert ops is not None
    done = subprocess.run(
        [ops, "onboard-fleet", "--served-url", f"{stack['url']}/mcp"],
        env=stack["server_env"],
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    _unnamed(notes.after(0, boot.CONNECTOR, lambda: done.stdout), COMMAND)

    connectors.configure(boot.CONNECTOR, boot.INGEST_CONNECTOR)
    stack["restart_arbora"]()
    page = request.getfixturevalue("page")
    boot._wait(
        lambda: page.ask("fleet.servers", {})["ok"], timeout=120, what="the registry"
    )
    step = _asked_first(page, boot.INGEST_CONNECTOR)
    assert boot.INGEST_CONNECTOR not in repr(notes.rows())
    held = page.ask(step["op"], step["params"])
    said = page.clicks(held["error"]["details"]["plan_ref"])
    assert said["ok"] is True, said
    stated = notes.after(0, boot.INGEST_CONNECTOR, lambda: _logs(stack))
    _unnamed(stated, SERVED)


def test_a_registration_of_the_person_is_stated_and_of_a_program_is_not(
    stack: dict[str, Any], notes: Notes, page: _Local
) -> None:
    url = stack["connectors"].urls[LATE_NAME]
    wanted = {"url": url, "allowed_private_hosts": ["127.0.0.1"], "kind": "connector"}
    params = {"name": LATE_NAME, **wanted}
    seen, answers = len(notes.rows()), []

    def asked(by_page: bool) -> bool:
        answers.append(page.confirmed("fleet.server.register", params, page=by_page))
        return answers[-1].get("error", {}).get("code") != "UNAVAILABLE"

    boot._wait(lambda: asked(False), timeout=300, what="the server registry")
    assert answers[-1]["ok"] is False, answers[-1]
    assert LATE_NAME not in repr(notes.rows()[seen:])
    asked(True)
    assert answers[-1]["ok"] is True, f"{answers[-1]}\n{_logs(stack)}"
    refresh = {"servers": [LATE_NAME]}
    done = page.confirmed("fleet.catalog.refresh", refresh)
    assert done["ok"] is True, f"{done}\n{_logs(stack)}"
    _unnamed(notes.after(seen, LATE_NAME, lambda: _logs(stack)), SERVED)
