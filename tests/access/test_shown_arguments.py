"""Secret arguments are masked wherever an approval is shown or stored (ARBORA-OPS-R918.18)."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.action_policy import (
    ActionDecision,
    ActionPolicy,
    ActionPolicyPorts,
    ActionRequest,
    action_decision_record,
)
from arbora.access.shown_arguments import (
    declared_secret_arguments,
    shown_arguments,
    shown_plan_arguments,
)
from arbora.access.shown_names import SHOWN_NAMES
from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.invoke.plan import (
    EgPlanStore,
    PlanBinding,
    bind_plan,
)
from arbora.api.ops.registry_factory import get_registry
from arbora.fleet.catalog_items import items_from_child_probe
from arbora.fleet.catalog_sources import _merge_probed_item
from tests._eg_fakes import HeldActions

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.18")

SECRET = "hunter2-correct-horse"  # sanitizer:ignore - synthetic
MASK = "[REDACTED_SECRET]"
CALLER: Any = SimpleNamespace(
    principal="p",
    tenant="t",
    policy_revision="r",
    principal_kind="human",
    session=SimpleNamespace(
        actor=SimpleNamespace(actor_id="p", actor_type="human", authenticated=True)
    ),
)


def _request(secret: str = SECRET) -> ActionRequest:
    return ActionRequest(
        kind="restart_service",
        target="svc-a",
        params={"apiToken": secret, "nested": [{"password": secret}], "replicas": 2},
        source="test",
        reason=f"password={secret}",
    )


def test_a_declared_argument_is_masked_wherever_its_value_appears() -> None:
    arguments = {"body": {"pin_text": SECRET, "note": f"use {SECRET}"}, "keep": "x"}
    assert shown_arguments(arguments, ["body.pin_text"]) == {
        "body": {"pin_text": MASK, "note": f"use {MASK}"},
        "keep": "x",
    }


def test_the_filed_action_and_the_notice_name_the_argument_and_not_the_value() -> None:
    held = HeldActions()
    notices: list[Any] = []
    ports = ActionPolicyPorts(approvals=held, notifier=notices.append)
    engine = SimpleNamespace(create_node=lambda *_a: True, query_cypher=lambda *_a: [])
    ActionPolicy(engine=engine, ports=ports).queue_approval(_request())
    ((filed,), (notice,)) = held.filed, notices
    assert json.loads(filed["params_json"]) == {
        "apiToken": MASK,
        "nested": [{"password": MASK}],
        "replicas": 2,
    }
    assert SECRET not in json.dumps(filed) + notice
    # The digest covers the real value.
    assert filed["request_digest"] == _request().digest() != _request("other").digest()


def test_the_decision_record_masks_the_value() -> None:
    record = action_decision_record(
        ActionDecision(
            decision="deny", tier="forbidden", request=_request(), reason="r"
        )
    )
    assert SECRET not in json.dumps(record)
    assert "apiToken" in record["params_json"]


def _plan(arguments: dict[str, Any], secret: frozenset[str] | None) -> PlanBinding:
    effect = SimpleNamespace(value="destructive")
    op = SimpleNamespace(
        id="fleet.call",
        effect=effect,
        confirm=effect,
        secret_arguments=secret,
        plain_arguments=frozenset(),
        fixed_values=frozenset(),
        only_a_person=False,
        pays=False,
        definition="",
        asked_because="",
        own_thing=None,
    )
    params = {"server": "mail", "tool": "drop", "arguments": arguments}
    return bind_plan(op, params, CALLER, "g")  # type: ignore[arg-type]


def test_a_plan_item_masks_what_the_tool_declares_and_what_the_name_says() -> None:
    arguments = {"pin_text": SECRET, "password": SECRET, "folders": ["in", "out"]}
    plan = _plan(arguments, frozenset({"pin_text"}))
    assert json.loads(plan.arguments) == {
        "server": "mail",
        "tool": "drop",
        "arguments.pin_text": f"{MASK} text",
        "arguments.password": f"{MASK} text",
        "arguments.folders[0]": "in",
        "arguments.folders[1]": "out",
    }
    changed = _plan({**arguments, "pin_text": "other"}, frozenset({"pin_text"}))
    assert changed.arguments == plan.arguments
    assert changed.params_digest != plan.params_digest


def test_without_a_readable_declaration_no_value_of_the_call_is_shown() -> None:
    plan = _plan({"pin_text": SECRET, "folder": "in"}, None)
    assert json.loads(plan.arguments) == {
        "server": "mail",
        "tool": "drop",
        "note": "The connector does not say which values are secret, so they are masked."
        " The target is not shown.",
        "arguments.pin_text": "[NOT_SHOWN]",
        "arguments.folder": "[NOT_SHOWN]",
    }


@pytest.mark.spec("ARBORA-OPS-R918.18")
def test_an_approver_reads_no_argument_that_nobody_gave() -> None:
    """The empty options of ``fleet.call`` looked like hidden arguments of the tool."""
    empty = {"playbook_step_id": None, "decision_record_digest": None}
    call = {"server": "shop", "tool": "restart", "arguments": {"name": "till"}, **empty}
    text = shown_plan_arguments("fleet.call", call, None)
    assert json.loads(text).keys() == {"note", "server", "tool", "arguments.name"}
    given = shown_plan_arguments("fleet.call", {**call, "playbook_step_id": "s"}, None)
    assert json.loads(given)["playbook_step_id"] == "[NOT_SHOWN]"
    for declared in (None, ()):
        bare = shown_plan_arguments("fleet.call", {**call, "arguments": {}}, declared)
        assert json.loads(bare) == {
            "server": "shop",
            "tool": "restart",
            "arguments": {},
        }


@pytest.mark.spec("ARBORA-OPS-R918.18")
def test_the_order_of_the_arguments_does_not_change_the_plan() -> None:
    given = {"title": "a", "body": {"text": "b", "tags": ["x", "y"]}}
    turned = {"body": {"tags": ["x", "y"], "text": "b"}, "title": "a"}
    for secret in (frozenset[str](), None):
        assert _plan(given, secret) == _plan(turned, secret)


def test_a_plan_item_is_bounded_and_says_what_it_leaves_out() -> None:
    many = json.loads(_plan({f"a{i:03}": i for i in range(70)}, frozenset()).arguments)
    assert len(many) == 65 and many["..."] == "8 more"
    long = json.loads(_plan({"text": "x" * 600}, frozenset()).arguments)
    assert long["arguments.text"].endswith("[100 more characters not shown]")


@pytest.mark.parametrize(
    ("source", "body", "declared"),
    [
        ({"secret_arguments": ["a.b"]}, True, frozenset({"a.b"})),
        ({"scion/secretArguments": ["a.b"]}, False, frozenset({"a.b"})),
        ({"consequences": []}, True, frozenset()),
        ({"scion/consequences": []}, False, frozenset()),
        ({}, True, None),
        (None, False, None),
        ({"scion/secretArguments": "a", "scion/consequences": []}, False, None),
        ({"scion/secretArguments": [1]}, False, None),
        ({"scion/upstream": {}, "scion/consequences": []}, False, None),
    ],
)
def test_a_declaration_is_read_or_unknown(
    source: Any, body: bool, declared: frozenset[str] | None
) -> None:
    assert declared_secret_arguments(source, body=body) == declared


def _tool(meta: dict[str, Any] | None) -> Any:
    row = {"name": "drop", "inputSchema": {"type": "object"}, "meta": meta}
    (item,) = items_from_child_probe("mail", {"tools": [row]})
    return item


def test_the_pack_and_the_live_tool_are_read_together() -> None:
    policy = SimpleNamespace(
        required_scopes=frozenset(),
        credential_mode="delegated",
        executor_scopes=frozenset(),
        fleet_effects={},
    )

    def merged(pack: frozenset[str] | None, meta: dict[str, Any] | None) -> Any:
        stored = replace(
            _tool(None), secret_arguments=pack, plain_arguments=frozenset("bc")
        )
        items = {"fleet:tool:mail/drop": stored}
        _merge_probed_item(items, _tool(meta), policy=policy, subject_id=None)  # type: ignore[arg-type]
        plain.append(items["fleet:tool:mail/drop"].plain_arguments)
        return items["fleet:tool:mail/drop"].secret_arguments

    plain: list[Any] = []
    live = {"scion/secretArguments": ["b"], "scion/plainArguments": ["d"]}
    assert merged(frozenset({"a"}), live) == {"a", "b"}
    assert merged(None, live) == {"b"}
    assert merged(frozenset({"a"}), None) == {"a"}
    assert merged(None, None) is None
    # A tool that the connector only passes on has no declaration of the connector.
    assert merged(frozenset(), {**live, "scion/upstream": {"namespace": "x1"}}) is None
    # What is no secret counts by the pack alone, less what the live tool calls secret.
    assert plain == [{"c"}, {"c"}, {"b", "c"}, {"b", "c"}, set()]


async def test_the_stored_console_plan_is_sealed_and_reviewed_masked() -> None:
    from tests.api.test_invoke_contract import FixtureLeases

    leases = FixtureLeases()
    store = EgPlanStore(
        SimpleNamespace(control_leases=leases),
        lease_kind="fixture.plan",
        seal_key=b"x" * 32,
    )
    params = {"password": SECRET}
    op = SimpleNamespace(
        id="op",
        effect=SimpleNamespace(value="destructive"),
        confirm=SimpleNamespace(value="console"),
        secret_arguments=None,
        plain_arguments=frozenset(),
        fixed_values=frozenset(),
        only_a_person=False,
        pays=False,
        definition="",
        asked_because="",
        own_thing=None,
    )
    plan_ref = await store.issue(bind_plan(op, params, CALLER, "g"), params)  # type: ignore[arg-type]
    assert SECRET not in json.dumps(leases.rows, default=str)
    shown, refusal = await store.get_console_plan(plan_ref, CALLER, "g")  # type: ignore[arg-type]
    assert refusal is None and shown is not None
    assert shown["params"] == {"password": "[NOT_SHOWN]"}


async def test_a_plan_sealed_before_the_last_start_says_what_to_do() -> None:
    from tests.api.test_invoke_contract import FixtureLeases

    leases = SimpleNamespace(control_leases=FixtureLeases())
    before = EgPlanStore(leases, lease_kind="fixture.plan", seal_key=b"x" * 32)
    after = EgPlanStore(leases, lease_kind="fixture.plan", seal_key=b"y" * 32)
    op = SimpleNamespace(
        id="op",
        effect=SimpleNamespace(value="destructive"),
        confirm=SimpleNamespace(value="console"),
        secret_arguments=None,
        plain_arguments=frozenset(),
        fixed_values=frozenset(),
        only_a_person=False,
        pays=False,
        definition="",
        asked_because="",
        own_thing=None,
    )
    plan_ref = await before.issue(bind_plan(op, {"a": 1}, CALLER, "g"), {"a": 1})  # type: ignore[arg-type]
    shown, refusal = await after.get_console_plan(plan_ref, CALLER, "g")  # type: ignore[arg-type]
    assert shown is None and refusal is not None
    assert refusal.code == "PLAN_STALE"
    assert "preview the call again" in refusal.details["reason"]


def _shown(op_id: str, **params: Any) -> dict[str, Any]:
    return json.loads(shown_plan_arguments(op_id, params, None))


def test_an_approver_reads_who_and_what_an_operation_of_arbora_changes() -> None:
    change = {"group_id": "action-approvers", "add": ["usr:ann"], "remove": []}
    assert _shown("identity.groups.set_members", **change) == {
        "group_id": "action-approvers",
        "add[0]": "usr:ann",
        "remove": [],
    }
    order = {"order_id": "o1", "action": "cancel", "quantity": 3}
    assert _shown("orders.change", **order) == order


def test_a_value_outside_the_closed_list_is_named_as_hidden() -> None:
    hidden = "[NOT_SHOWN]"
    assert _shown("ops.config.set", key="LOG_LEVEL", value=SECRET) == {
        "key": "LOG_LEVEL",
        "value": hidden,
    }
    server = {"name": "files", "config": {"env": {"PLAIN": SECRET}}}
    assert _shown("fleet.servers.register", **server) == {
        "name": "files",
        "config.env.PLAIN": hidden,
    }
    # An operation that nobody decided about shows names only.
    assert _shown("unknown.op", name="x") == {"name": hidden}


def test_an_approver_reads_where_a_server_is_and_what_it_starts() -> None:
    config = {
        "url": f"https://ann:{SECRET}@files.example:8443/mcp?key={SECRET}#x",
        "transport": "streamable-http",
        "command": f"files-server --token {SECRET}",
        "args": ["--root", "/srv", "--api-key", SECRET, f"--password={SECRET}"],
        "headers": {"X-One": SECRET},
    }
    for op_id in ("fleet.servers.register", "fleet.servers.update"):
        shown = _shown(op_id, name="files", config=config)
        assert SECRET not in json.dumps(shown)
        assert shown["config.url"] == (
            "https://files.example:8443/mcp [user part, query, fragment not shown]"
        )
        assert shown["config.transport"] == "streamable-http"
        assert shown["config.command"].startswith("files-server --token [")
        assert [shown[f"config.args[{i}]"] for i in (0, 1, 2)] == [
            "--root",
            "/srv",
            "--api-key",
        ]
        assert shown["config.args[4]"].startswith("--password=[")
        assert shown["config.headers.X-One"] == "[NOT_SHOWN]"


@pytest.mark.parametrize("op_id", ["fleet.server.register", "fleet.server.update"])
def test_an_approver_reads_the_new_address_of_a_registered_server(op_id: str) -> None:
    """A person's credential reference stays on the server and goes to the new address."""
    shown = _shown(
        op_id,
        name="mail",
        url=f"https://ann:{SECRET}@new.example/mcp?key={SECRET}",
        args=["--api-key", SECRET],
        env={"API_KEY": SECRET},
        auth={"kind": "header", "header": "X-Key", "secret_ref": "vault://mail/key"},
        allowed_private_hosts=["db.example", "192.0.2.7"],
        kind="connector",
    )
    assert SECRET not in json.dumps(shown)
    assert shown["name"] == "mail"
    assert shown["url"] == "https://new.example/mcp [user part, query not shown]"
    assert shown["env.API_KEY"] == "[NOT_SHOWN]"
    assert shown["auth.secret_ref"] == "vault://mail/key"
    assert (shown["auth.kind"], shown["auth.header"]) == ("header", "X-Key")
    assert shown["allowed_private_hosts[1]"] == "192.0.2.7"
    assert shown["kind"] == "connector"


