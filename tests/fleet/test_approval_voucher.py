"""arbora signs one approved call for a connector that shares a key (R103.5, R103.6).

The connector is a real process with the connector library as it ships. Only the engine's
leases and the answer who approved are stand-ins.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.mcp.call_context import RECEIPT_META_KEY

from arbora.api.domain.fleet.approval_proof_models import ApprovedPlan
from arbora.api.domain.fleet.plan_confirmation import confirmed_plan_call
from arbora.core.settings import mcp_config_path
from arbora.fleet import approval_voucher, proxied_calls
from arbora.fleet.approval_voucher import ApprovalVouchers
from arbora.fleet.configured_fleet import ConfiguredView, configured_file
from arbora.fleet.operator_file import Writer
from arbora.fleet.server_registry import install_registry_view
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.conftest import stdio_fleet_authority  # noqa: F401
from tests.fleet.external_support import declare, free_port, serve
from tests.fleet.test_approval_proof import Engine

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.spec("ARBORA-FLEET-R103.5"),
    pytest.mark.usefixtures("stdio_fleet_authority"),
]

SCRIPT = Path(__file__).parent.parent / "_voucher_connector.py"
KEY = "v" * 43


class Host:
    """One arbora with configured connectors, over the real multiplexer."""

    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, servers: dict[str, Any]
    ) -> None:
        declare(servers)
        config = mcp_config_path()
        self.effects = tmp_path / "effects"
        self.engine = Engine()
        entries, _writer = configured_file(config, ("127.0.0.1",))
        self.view = ConfiguredView(entries, writer=Writer.OPERATOR)
        self.view.replace(())
        install_registry_view(self.view)
        self.mux = multiplexer_from_fixture(
            tmp_path / "c.json", mcp_http_allowed_private_hosts=("127.0.0.1",)
        )
        self.approval: Any = SimpleNamespace(
            person="person-7", subject="usr:ada", sole_approver=False, standing=False
        )
        self.vouchers = ApprovalVouchers(
            leases=self.engine, registration=self._registration, approved=self._approved
        )
        self.made: list[str] = []
        self.at_signing: list[Any] = []
        real = approval_voucher.issue_voucher

        def noted(key: str, **said: Any) -> str:
            text = real(key, **said)
            (record,) = [
                kept
                for kept in self.engine.records.values()
                if kept["grant"]["approval_id"] == said["approval_id"]
            ]
            self.at_signing.append((record["status"], said["arguments"]))
            self.made.append(text)
            return text

        monkeypatch.setattr(approval_voucher, "issue_voucher", noted)

    async def start(self) -> Host:
        for item in self.view.snapshot():
            await self.mux.apply_registration(item.name, item.child_config())
        return self

    async def _registration(self, name: str) -> Any:
        return self.view.get(name)

    async def _approved(self, _plan: ApprovedPlan) -> Any:
        if self.approval is None:
            raise PermissionError("nobody approved")
        return self.approval

    def done(self) -> list[str]:
        return self.effects.read_text().split() if self.effects.exists() else []

    async def call(
        self,
        tool: str = "wipe",
        *,
        plan: int | None = 1,
        server: str = "wiper",
        confirmed: bool = False,
        binding: Any = None,
        **arguments: Any,
    ) -> Any:
        """One call; ``plan`` is the approved plan it runs under."""
        arguments = arguments or {"path": f"/file-{plan}"}
        said = binding or SimpleNamespace(principal_kind="human", params_digest="ab")
        approved = ApprovedPlan(
            f"arbora_plan:{plan}", f"action_approval:{plan}", "t", "usr:bob", said
        )
        scope = (
            nullcontext("action_approval:unsigned")
            if plan is None
            else self.vouchers.opened(approved, server, tool, arguments, lifetime_s=60)
        )
        mark = confirmed_plan_call(server, tool) if confirmed else nullcontext()
        async with scope as reference:
            with mark:
                return await self.mux.call_admitted_child_once(
                    server, tool, arguments, approval_ref=reference
                )


def _code(result: Any) -> str:
    return "" if not result.is_error else result.structured_content["error"]["code"]


def _child(tmp_path: Path, **more: Any) -> dict[str, Any]:
    return {
        "command": sys.executable,
        "args": [str(SCRIPT)],
        "env": {"EFFECTS": str(tmp_path / "effects"), **more},
    }


@pytest.fixture
async def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    yield await Host(tmp_path, monkeypatch, {"wiper": _child(tmp_path)}).start()
    install_registry_view(None)


async def test_an_approved_call_of_a_started_child_runs_once(host: Host) -> None:
    refused = await host.call(plan=None, path="/a")
    assert _code(refused) == "CHILD_NOT_EXECUTED"
    assert host.done() == []
    assert not (await host.call(path="/a")).is_error
    assert host.done() == ["/a"]
    again = await host.call(path="/a")
    assert _code(again) == "APPROVAL_REQUIRED"
    assert host.done() == ["/a"] and len(host.made) == 1
    seen = await host.call("saw_key", plan=None)
    assert seen.structured_content == {"seen": False}


async def test_the_approval_is_used_up_before_the_voucher_is_made(host: Host) -> None:
    """Also when two calls come at the same time, one of them gets a voucher."""
    answers = await asyncio.gather(*(host.call(path="/a") for _ in range(3)))
    assert sorted(map(_code, answers)) == ["", "APPROVAL_REQUIRED", "APPROVAL_REQUIRED"]
    assert host.at_signing == [("consumed", {"path": "/a"})]
    assert host.done() == ["/a"]


@pytest.mark.parametrize(
    "arguments",
    [
        {"path": "/a", "dry_run": False},
        {"path": "zwölf € \U0001f512 \\ \" ' \n"},
        {"path": "/a/" + "x" * 5000},
    ],
    ids=["a default that is spelled out", "text", "long"],
)
async def test_the_signed_arguments_are_those_that_are_sent(
    host: Host, arguments: dict[str, Any]
) -> None:
    answer = await host.call(**arguments)
    assert _code(answer) == ""
    assert host.at_signing == [("consumed", arguments)]


async def test_a_question_of_the_tool_is_answered_from_the_plan(host: Host) -> None:
    answer = await host.call("wipe_after_question", confirmed=True)
    assert _code(answer) == "" and host.done() == ["/file-1"]
    unconfirmed = await host.call("wipe_after_question", plan=2)
    assert unconfirmed.structured_content == {"cancelled": True}
    assert host.done() == ["/file-1"]


@pytest.mark.spec("ARBORA-FLEET-R103.6")
async def test_a_connector_that_dies_leaves_the_outcome_unknown(host: Host) -> None:
    answer = await host.call("wipe_and_die")
    assert _code(answer) == "INDETERMINATE"
    assert host.done() == ["/file-1"]


@pytest.mark.spec("ARBORA-FLEET-R101.60")
async def test_the_session_of_one_call_asks_the_switches_before_it_sends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the check in front of the session is missing on some way."""
    entry = {**_child(tmp_path), "disabledTools": ["wipe"]}
    host = await Host(tmp_path, monkeypatch, {"wiper": entry}).start()
    monkeypatch.setattr(proxied_calls, "_way_of", lambda *_call: "send")
    assert (await host.call()).is_error and host.done() == []
    install_registry_view(None)


