"""Without sign-in the local person does what a signed-in person does (ARBORA-IDENTITY-R004.6).

The engine, arbora, its page, the external server and the agent run are real; only the
model is simulated. The server is registered and admitted on the page, then its writing
tool is called: by the person, and by a run that the person started.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from arbora.security.local_access import issue_code
from tests._boot_model import TOOL_CALL_TRIGGER
from tests.fleet.external_support import mcp_app, serve
from tests.test_real_anonymous_boot import anonymous_boot
from tests.test_real_boot import _free_port, _wait
from tests.test_real_boot_external import _tiny_server

pytestmark = [pytest.mark.real_boot, pytest.mark.spec("ARBORA-IDENTITY-R004.6")]

SERVER = "tiny-local"
PLAN = re.compile(r"arbora_plan:[0-9a-f]{48}")


def _wipe(path: str) -> dict[str, Any]:
    """A destructive call of the connector that arbora starts itself."""
    return {"server": "wiper", "tool": "wipe", "arguments": {"path": path}}


def _write(key: str) -> dict[str, Any]:
    return {"server": SERVER, "tool": "write_note", "arguments": {"key": key}}


@dataclass
class _Local:
    """One installation without sign-in, its page and one external server."""

    stack: dict[str, Any]
    page: httpx.Client
    calls: list[str] = field(default_factory=list)

    def wiped(self) -> list[str]:
        """What the destructive tool of the started connector has done."""
        effects = Path(self.stack["root"]) / "effects"
        return effects.read_text().split() if effects.exists() else []

    def ask(
        self, op: str, params: dict[str, Any], plan: str = "", *, page: bool = True
    ) -> dict[str, Any]:
        """One request of the page, or of a program that holds the local secret."""
        headers = {"idempotency-key": f"key-{uuid.uuid4().hex}"}
        if plan:
            headers["arbora-plan-ref"] = plan
        if page:
            answer = self.page.post(f"/api/v1/ops/{op}", json=params, headers=headers)
        else:
            url = f"{self.stack['url']}/api/v1/ops/{op}"
            proof = {**headers, **self.stack["proof"]}
            answer = httpx.post(
                url, json=params, headers=proof, timeout=120, trust_env=False
            )
        return dict(answer.json())

    def confirmed(
        self, op: str, params: dict[str, Any], *, page: bool = True
    ) -> dict[str, Any]:
        """The preview, and then the same request with its plan."""
        first = self.ask(op, params, page=page)
        found = PLAN.search(json.dumps(first))
        return self.ask(op, params, found[0], page=page) if found else first

    def clicks(self, plan: str) -> dict[str, Any]:
        """The click on the page that confirms a held plan and carries it out."""
        path = f"/api/v1/console/confirmations/{plan}/confirm"
        key = {"idempotency-key": uuid.uuid4().hex}
        return dict(self.page.post(path, json={}, headers=key).json())

    def audited(self) -> list[str]:
        """The engine's own audit entries of the calls of the writing tool."""

        async def read() -> list[str]:
            from medulla import MedullaClient

            client = await MedullaClient.connect(
                auth_mode="none",
                tcp_addr=self.stack["engine_addr"],
                graph_name="tenant__local",
            )
            try:
                page = await client.admin.audit_list(chain="graph", limit=200)
            finally:
                await client.close()
            lines = [str(record["event_line"]) for record in page["records"]]
            return [line for line in lines if "write_note" in line]

        return asyncio.run(read())

    def logs(self) -> str:
        return (Path(self.stack["root"]) / "arbora.log").read_text()[-9000:]


@pytest.fixture(scope="module")
def local(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Local]:
    port = _free_port()
    calls: list[Any] = []
    root = tmp_path_factory.mktemp("local-person")
    settings = {
        "ENABLE_WEB_UI": True,
        "WEBUI_AUTH_MODE": "none",
        "ARBORA_WEBUI_PORT": str(port),
    }
    address = f"http://127.0.0.1:{port}"
    connector = {
        "command": sys.executable,
        "args": [str(Path(__file__).parent.parent / "_voucher_connector.py")],
        "env": {"EFFECTS": str(root / "effects")},
    }
    with (
        serve(mcp_app(_tiny_server(calls))) as server,
        anonymous_boot(root, servers={"wiper": connector}, **settings) as stack,
        httpx.Client(base_url=address, timeout=120, trust_env=False) as page,
    ):
        page.headers["origin"] = address

        def served() -> bool:
            try:
                return page.get("/health").status_code == 200
            except httpx.TransportError:
                return False

        _wait(served, timeout=180, what="the page")
        code = issue_code(port, root / "xdg-data" / "arbora" / "access")
        session = page.post("/local/session", json={"code": code})
        assert session.status_code == 200, session.text
        page.headers["x-arbora-page-session"] = session.json()["session"]
        host = _Local(stack, page, calls)
        _admit(host, server)
        yield host


