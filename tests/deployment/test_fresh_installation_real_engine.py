"""The built package in an empty folder, started as the README says, answers (ARBORA-HOST-R047.6).

The wheel is built from this checkout and installed into an environment of its own. The
packages it needs come from the environment under test, so the engine is the one it holds.

A start without a setting knows one caller, who holds the local secret. That alone does not
prove what other people can do: tests/test_real_boot_everyday_person.py makes the same calls
as a separate person with the basic role.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import PrincipalRule
from tests.api.test_offered_operations_real_engine import _ask_all, _hidden_reasons
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _free_ports, _terminate

ROOT = Path(__file__).resolve().parents[2]
START_LIMIT_S = 240.0

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-HOST-R047.6"),
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]


def _run(*command: str, cwd: Path, env: dict[str, str]) -> None:
    done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
    assert done.returncode == 0, f"{command}\n{done.stdout}\n{done.stderr}"


def _installed(folder: Path) -> Path:
    """The programs of an environment that holds the built wheel."""
    uv = shutil.which("uv")
    assert uv is not None, "uv builds and installs the package"
    env = {**os.environ, "SETUPTOOLS_SCM_PRETEND_VERSION": "0.0.0"}
    env.pop("PYTHONPATH", None)
    source, wheels, venv = folder / "source", folder / "wheels", folder / "venv"
    kept = (
        "arbora",
        "deploy",
        "genesis.yaml",
        "pyproject.toml",
        "README.md",
        "LICENSE",
    )
    source.mkdir()
    for name in kept:
        origin = ROOT / name
        copy = shutil.copytree if origin.is_dir() else shutil.copy
        copy(origin, source / name)
    _run(uv, "build", "-q", "--wheel", "-o", str(wheels), cwd=source, env=env)
    _run(uv, "venv", "-q", "-p", sys.executable, str(venv), cwd=folder, env=env)
    python = venv / "bin" / "python"
    wheel = next(wheels.glob("arbora-*.whl"))
    install = (uv, "pip", "install", "-q", "--no-deps", "-p", str(python), str(wheel))
    _run(*install, cwd=folder, env=env)
    site = next(venv.glob("lib/python*/site-packages"))
    # ``addsitedir`` also follows a dependency that is installed from its sources.
    needs = f"import site; site.addsitedir({sysconfig.get_path('purelib')!r})\n"
    (site / "needs.pth").write_text(needs)
    return venv / "bin"


class Fresh:
    """The installed package, started once in an empty home.

    Its one setting is the port of its engine: the usual one may be taken on a machine
    that runs another arbora.
    """

    def __init__(self, folder: Path) -> None:
        self.programs = _installed(folder)
        self.home = folder / "home"
        self.home.mkdir()
        self.log = folder / "arbora.log"
        self.port, engine = _free_ports(2)
        self.url = f"http://127.0.0.1:{self.port}"
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.programs}:/usr/bin:/bin",
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "ENGINE_LOCAL_PORT": str(engine),
        }

    def start(self) -> subprocess.Popen[bytes]:
        _run(
            "setup-config", "generate", "--profile", "tiny", cwd=self.home, env=self.env
        )
        command = [str(self.programs / "arbora"), "--transport", "streamable-http"]
        command += ["--host", "127.0.0.1", "--port", str(self.port)]
        with self.log.open("wb") as stream:
            process = subprocess.Popen(
                [*command, "--auth-type", "none"],
                cwd=self.home,
                env=self.env,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )
        try:
            self._wait(process)
        except BaseException:
            _terminate(process)
            raise
        return process

    def _wait(self, process: subprocess.Popen[bytes]) -> None:
        deadline = time.monotonic() + START_LIMIT_S
        while not self.ready():
            assert process.poll() is None, self.tail()
            assert time.monotonic() < deadline, self.tail()
            time.sleep(1)
        store = self.home / ".local" / "share" / "arbora" / "engine"
        assert any(store.glob("*.redb")), f"no store of its own\n{self.tail()}"

    def ready(self) -> bool:
        try:
            answer = httpx.get(f"{self.url}/health/ready", timeout=10)
        except httpx.TransportError:
            return False
        return answer.status_code == 200

    def secret(self) -> str:
        """The local secret, from the file that only this user can read."""
        folder = self.home / ".local" / "share" / "arbora" / "access"
        return (folder / f"secret-{self.port}").read_text().strip()

    def tail(self) -> str:
        return self.log.read_text(errors="replace")[-6000:]

    def http(self, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        answer = self.post(op_id, params)
        assert answer.status_code == 200, f"{op_id}: {answer.text}\n{self.tail()}"
        return answer.json()

    def confirmed(self, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        """A write as a person makes it: preview, then the same call with its plan."""
        params = {**params, "require_plan": True}
        preview = self.post(op_id, params)
        assert preview.status_code == 428, f"{op_id}: {preview.text}\n{self.tail()}"
        plan = preview.json()["error"]["details"]["plan_ref"]
        answer = self.post(op_id, params, **{"Arbora-Plan-Ref": plan})
        assert answer.status_code == 200, f"{op_id}: {answer.text}\n{self.tail()}"
        return answer.json()

    def post(self, op_id: str, params: dict[str, Any], **headers: str) -> Any:
        return httpx.post(
            f"{self.url}/api/v1/ops/{op_id}",
            json=params,
            headers={
                "Authorization": f"Bearer {self.secret()}",
                "Idempotency-Key": uuid.uuid4().hex,
                **headers,
            },
            timeout=60,
        )

    def mcp(self, *calls: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
        from fastmcp import Client

        async def ask() -> list[dict[str, Any]]:
            async with Client(f"{self.url}/mcp", auth=self.secret()) as client:
                answers = []
                for tool, arguments in calls:
                    result = await client.call_tool(
                        tool, arguments, raise_on_error=False
                    )
                    answers.append(cast(dict[str, Any], result.structured_content))
                return answers

        return asyncio.run(ask())


@pytest.fixture(scope="module")
def fresh(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Fresh]:
    host = Fresh(tmp_path_factory.mktemp("fresh"))
    process = host.start()
    try:
        yield host
    finally:
        _terminate(process)


def _entry(key: str) -> dict[str, Any]:
    return {"namespace": "first", "key": key, "value": {"text": key}}


def _read(key: str) -> dict[str, Any]:
    return {"namespace": "first", "key": key}


def test_a_fresh_installation_finds_writes_and_reads_over_http(fresh: Fresh) -> None:
    found = fresh.http("retrieval.search", {"query": "remember a note"})
    assert found["ok"] is True, found
    fresh.confirmed("memory.write", _entry("over-http"))
    assert "over-http" in json.dumps(fresh.http("memory.read", _read("over-http")))


def test_a_fresh_installation_refuses_a_write_without_the_local_secret(
    fresh: Fresh,
) -> None:
    refused = httpx.post(
        f"{fresh.url}/api/v1/ops/memory.write",
        json=_entry("nobody"),
        headers={"Idempotency-Key": uuid.uuid4().hex},
        timeout=60,
    )
    assert refused.status_code in {401, 403}, refused.text


def test_a_fresh_installation_finds_writes_and_reads_over_mcp(fresh: Fresh) -> None:
    write = {
        "op": "memory.write",
        "params": _entry("over-mcp"),
        "require_plan": True,
    }
    found, preview = fresh.mcp(("find", {"intent": "remember a note"}), ("act", write))
    assert found["ok"] is True, found
    # Over MCP a preview is an answer that carries its plan, not a refusal.
    assert "plan" in preview.get("meta", {}), preview
    plan = {"plan_ref": preview["meta"]["plan"]["plan_ref"]}
    written, read = fresh.mcp(
        ("act", {**write, **plan}),
        ("ask", {"op": "memory.read", "params": _read("over-mcp")}),
    )
    assert written["ok"] is True, written
    assert "over-mcp" in json.dumps(read), read


def _servers_after_the_first_import(fresh: Fresh) -> dict[str, Any]:
    """The answer once arbora's own content is in the store.

    Until then each operation of the catalog says that it is warming up, and a walk
    would prove nothing about them.
    """
    deadline = time.monotonic() + START_LIMIT_S
    while True:
        answer = fresh.post("fleet.servers", {}).json()
        waiting = answer.get("error", {}).get("code") == "UNAVAILABLE"
        if not waiting or time.monotonic() > deadline:
            return answer
        time.sleep(2)


def _assert_the_host_rules(ops: list[Any], answers: dict[str, Any]) -> None:
    """The local person passes the rule of the host, and never that of the process."""
    for op in ops:
        body = answers[op.id]["body"]
        if op.principals is PrincipalRule.HOST_ONLY:
            assert "PRINCIPAL_NOT_ALLOWED" not in body, op.id
            assert "needs_an_admin_grant" not in body, op.id
        if op.principals is PrincipalRule.PROCESS_ONLY:
            assert "PRINCIPAL_NOT_ALLOWED" in body, op.id


@pytest.mark.spec("ARBORA-FLEET-R162", "ARBORA-OPS-R931", "ARBORA-OPS-R931.3")
@pytest.mark.timeout(2400)
def test_every_offered_operation_answers_the_local_person(fresh: Fresh) -> None:
    """The walk of tests/api/test_offered_operations_real_engine.py without a sign-in.

    It is the last test here, because it also calls what deletes.
    """
    servers = _servers_after_the_first_import(fresh)
    assert servers["ok"], f"{servers}\n{fresh.tail()}"
    ops = list(get_registry())
    stack = {"token": fresh.secret(), "base_url": fresh.url}
    answers = asyncio.run(_ask_all(stack, ops))
    if name := os.environ.get("PROBE_OUT"):
        kept = {"got": answers, "log": fresh.log.read_text(errors="replace")}
        Path(name).write_text(json.dumps(kept))
    faults = {op_id: a["fault"] for op_id, a in answers.items() if a["fault"]}
    _assert_the_host_rules(ops, answers)
    hidden = _hidden_reasons(fresh.log.read_text(errors="replace"))
    assert (faults, hidden) == ({}, set())
