"""One arbora-city run with nothing replaced: start, use, stop (ARBORA-DEPLOY-R019.25).

The engine, the fixture connectors, the content import, the onboarding, the census and
the web UI are the real ones. Only the package index is local: it serves the installed
connector SDK as the archive it was installed from, so the test needs no network.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import distribution
from pathlib import Path
from typing import Any

import pytest

from arbora.security.local_access import issue_code, secret_for
from tests.test_real_boot import _heavy_engine_slot, _server_binary

pytestmark = pytest.mark.real_boot

START_S = 420
#: The whole run may use this much memory at its highest point (docs/deployment.md).
MEMORY_LIMIT_MB = 6_500
SERVER = "fixture-bank"
CALL = {"server": SERVER, "tool": "describe_role", "arguments": {}}
#: A tool that changes something, so arbora asks the person first.
WRITE = {"server": "fixture-post-office", "tool": "send_message", "arguments": {}}


class _Index:
    """The installed connector SDK, served like a package index on loopback."""

    def __init__(self) -> None:
        sdk = distribution("scion-sdk")
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as wheel:
            for member in sdk.files or ():
                if _is_wheel_member(str(member)):
                    wheel.write(member.locate(), str(member))
        name = f"scion_sdk-{sdk.version}-py3-none-any.whl"
        index = self
        self.files = {f"/files/{name}": archive.getvalue()}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                body = index.files.get(self.path)
                self.send_response(200 if body is not None else 404)
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *_: Any) -> None:
                return None

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        release = {
            "packagetype": "bdist_wheel",
            "filename": name,
            "url": f"{self.address}/files/{name}",
            "digests": {"sha256": hashlib.sha256(archive.getvalue()).hexdigest()},
            "size": len(archive.getvalue()),
            "yanked": False,
            "upload_time_iso_8601": "2026-01-01T00:00:00Z",
        }
        document = {
            "info": {"name": "scion-sdk", "version": sdk.version},
            "urls": [release],
        }
        self.files[f"/pypi/scion-sdk/{sdk.version}/json"] = json.dumps(
            document
        ).encode()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def _is_wheel_member(path: str) -> bool:
    installer = ("INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json")
    return not (
        path.startswith("..") or path.endswith(".pyc") or path.endswith(installer)
    )


@dataclass
class _Memory:
    """The memory of every process of the run, by part; shared pages are divided."""

    home: str
    peak_mb: int = 0
    parts: dict[str, int] = field(default_factory=dict)

    def sample(self) -> None:
        parts: dict[str, int] = defaultdict(int)
        for process in Path("/proc").iterdir():
            if process.name.isdigit():
                with contextlib.suppress(OSError):
                    self._add(process, parts)
        total = sum(parts.values()) // 1024
        if total > self.peak_mb:
            self.peak_mb = total
            self.parts = {name: kb // 1024 for name, kb in parts.items()}

    def _add(self, process: Path, parts: dict[str, int]) -> None:
        if f"HOME={self.home}".encode() not in (process / "environ").read_bytes():
            return
        command = (process / "cmdline").read_bytes().decode(errors="replace")
        for line in (process / "smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                parts[_part(command)] += int(line.split()[1])


def _part(command: str) -> str:
    marks = {
        "scion_sdk.fixtures": "fixtures",
        "medulla-server": "engine",
        "arbora.console": "arbora",
    }
    return next((part for mark, part in marks.items() if mark in command), "start-up")


@dataclass
class _Run:
    line: dict[str, Any]
    printed: str
    access: Path
    memory: _Memory

    @property
    def url(self) -> str:
        return f"http://{self.line['serving']}"


def _command(root: Path, *arguments: str) -> list[str]:
    program = (
        "from arbora.mcp_server.arbora_city_cli import main; raise SystemExit(main())"
    )
    return [sys.executable, "-P", "-c", program, "--root", str(root), *arguments]


def _free_port() -> int:
    """A port for the web UI, whose default another program of this machine may hold."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_for_line(process: subprocess.Popen[bytes], out: Path, memory: _Memory) -> str:
    deadline = time.monotonic() + START_S
    while time.monotonic() < deadline and process.poll() is None:
        memory.sample()
        if out.read_text().endswith("\n"):
            break
        time.sleep(1)
    return out.read_text()


def _processes_of(home: Path) -> list[str]:
    found = []
    for process in Path("/proc").iterdir():
        with contextlib.suppress(OSError):
            if (
                process.name.isdigit()
                and f"HOME={home}".encode() in (process / "environ").read_bytes()
            ):
                found.append((process / "cmdline").read_text().replace("\0", " "))
    return found


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Run]:
    tmp = tmp_path_factory.mktemp("arbora-city-run")
    home, root, out, err = (tmp / n for n in ("home", "root", "out", "err"))
    home.mkdir(mode=0o700)
    environment = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
        "MEDULLA_BIN": _server_binary(),
    }
    index, memory = _Index(), _Memory(str(home))
    port = ("--webui-port", str(_free_port()))
    with _heavy_engine_slot(), out.open("wb") as stdout, err.open("wb") as stderr:
        process = subprocess.Popen(
            _command(root, "up", "--release-index", f"{index.address}/pypi", *port),
            env=environment,
            stdout=stdout,
            stderr=stderr,
        )
        try:
            printed = _wait_for_line(process, out, memory)
            assert printed, err.read_text(errors="replace")[-6000:]
            access = home / ".local" / "share" / "arbora" / "access"
            yield _Run(json.loads(printed), printed, access, memory)
        finally:
            down = subprocess.run(
                _command(root, "down"),
                env=environment,
                capture_output=True,
                timeout=120,
            )
            ended = process.wait(timeout=60)
            index.server.shutdown()
            index.server.server_close()
    assert (down.returncode, ended) == (0, 0), down.stderr.decode()[-3000:]
    assert out.read_text() == printed, "up printed more than its one line"
    assert _processes_of(home) == []
    assert list(root.iterdir()) == []