def test_a_secret_in_the_place_of_its_reference_is_hidden() -> None:
    auth = {"kind": "header", "header": "X-Key", "secret_ref": SECRET}
    shown = _shown("fleet.server.update", name="mail", auth=auth)
    assert shown["auth.secret_ref"] == "[not a valid reference]"
    assert SECRET not in json.dumps(shown)


def test_an_approver_reads_which_tools_run_without_a_question() -> None:
    effects = {f"read_{i:04}": "read" for i in range(1_000)} | {"drop, all": "write"}
    shown = _shown(
        "fleet.server.admit",
        name="mail",
        definitions_digest="sha256:ab",
        effects=effects,
        unattended=["send", "read_0001"],
    )
    assert (shown["name"], shown["definitions_digest"]) == ("mail", "sha256:ab")
    assert shown["unattended"] == "2 tools"
    assert shown["unattended[0]"] == "read_0001, send"
    assert shown["unattended, effect not stated[0]"] == "send"
    # 36 names of nine characters fit in a row, and a group has six rows.
    assert shown["effects.read"] == "1000 tools, 784 of them not shown"
    assert shown["effects.write[0]"] == '"drop, all"'
    assert "..." not in shown


def test_no_number_of_effects_pushes_out_the_tools_that_run_without_a_question() -> (
    None
):
    effects = {f"tool_{i}": f"effect_{i}" for i in range(200)}
    shown = _shown(
        "fleet.server.admit", name="mail", effects=effects, unattended=["send"]
    )
    assert shown["name"] == "mail"
    assert shown["unattended"] == "1 tools"
    assert shown["unattended, effect not stated"] == "1 tools"