async def test_nobody_approved_so_nothing_is_signed(host: Host) -> None:
    host.approval = None
    assert _code(await host.call()) == "APPROVAL_REQUIRED"
    assert not host.made and host.done() == []


@pytest.mark.parametrize(
    "change", [{"desired": "disabled"}, {"args": ("other.py",)}, {"proof_failed": "X"}]
)
async def test_a_changed_registration_gets_no_voucher(
    host: Host, change: dict[str, Any]
) -> None:
    """The administrator changes the connector while the session of the call opens."""
    was = host.view.get("wiper")
    assert was is not None

    async def changed(_name: str) -> Any:
        return was.model_copy(update=change)

    host.vouchers.registration = changed
    assert _code(await host.call()) == "POLICY_DENIED"
    assert not host.made and host.done() == []


async def test_the_voucher_stands_in_no_log_and_no_record(
    host: Host, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("mcp_multiplexer").setLevel(logging.DEBUG)
    answers = [await host.call(), await host.call("wipe_and_die", plan=2)]
    told = "".join(answer.model_dump_json() for answer in answers)
    kept = json.dumps(list(host.engine.records.values()))
    assert len(host.made) == 2
    for voucher in host.made:
        signature = voucher.split(".")[1]
        nonce = json.loads(voucher.split(".", 2)[2])["nonce"]
        for secret in (signature, nonce):
            assert secret not in told + kept + caplog.text


def _basis(result: Any) -> str:
    """What the connector's own receipt says that the approval rests on."""
    return str((result.meta or {})[RECEIPT_META_KEY]["approval_basis"])


@pytest.mark.spec("ARBORA-FLEET-R103.7")
async def test_the_connector_records_what_arbora_said_of_the_approval(
    host: Host,
) -> None:
    """An own approval is the person's in person, or one that was given beforehand."""
    assert _basis(await host.call(plan=1)) == "another_person"
    host.approval.subject, host.approval.sole_approver = "usr:bob", True
    assert _basis(await host.call(plan=2)) == "sole_approver_in_person"
    host.approval.sole_approver, host.approval.standing = False, True
    assert _basis(await host.call(plan=3)) == "standing_approval"
    assert host.done() == ["/file-1", "/file-2", "/file-3"]


@pytest.mark.spec("ARBORA-FLEET-R103.7")
async def test_a_connector_that_wants_a_person_gets_one_from_then_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    strict = _child(tmp_path, CONNECTOR_APPROVAL_ACCEPT_STANDING="false")
    host = await Host(tmp_path, monkeypatch, {"wiper": strict}).start()
    held = host.mux.fleet.declarations
    assert held.takes_standing("wiper", "wipe")
    host.approval.standing = True
    refused = await host.call(plan=1)
    assert _code(refused) == "CHILD_NOT_EXECUTED"
    assert "then a person decides it" in str(refused.structured_content)
    assert not held.takes_standing("wiper", "wipe")
    assert held.takes_standing("wiper", "wipe_twice")
    host.approval.standing = False
    assert _code(await host.call(plan=2)) == ""
    assert host.done() == ["/file-2"]
    held.forget("wiper")
    assert held.takes_standing("wiper", "wipe")
    install_registry_view(None)


async def test_a_run_is_not_the_person_who_approved_it(host: Host) -> None:
    """Whoever approves what an own run asked for approves no request of their own."""
    host.approval.subject = host.approval.person = "usr:bob"
    refused = await host.call(plan=1)
    assert _code(refused) == "CHILD_NOT_EXECUTED"
    run = SimpleNamespace(asked_by_run="workitem:7", asked_over="agent run")
    assert _code(await host.call(plan=2, binding=run)) == ""
    assert host.done() == ["/file-2"]


def _on_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, name: str
) -> tuple[Any, Callable[[str], None]]:
    """The connector on a port in this process; a second value starts it anew."""
    from scion_sdk.mcp import approval_voucher as connector_side

    from tests._voucher_connector import build

    def restart(new: str) -> None:
        monkeypatch.setenv("CONNECTOR_APPROVAL_VOUCHER_KEY", new)
        monkeypatch.setenv("CONNECTOR_APPROVAL_CONNECTOR", name)
        connector_side._take_voucher_key()

    monkeypatch.setenv("EFFECTS", str(tmp_path / "effects"))
    monkeypatch.setenv("CONNECTOR_APPROVAL_VOUCHER_KEY", key)
    monkeypatch.setenv("CONNECTOR_APPROVAL_CONNECTOR", name)
    listener = ["--transport", "streamable-http", "--host", "127.0.0.1"]
    _args, connector = build([*listener, "--auth-type", "none"])
    return connector.http_app(path="/mcp", stateless_http=True), restart