async def _act(
    run: _Run, params: Mapping[str, Any], **options: Any
) -> tuple[bool, dict[str, Any]]:
    """``fleet.call`` as an agent does it: whether arbora asked first, and the answer."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    url = f"{run.url}/mcp"
    secret = secret_for(url, run.access)
    door = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {secret}"})
    call = {"op": "fleet.call", "params": dict(params)}
    async with Client(door) as client:
        first = await client.call_tool("act", {**call, **options}, raise_on_error=False)
        answer = dict(first.structured_content or {})
        plan = (answer.get("meta") or {}).get("plan")
        if plan:
            assert answer.get("result") is None, "the preview already ran the tool"
            again = {**call, "plan_ref": plan["plan_ref"], "execute": True}
            done = await client.call_tool("act", again, raise_on_error=False)
            answer = dict(done.structured_content or {})
    return plan is not None, answer


def _post(
    url: str, body: Mapping[str, Any], headers: Mapping[str, str]
) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        url,
        json.dumps(body).encode(),
        {"content-type": "application/json", **headers},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as refused:
        return refused.code, json.loads(refused.read() or b"{}")


def _page_headers(run: _Run) -> dict[str, str]:
    """What the page of the web UI has after the person opened the one-time address."""
    page = f"http://{run.line['webui']}"
    port = int(page.rpartition(":")[2])
    code = issue_code(port, run.access)
    status, session = _post(f"{page}/local/session", {"code": code}, {"origin": page})
    assert status == 200, session
    return {"origin": page, "x-arbora-page-session": session["session"]}


def _confirmed(page: Mapping[str, str], preview: Mapping[str, Any]) -> dict[str, str]:
    """The headers with which the page sends a call again after the person confirmed."""
    plan = preview["error"]["details"]["plan_ref"]
    return {**page, "arbora-plan-ref": plan, "idempotency-key": plan[-32:]}


@pytest.mark.spec("ARBORA-DEPLOY-R019.25")
def test_the_start_names_a_real_fleet_and_a_live_city(run: _Run) -> None:
    assert run.printed.count("\n") == 1
    assert len(run.line["fleet"]) == 35
    assert set(run.line["health"]["fleet"]["origins"]) == set(run.line["fleet"])
    with urllib.request.urlopen(run.line["city"], timeout=30) as page:
        assert page.status == 200


@pytest.mark.spec("ARBORA-DEPLOY-R019.25")
def test_an_agent_calls_a_connector_to_the_end_and_a_wrong_call_refuses(
    run: _Run,
) -> None:
    asked, answer = asyncio.run(_act(run, CALL))
    assert (asked, answer["ok"]) == (False, True), answer
    assert "bank" in json.dumps(answer["result"])

    _, refused = asyncio.run(_act(run, {**CALL, "tool": "no_such_tool"}))
    assert (refused["ok"], refused["error"]["code"]) == (False, "UNKNOWN_TOOL")


@pytest.mark.spec("ARBORA-DEPLOY-R019.25")
def test_a_write_runs_after_the_confirmation_of_the_person(run: _Run) -> None:
    _, unplanned = asyncio.run(_act(run, WRITE))
    assert unplanned["error"]["code"] == "CONFIRMATION_REQUIRED", unplanned
    asked, answer = asyncio.run(_act(run, WRITE, require_plan=True))
    assert (asked, answer["ok"]) == (True, True), json.dumps(answer)

    url = f"http://{run.line['webui']}/api/v1/ops/fleet.call"
    page = _page_headers(run)
    status, preview = _post(url, WRITE, {**page, "idempotency-key": "write-once"})
    assert status == 428, json.dumps(preview)
    status, answer = _post(url, WRITE, _confirmed(page, preview))
    assert status == 200, json.dumps(answer)


@pytest.mark.spec("ARBORA-DEPLOY-R019.25")
def test_the_page_of_the_web_ui_calls_a_connector_to_the_end(run: _Run) -> None:
    url = f"http://{run.line['webui']}/api/v1/ops/fleet.call"
    page = _page_headers(run)
    status, answer = _post(url, CALL, page)
    assert status == 200 and "bank" in json.dumps(answer), (status, answer)

    origin = {"origin": page["origin"]}
    assert _post(url, CALL, origin)[0] == 401
    foreign = {**page, "origin": "https://other.example"}
    assert _post(url, CALL, foreign)[0] == 403


@pytest.mark.spec("ARBORA-DEPLOY-R019.27")
def test_a_connector_refuses_a_request_without_its_key(run: _Run) -> None:
    folder = Path(run.line["environment"]["ARBORA_CONFIG_DIR"])
    entries = json.loads((folder / "mcp_config.json").read_text())["mcpServers"]
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"X-Scion-Listener-Key": "k" * 43}):
        refused = [_post(entry["url"], body, headers) for entry in entries.values()]
        assert {status for status, _ in refused} == {401}, refused
        assert "LISTENER_KEY_REFUSED" in json.dumps(refused)


@pytest.mark.spec("ARBORA-DEPLOY-R019.25")
def test_the_run_stays_within_its_memory(
    run: _Run, record_property: pytest.RecordProperty
) -> None:
    run.memory.sample()
    record_property("peak_memory_mb", run.memory.peak_mb)
    record_property("peak_memory_parts_mb", json.dumps(run.memory.parts))
    print(f"peak {run.memory.peak_mb} MB: {run.memory.parts}")
    assert run.memory.parts.keys() >= {"fixtures", "engine", "arbora"}
    assert run.memory.peak_mb < MEMORY_LIMIT_MB, run.memory.parts