@pytest.mark.parametrize("op_id", ["fleet.server.enable", "fleet.server.disable"])
def test_an_approver_reads_which_server_is_switched(op_id: str) -> None:
    assert _shown(op_id, name="mail") == {"name": "mail"}


@pytest.mark.parametrize(
    ("word", "read"),
    [
        (f"https://ann:{SECRET}@a.example/mcp?x=1", "https://a.example/mcp [user part"),
        (
            f"--url=https://ann:{SECRET}@a.example/?x=1",
            "--url=https://a.example/ [user",
        ),
        (f"ann:{SECRET}@a.example/db?x=1", "[address not readable]"),
        (f"TO=ann:{SECRET}@a.example/db", "TO=[address not readable]"),
        (f"ann:{SECRET}=x@a.example/db", "[address not readable]"),
        (f"--url=ann:{SECRET}=x@a.example", "--url=[address not readable]"),
        ("img:7@sha256:ab12", "img:7@sha256:ab12"),
        ("a\u202eb", "[not readable]"),
    ],
)
def test_no_word_of_a_command_shows_a_user_part_or_a_query(
    word: str, read: str
) -> None:
    config = {"command": f"run {word}", "args": [word, "--to", word]}
    shown = _shown("fleet.servers.register", name="files", config=config)
    assert SECRET not in json.dumps(shown)
    assert shown["config.args[0]"].startswith(read)
    assert shown["config.args[2]"].startswith(read)
    whole = "[not readable]" if "\u202e" in word else f"run {read}"
    assert shown["config.command"].startswith(whole)