def _row(host: _Local) -> dict[str, Any]:
    """The server in the list; other servers of it wait for a confirmation too."""
    listed = host.ask("fleet.servers", {})
    [row] = [r for r in listed["result"]["value"]["servers"] if r["name"] == SERVER]
    return dict(row)


def _admit(host: _Local, server: str) -> None:
    asked = {
        "name": SERVER,
        "url": f"{server}/mcp",
        "allowed_private_hosts": ["127.0.0.1"],
    }
    answers: list[dict[str, Any]] = []

    def registered() -> bool:
        answers.append(host.confirmed("fleet.server.register", asked))
        return answers[-1].get("error", {}).get("code") != "UNAVAILABLE"

    _wait(registered, timeout=300, what="the server registry")
    assert answers[-1]["ok"] is True, f"{answers[-1]}\n{host.logs()}"
    # The server is inside the network, so the person approves its address first.
    approve = _row(host)["approve_endpoint"]
    held = host.ask(approve["op"], approve["params"])
    approved = host.clicks(held["error"]["details"]["plan_ref"])
    assert approved["ok"] is True, f"{approved}\n{host.logs()}"
    row = json.dumps(_row(host))
    digest = re.search(r'"definitions_digest": "([^"]+)"', row)
    assert digest is not None, row
    effects = {"read_note": "read", "write_note": "write"}
    admitted = host.confirmed(
        "fleet.server.admit",
        {"name": SERVER, "definitions_digest": digest[1], "effects": effects},
    )
    assert admitted["ok"] is True, f"{admitted}\n{host.logs()}"


def test_a_write_needs_only_its_confirmation(local: _Local) -> None:
    params, before = _write("own"), local.calls.count("write_note")
    first = local.ask("fleet.call", params)
    assert first["error"]["code"] == "CONFIRMATION_REQUIRED", first
    plan = first["error"]["details"]["plan_ref"]
    other = local.ask("fleet.call", _write("changed"), plan)
    assert other["ok"] is False, other
    assert local.calls.count("write_note") == before

    done = local.ask("fleet.call", params, plan)
    assert done["ok"] is True, f"{done}\n{local.logs()}"
    assert "wrote:own" in json.dumps(done)
    again = local.ask("fleet.call", params, plan)
    assert again["result"]["already_done"] is True, again
    assert local.calls.count("write_note") == before + 1

    entries = local.audited()
    assert any("status=ok" in entry for entry in entries), entries


@pytest.mark.spec("ARBORA-HOST-R018")
def test_the_page_reads_the_catalog(local: _Local) -> None:
    """The three routes of the catalog, over the real engine and as the local person."""
    answers = {
        path: local.page.get(f"/api/enhanced/{path}")
        for path in ("tools", "skills", "workflows/capabilities")
    }
    assert {path: answer.status_code for path, answer in answers.items()} == (
        dict.fromkeys(answers, 200)
    ), local.logs()
    catalog = answers["tools"].json()
    # It shows accepted packs; the two connectors of this file have none.
    assert catalog["counts"]["skills"] == len(answers["skills"].json()) > 0, catalog


@pytest.mark.spec("ARBORA-OPS-R039.5", "ARBORA-OPS-R989.2")
def test_the_page_hears_what_never_ran(local: _Local) -> None:
    started = local.page.post("/api/dashboard/daemon/start")
    assert started.status_code == 503, started.text
    assert "Nothing is started from here" in started.text
    cancelled = local.ask("agents.tasks.cancel", {"task_id": "no-task"})
    assert cancelled["error"]["code"] == "INVALID_ARGUMENT", cancelled


def test_a_program_still_makes_an_ordinary_write(local: _Local) -> None:
    """What can be undone needs no click, also when a program confirms it."""
    note = {"key": "by-a-program", "value": {"text": "kept"}, "scope": "principal"}
    done = local.confirmed("memory.write", note, page=False)
    assert done["ok"] is True, f"{done}\n{local.logs()}"