def _logged_nothing(text: str, host: Host) -> bool:
    """No voucher and no argument of a call is in the log."""
    signatures = [made.split(".")[1] for made in host.made]
    return bool(signatures) and not any(s in text for s in ("/file-1", *signatures))


async def test_a_connector_on_a_port_takes_the_key_that_the_fleet_file_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("mcp.client.streamable_http").setLevel(logging.DEBUG)
    app, restart = _on_port(tmp_path, monkeypatch, KEY, "ported")
    port = free_port()
    monkeypatch.setenv("PORTED_VOUCHERS", KEY)
    entry = {"url": f"http://127.0.0.1:{port}/mcp", "kind": "connector"}
    servers = {
        "ported": {**entry, "voucher_key_ref": "env://PORTED_VOUCHERS"},
        "keyless": {**entry, "url": f"http://127.0.0.1:{port}/mcp/"},
    }
    with serve(app, port):
        host = await Host(tmp_path, monkeypatch, servers).start()
        assert _code(await host.call(server="ported")) == ""
        # Without a named key there is no voucher, and the connector refuses the call.
        refused = await host.call(server="keyless", plan=2)
        assert _code(refused) == "CHILD_NOT_EXECUTED" and len(host.made) == 1
        # The connector came back with another key; arbora's setting is the old one.
        restart("w" * 43)
        refused = await host.call(server="ported", plan=3)
        assert (
            "approval_voucher_forged" in refused.structured_content["error"]["message"]
        )
        monkeypatch.setenv("PORTED_VOUCHERS", "w" * 43)
        assert _code(await host.call(server="ported", plan=4)) == ""
        monkeypatch.delenv("PORTED_VOUCHERS")
        assert _code(await host.call(server="ported", plan=5)) == "APPROVAL_REQUIRED"
    assert host.done() == ["/file-1", "/file-4"]
    # The client library logs each message at DEBUG, with the voucher and the arguments.
    assert _logged_nothing(caplog.text, host)
    install_registry_view(None)