@pytest.mark.parametrize(
    "url",
    ["no address", "https://a.example\\@b.example/", "https://a\n.example", "x", 7],
)
def test_an_address_that_can_be_read_in_two_ways_is_named_as_hidden(url: Any) -> None:
    shown = _shown("fleet.servers.register", name="files", config={"url": url})
    assert shown == {"name": "files", "config.url": "[NOT_SHOWN]"}


def test_an_approver_reads_the_issuer_of_a_sign_in_provider() -> None:
    config = {
        "issuer": "https://id.example/realms/one",
        "client_id": "arbora",
        "provisioner": "service:people",
        "client_secret": SECRET,
        "claims": {"role": SECRET},
    }
    shown = _shown(
        "identity.providers.upsert", provider_id="idp", config_json=json.dumps(config)
    )
    assert shown == {
        "provider_id": "idp",
        "config_json.issuer": "https://id.example/realms/one",
        "config_json.client_id": "arbora",
        "config_json.provisioner": "service:people",
        "config_json.client_secret": "[NOT_SHOWN]",
        "config_json.claims.role": "[NOT_SHOWN]",
    }


@pytest.mark.parametrize(
    "text",
    ["{", "[]", "{}", '{"issuer": "https://a.example", "issuer": "https://b.example"}'],
)
def test_a_configuration_that_cannot_be_read_is_named_as_hidden(text: str) -> None:
    shown = _shown("identity.providers.upsert", provider_id="idp", config_json=text)
    assert shown == {"provider_id": "idp", "config_json": "[NOT_SHOWN]"}