def _held(local: _Local, params: dict[str, Any], **way: Any) -> str:
    """The plan of a destructive call, once the started connector is known."""
    asked: list[dict[str, Any]] = []

    def known() -> bool:
        asked.append(local.ask("fleet.call", params, **way))
        return asked[-1]["error"]["code"] not in {"UNAVAILABLE", "UNKNOWN_TOOL"}

    _wait(known, timeout=120, what="the started connector")
    assert asked[-1]["error"]["code"] == "CONFIRMATION_REQUIRED", asked[-1]
    return str(asked[-1]["error"]["details"]["plan_ref"])


@pytest.mark.spec("ARBORA-FLEET-R103.5")
def test_a_connector_believes_the_approval_of_the_local_person(local: _Local) -> None:
    """The connector has no identity and no issuer; arbora signs the approved call."""
    params = _wipe("/own")
    plan, before = _held(local, params), local.wiped()
    done = local.ask("fleet.call", params, plan)
    assert done["ok"] is True, f"{done}\n{local.logs()}"
    assert local.wiped() == [*before, "/own"]
    again = local.ask("fleet.call", params, plan)
    assert again["result"]["already_done"] is True, again
    assert local.wiped() == [*before, "/own"]
    assert '"nonce"' not in (Path(local.stack["root"]) / "arbora.log").read_text()


@pytest.mark.parametrize("page", [True, False], ids=["page", "secret"])
@pytest.mark.parametrize(
    ("op", "asked", "said"),
    [
        ("fleet.resources.read", {"uri": "ui://voucher-connector/page"}, "the page"),
        ("fleet.prompts.get", {"name": "hello"}, "say hello"),
    ],
)
def test_the_local_person_reads_a_page_and_a_prompt_of_a_connector(
    local: _Local, op: str, asked: dict[str, str], said: str, page: bool
) -> None:
    answers: list[dict[str, Any]] = []

    def known() -> bool:
        answers.append(local.ask(op, {"server": "wiper", **asked}, page=page))
        return answers[-1]["ok"] is True

    _wait(known, timeout=120, what=op, logs=lambda: f"{answers[-1:]}{local.logs()}")
    assert said in json.dumps(answers[-1]), answers[-1]