@pytest.mark.spec("ARBORA-FLEET-R103.7")
async def test_a_connector_without_a_key_is_judged_in_the_same_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The approval ended while the session opened: nothing is sent, key or no key."""
    app, _restart = _on_port(tmp_path, monkeypatch, KEY, "keyless")
    port = free_port()
    entry = {"url": f"http://127.0.0.1:{port}/mcp", "kind": "connector"}
    with serve(app, port):
        host = await Host(tmp_path, monkeypatch, {"keyless": entry}).start()
        held, host.approval = host.approval, None
        assert _code(await host.call(server="keyless")) == "APPROVAL_REQUIRED"
        host.approval = held
        # The connector is asked, and the approval counts once as with a key.
        asked = await host.call(server="keyless", plan=2)
        assert _code(asked) == "CHILD_NOT_EXECUTED"
        again = await host.call(server="keyless", plan=2)
        assert _code(again) == "APPROVAL_REQUIRED"
    assert host.made == [] and host.done() == []
    install_registry_view(None)


async def test_an_outside_server_gets_no_key_and_no_voucher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    servers = {"outside": {**_child(tmp_path), "kind": "external"}}
    host = await Host(tmp_path, monkeypatch, servers).start()
    assert not host.vouchers.covers("t", "outside")
    refused = await host.call(server="outside")
    assert refused.is_error and not host.made and host.done() == []
    install_registry_view(None)


async def test_a_literal_key_in_the_fleet_file_is_not_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = {"url": "http://127.0.0.1:9/mcp", "voucher_key_ref": KEY}
    host = Host(tmp_path, monkeypatch, {"literal": entry})
    held = host.view.get("literal")
    assert held is not None
    assert (held.voucher_key_ref, held.refused) == ("", ("voucher_key_ref",))
    assert KEY not in held.model_dump_json()
    install_registry_view(None)