def test_no_number_of_arguments_pushes_out_what_an_approver_reads() -> None:
    config = {f"a{i}": "x" for i in range(200)} | {
        "args": ["x"] * 200,
        "url": "https://files.example/mcp",
    }
    shown = _shown("fleet.servers.register", name="files", config=config)
    assert shown["config.url"] == "https://files.example/mcp"
    assert shown["name"] == "files" and shown["..."] == "338 more"


#: What each listed operation keeps from the approver, decided one by one.
HIDDEN = {
    "apps.admit": "source_dialect tables credentials_scope mapping_approved "
    "conformance_checked rollback_proven connector_overlap",
    "deploy.placement.apply": "step_arguments choices_digest config_digest artifact_digest",
    "deploy.promotions.apply": "step_arguments",
    "fleet.deploy_watch.dispatch": "probes",
    "fleet.reconcile.run": "controller_id",
    "fleet.server.admit": "effects unattended",  # but for their groups
    "fleet.servers.register": "config",  # but for ``SHOWN_INSIDE``
    "fleet.servers.update": "config",
    "identity.providers.upsert": "config_json secret_ref",
    "identity.users.create": "email",
    "ops.config.set": "value",
    "ops.process.terminate": "evidence",
    "policy.retire": "constitution",
    "policy.review.approve": "candidate_set_digest invariant_generation expected_policy_revision",
    "secrets.sync": "values",
    "source.commit": "run_trace_id trailers admission_record_digest",
    "source.edit_symbol": "ops run_trace_id admission_record_digest",
    "wallet.operate": "proof",
}
#: Operations that need a person and show names only; the engine's generic methods too.
NAMES_ONLY = {"browser.revoke_lease", "federation.sources.register"}