def _over_mcp(local: _Local, params: dict[str, Any], plan: str = "") -> dict[str, Any]:
    """The same call by an assistant that is connected with the local secret."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    async def ask() -> Any:
        door = StreamableHttpTransport(
            f"{local.stack['url']}/mcp", headers=local.stack["proof"]
        )
        given: dict[str, Any] = {"op": "fleet.call", "params": params}
        given["idempotency_key"] = f"key-{uuid.uuid4().hex}"
        if plan:
            given |= {"plan_ref": plan, "execute": True}
        async with Client(door) as client:
            answer = await client.call_tool("act", given, raise_on_error=False)
            return answer.structured_content or answer.content[0].text

    said = asyncio.run(ask())
    return dict(json.loads(said) if isinstance(said, str) else said)


@pytest.mark.parametrize("way", ["http", "mcp"])
def test_a_program_never_confirms_what_can_not_be_undone(
    local: _Local, way: str
) -> None:
    """It can be an agent: the person decides on the page, and then it asks once more."""
    params = _wipe(f"/program-{way}")
    plan, before = _held(local, params, page=False), local.wiped()

    def again(given: dict[str, Any] = params) -> dict[str, Any]:
        if way == "mcp":
            return _over_mcp(local, given, plan)
        return local.ask("fleet.call", given, plan, page=False)

    for _ in range(2):
        held = json.dumps(again())
        assert "APPROVAL_REQUIRED" in held and "arbora open --port" in held, held
        assert "/console/approve/action_approval:" in held, held
        assert local.wiped() == before
    item = re.search(r"action_approval:[A-Za-z0-9:_-]+", held)
    assert item is not None, held
    shown = json.dumps(local.ask("approvals.get", {"approval_id": item[0]}))
    digest = re.search(r'"plan_digest": "([0-9a-f]{64})"', shown)
    assert digest is not None, shown
    decision = {"approval_id": item[0], "decision": "approved"}
    decision |= {"plan_digest": digest[1], "reason": "It may go."}
    refused = local.ask("approvals.decide", decision, page=False)
    assert refused["ok"] is False and local.wiped() == before, refused
    decided = local.ask("approvals.decide", decision)
    assert decided["ok"] is True, f"{decided}\n{local.logs()}"

    # The yes is for this call and no other one, and it counts once.
    other = json.dumps(again(_wipe("/something-else")))
    assert "PLAN_MISMATCH" in other and local.wiped() == before, other
    done = json.dumps(again())
    assert "APPROVAL_REQUIRED" not in done, f"{done}\n{local.logs()}"
    again()
    assert local.wiped() == [*before, f"/program-{way}"], done


def _run(host: _Local, order: dict[str, Any]) -> str:
    """The end of an agent run that makes one tool call and repeats what it was told."""
    url, proof = f"{host.stack['url']}/a2a", host.stack["proof"]

    def send(method: str, params: dict[str, Any]) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": "1", "method": method, "params": params}
        headers = {**proof, "Idempotency-Key": uuid.uuid4().hex}
        answer = httpx.post(
            url, json=body, headers=headers, timeout=120, trust_env=False
        )
        return dict(answer.json()["result"])

    text = f"{TOOL_CALL_TRIGGER} {json.dumps(order)}"
    message = {
        "role": "user",
        "messageId": uuid.uuid4().hex,
        "parts": [{"kind": "text", "text": text}],
    }
    configuration = {"blocking": False}
    sent = send("message/send", {"configuration": configuration, "message": message})
    seen: dict[str, Any] = {}

    def ended() -> bool:
        seen.update(send("tasks/get", {"id": sent["id"]}))
        return seen["status"]["state"] not in {"submitted", "working"}

    _wait(ended, timeout=180, what="the agent run")
    return json.dumps(seen).replace('\\"', '"')


#: An ordinary write of arbora's own and a connector call that can not be undone.
ASKED = {
    "ordinary": (
        "memory.write",
        {"key": "from-a-run", "value": {"text": "kept"}, "scope": "principal"},
        '"swapped":true',
    ),
    "destructive": ("fleet.call", _write("from-a-run"), "wrote:from-a-run"),
    "connector": ("fleet.call", _wipe("/from-a-run"), '"wiped":"/from-a-run"'),
}


@pytest.mark.spec("ARBORA-OPS-R867.14")
@pytest.mark.parametrize("kind", sorted(ASKED))
def test_what_a_run_asks_for_is_decided_by_the_person_and_never_by_the_run(
    local: _Local, kind: str
) -> None:
    op, params, proof = ASKED[kind]
    before, written = local.calls.count("write_note"), int(kind == "destructive")
    wiped = local.wiped()
    key = f"run-{kind}"
    call: dict[str, Any] = {"op": op, "params": params, "idempotency_key": key}
    asking = {**call, "require_plan": True}
    held = _run(local, {"tool": "act", "with": asking})
    assert "Do not repeat the call" in held, f"{held}\n{local.logs()}"
    # The same call again, with the plan (over MCP a plan that was asked for says so).
    call.update(execute=True, require_plan=True)
    plan = PLAN.search(held)
    assert plan is not None, f"{held}\n{local.logs()}"
    waiting = json.dumps(local.ask("approvals.list", {"state": "pending"}))
    item = re.search(r'"approval_id": "([^"]+)"', waiting)
    assert item is not None, waiting
    digest = re.search(r'"plan_digest": "([0-9a-f]{64})"', waiting)
    assert digest is not None, waiting
    decision = {
        "approval_id": item[1],
        "decision": "approved",
        "plan_digest": digest[1],
        "reason": "The note is wanted.",
    }

    by_run = {"op": "approvals.decide", "params": decision, "execute": True}
    refused = _run(local, {"tool": "act", "with": {**by_run, "idempotency_key": key}})
    assert "POLICY_DENIED" in refused or "PRINCIPAL_NOT_ALLOWED" in refused, refused
    retry = {**call, "plan_ref": plan[0]}
    waits = _run(local, {"tool": "act", "with": retry})
    assert "approval_pending" in waits, waits
    assert proof not in waits.replace(" ", ""), waits
    by_secret = local.ask("approvals.decide", decision, page=False)
    assert by_secret["ok"] is False, by_secret
    assert local.calls.count("write_note") == before
    assert local.wiped() == wiped

    decided = local.ask("approvals.decide", decision)
    assert decided["ok"] is True, f"{decided}\n{local.logs()}"
    done = _run(local, {"tool": "act", "with": retry})
    assert '"ok":true' in done.replace(" ", ""), f"{done}\n{local.logs()}"
    assert proof in done.replace(" ", ""), done
    assert local.calls.count("write_note") == before + written
    assert local.wiped() == wiped + ["/from-a-run"] * int(kind == "connector")


@pytest.mark.spec("ARBORA-OPS-R918.29")
def test_a_run_stops_orders_at_once_and_starts_none(local: _Local) -> None:
    """The connector has no proven release here, and the engine no experience."""
    before = local.wiped()
    params = {"server": "wiper", "tool": "emerald_orders_halt", "arguments": {}}
    call = {"op": "fleet.call", "params": params, "execute": True}
    done = _run(local, {"tool": "act", "with": {**call, "idempotency_key": "halt"}})
    assert '"halted":true' in done.replace(" ", ""), f"{done}\n{local.logs()}"
    assert local.wiped() == [*before, "halted"]
    chosen = {**params, "arguments": {"reason": "", "action": "submit"}}
    held = _run(
        local,
        {"tool": "act", "with": {**call, "params": chosen, "idempotency_key": "s"}},
    )
    assert "A person decides about this call" in held, held
    assert local.wiped() == [*before, "halted"]


@pytest.mark.spec("ARBORA-OPS-R867.14")
def test_a_run_keeps_its_own_notes_and_reports_without_a_question(
    local: _Local,
) -> None:
    note = {"key": "found", "value": {"text": "own note"}, "scope": "run"}
    call = {"op": "memory.write", "params": note, "execute": True}
    kept = _run(local, {"tool": "act", "with": {**call, "idempotency_key": "n"}})
    assert '"ok":true' in kept.replace(" ", ""), f"{kept}\n{local.logs()}"
    lasting = {**call, "params": {**note, "scope": "principal"}}
    held = _run(local, {"tool": "act", "with": {**lasting, "idempotency_key": "p"}})
    assert "CONFIRMATION_REQUIRED" in held, held
    # The engine answers both reports; what it refuses does not end the run.
    report = {"skill_ref": "skill:demo", "skill_version": "1"}
    report |= {"tried": "a", "expected": "b", "happened": "c"}
    said = _run(local, {"tool": "skills_friction_report", "with": report})
    assert '"state": "completed"' in said, f"{said}\n{local.logs()}"
    assert "FRICTION_SKILL_UNKNOWN" in said, said
    flag = {"target": "topic:demo", "kind": "missing", "observation": "it failed"}
    said = _run(local, {"tool": "knowledge_flag", "with": flag})
    assert '"state": "completed"' in said, f"{said}\n{local.logs()}"


@pytest.mark.spec("ARBORA-DEPLOY-R009.3", "ARBORA-OPS-R931.3")
def test_the_local_person_imports_an_ontology_and_the_engine_serves_it(
    local: _Local,
) -> None:
    iri = "https://example.org/shop"
    text = (
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        f"<{iri}> a owl:Ontology . <{iri}#Item> a owl:Class .\n"
    )
    digest = f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"
    wish = {"connector": "shop", "ontology_iri": iri, "version": "1.0.0"}
    wish |= {"ontology_ttl": text, "sha256": digest}
    done = local.confirmed("deploy.ontology.import", wish)
    assert done["ok"] is True, f"{done}\n{local.logs()}"
    assert done["result"]["sha256"] == digest
    listed = local.ask("ontology.schema.list", {})["result"]["dynamic_sources"]
    origins = [source["origin"] for source in listed]
    assert iri in [origin.get("ontology_iri") for origin in origins], origins


@pytest.mark.spec("ARBORA-DEPLOY-R009.3")
def test_an_imported_ontology_is_neither_changed_nor_taken_over(local: _Local) -> None:
    iri = "https://example.org/stock"

    def code(connector: str, name: str) -> str | None:
        text = f"<{iri}#{name}> a <http://www.w3.org/2002/07/owl#Class> .\n"
        digest = f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"
        wish = {"connector": connector, "ontology_iri": iri, "version": "1.0.0"}
        wish |= {"ontology_ttl": text, "sha256": digest}
        done = local.confirmed("deploy.ontology.import", wish)
        return (done.get("error") or {}).get("code")

    assert code("stock", "Item") is None, local.logs()
    assert code("stock", "Shelf") == "ONTOLOGY_DRIFT", local.logs()
    assert code("other", "Item") == "ONTOLOGY_DUPLICATE", local.logs()