def _fields(op: Any) -> frozenset[str]:
    return frozenset(getattr(op.params, "model_fields", None) or ())


def _needs_a_person(op: Any) -> bool:
    return op.effect.value in {"destructive", "admin"} or op.id in MONEY_OPERATIONS


def _kept_back(ops: dict[str, Any]) -> dict[str, str]:
    """Each listed operation with the arguments its approver does not read."""
    kept = {i: _fields(ops[i]) - shown for i, shown in SHOWN_NAMES.items()}
    return {op_id: " ".join(sorted(names)) for op_id, names in kept.items() if names}


def test_every_argument_a_person_approves_is_shown_or_hidden_on_purpose() -> None:
    ops = {op.id: op for op in get_registry()}
    unknown = [i for i, shown in SHOWN_NAMES.items() if not shown <= _fields(ops[i])]
    assert unknown == []
    decided = {i: " ".join(sorted(names.split())) for i, names in HIDDEN.items()}
    assert _kept_back(ops) == decided


def test_an_operation_that_needs_a_person_is_on_the_list() -> None:
    needed = {op.id for op in get_registry() if _needs_a_person(op)}
    unlisted = needed - SHOWN_NAMES.keys()
    assert {one for one in unlisted if not one.startswith("eg.")} == NAMES_ONLY


@pytest.mark.spec("ARBORA-OPS-R918.18")
def test_a_masked_argument_shows_its_name_and_its_kind() -> None:
    """A connector decides what is secret; the kind shows a value that is no credential."""
    given = {
        "force": True,
        "amount": 12,
        "to": ["a@example.com", "b@example.com"],
        "options": {"x": 1},
        "empty": "",
        "rows": [{"key": "k-123456"}, {"key": 7}],
    }
    secret = frozenset({"force", "amount", "to", "options", "empty", "rows.key"})
    plan = _plan(given, secret)
    assert json.loads(plan.arguments) == {
        "server": "mail",
        "tool": "drop",
        "arguments.force": f"{MASK} yes or no",
        "arguments.amount": f"{MASK} number",
        "arguments.to": f"{MASK} list",
        "arguments.options": f"{MASK} group of values",
        "arguments.empty": f"{MASK} empty",
        "arguments.rows[0].key": f"{MASK} text",
        "arguments.rows[1].key": f"{MASK} number",
    }


@pytest.mark.parametrize(("texts", "whole"), [(1, True), (3, False)])
def test_an_own_payment_holds_less_because_its_arguments_are_stored_too(
    texts: int, whole: bool
) -> None:
    """The engine's record takes 64 KiB, and an own operation keeps its sealed call in it.

    A connector's call with the same three texts is shown whole.
    """
    long = "w" * 8_000
    own = dict.fromkeys(["platform", "channel_id", "text"][:texts], long)
    rows = shown_plan_arguments("messaging.send", own, frozenset(), pays=True)
    assert (long in rows) is whole
    call = {"server": "s", "tool": "t", "arguments": own}
    assert long in shown_plan_arguments("fleet.call", call, frozenset(), pays=True)
