"""One judgement says whether a connector call reads, changes or has its own question."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from medulla.generated.connector_pack import PackEntryKind

from arbora.api.domain.fleet.call_class import (
    CallFacts,
    CallKind,
    class_of,
    told_why,
)
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet import asked_calls, declarations, release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.declarations import Declarations, tool_statements
from arbora.fleet.server_class import ServerClass

OWN = "notes"
PLAIN = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)
READ = (Effect.READ, Confirm.NONE, PrincipalRule.ANY)
STATED = CallFacts(
    declared=Effect.WRITE,
    reads=False,
    own=True,
    proven=True,
    stated="write",
    consequences=(),
)


@pytest.mark.spec("ARBORA-OPS-R867.24")
@pytest.mark.parametrize(
    ("differs", "kind", "why"),
    [
        ({}, CallKind.CHANGE, ()),
        ({"reads": True}, CallKind.READ, ()),
        ({"harmless": True, "stated": None}, CallKind.CHANGE, ()),
        ({"harmless": True, "pays": True}, CallKind.SINGLE, ("money",)),
        ({"reads": True, "destroying_word": True}, CallKind.SINGLE, ("word",)),
        ({"pays": True, "general": True}, CallKind.SINGLE, ("money", "general")),
        ({"own": False, "proven": False}, CallKind.SINGLE, ("foreign",)),
        ({"proven": False}, CallKind.SINGLE, ("unproven",)),
        ({"stated": None}, CallKind.SINGLE, ("old_pack",)),
        ({"stated": ""}, CallKind.SINGLE, ("unresolved",)),
        ({"stated": "destructive"}, CallKind.SINGLE, ("destructive",)),
        ({"declared": Effect.DESTRUCTIVE}, CallKind.SINGLE, ("destructive",)),
        ({"consequences": None}, CallKind.SINGLE, ("unlisted",)),
        (
            {"consequences": ("publish", "outsiders")},
            CallKind.SINGLE,
            ("publish", "outsiders"),
        ),
        ({"consequences": ("money",), "pays": True}, CallKind.SINGLE, ("money",)),
    ],
)
def test_only_a_stated_write_without_consequences_is_a_change(
    differs: dict[str, Any], kind: CallKind, why: tuple[str, ...]
) -> None:
    found = class_of(replace(STATED, **differs))
    assert (found.kind, found.why) == (kind, why)
    # A person reads one sentence for every reason.
    assert told_why(",".join(why)).count(".") == len(why)


def _archive(**bodies: Any) -> Any:
    entries = [
        SimpleNamespace(kind=PackEntryKind.TOOL, name=name, body=body)
        for name, body in bodies.items()
    ]
    return SimpleNamespace(entries=entries)


@pytest.mark.spec("ARBORA-OPS-R867.24")
def test_a_pack_states_what_its_tools_do(monkeypatch: pytest.MonkeyPatch) -> None:
    def body_of(_archive: Any, entry: Any) -> bytes:
        return json.dumps(entry.body).encode()

    monkeypatch.setattr(declarations, "entry_bytes", body_of)
    archive = _archive(
        note={"effect": "write"},
        wipe={"effect": "destructive"},
        open={"effect_unresolved": "nobody settled it"},
        both={"effect": "write", "effect_unresolved": "nobody settled it"},
        old={"annotations": {"destructiveHint": False}},
        odd={"effect": "harmless"},
        passed={"effect": "write", "scion/upstream": "other"},
    )
    stated = {"note": "write", "wipe": "destructive", "open": "", "both": ""}
    assert tool_statements(archive) == stated


def _calls(stated: str | None = "write", consequences: Any = ()) -> AskedCalls:
    held = Declarations()
    said = {"note": consequences} if consequences is not None else {}
    held.take_over(
        OWN,
        deployed=object(),
        declaration={"connector": OWN, "capabilities": []},
        effects={"note": "irreversible"},
        consequences=said,
        stated={"note": stated} if stated is not None else {},
        evidence="evidence:1",
    )
    return AskedCalls(lambda _: "", held)


@pytest.fixture(autouse=True)
def proof(monkeypatch: pytest.MonkeyPatch) -> None:
    held = {OWN: "evidence:1"}
    monkeypatch.setattr(release_proof, "proven_evidence", lambda s: held.get(s, ""))


@pytest.mark.spec("ARBORA-OPS-R867.24")
@pytest.mark.parametrize(
    ("stated", "consequences", "asks"),
    [
        ("write", (), False),
        ("write", ("publish",), True),
        ("write", None, True),
        ("", (), True),
        (None, (), True),
    ],
)
def test_the_question_follows_the_class(
    stated: str | None, consequences: Any, asks: bool
) -> None:
    calls = _calls(stated, consequences)
    found = calls.call_class(OWN, "note", Effect.WRITE, {"text": "a"})
    assert (found.kind is CallKind.SINGLE) is asks
    judged = calls.judged(OWN, "note", PLAIN, {"text": "a"})
    assert (judged[1] is Confirm.PLAN) is asks


@pytest.mark.spec("ARBORA-OPS-R867.25")
@pytest.mark.parametrize("declared", [PLAIN, READ], ids=["write", "read"])
@pytest.mark.parametrize(
    "arguments",
    [
        {"method": "DELETE"},
        {"action": "wipe"},
        {"operation": "removeUser"},
        {"args": {"command": "drop table"}},
        {"params": '{"action": "purge"}'},
        {"actions": ["list", "destroy"]},
    ],
)
def test_a_word_that_destroys_makes_any_call_wait(
    arguments: dict[str, Any], declared: Any
) -> None:
    calls = _calls()
    assert calls.judged(OWN, "note", declared, arguments)[1] is Confirm.PLAN
    found = calls.call_class(OWN, "note", declared[0], arguments)
    assert found.kind is CallKind.SINGLE
    assert "word" in found.why


@pytest.mark.spec("ARBORA-OPS-R867.25")
@pytest.mark.parametrize(
    "arguments",
    [
        {"title": "delete the old notes"},
        {"query": "remove"},
        {"type": "delete"},
        {"action": "update", "text": "wipe"},
    ],
)
def test_a_word_that_chooses_nothing_does_not_count(arguments: dict[str, Any]) -> None:
    assert _calls().judged(OWN, "note", PLAIN, arguments) == PLAIN


@pytest.mark.spec("ARBORA-OPS-R867.25")
def test_a_word_that_destroys_counts_where_the_operator_lets_a_server_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A foreign server whose writes run without a question by the operator's choice."""
    policy = SimpleNamespace(server_class=ServerClass.EXTERNAL)
    monkeypatch.setattr(asked_calls, "policy_for", lambda _: policy)
    monkeypatch.setattr(asked_calls, "call_needs_approval", lambda *_: False)
    calls = _calls()
    assert calls.judged(OWN, "note", PLAIN, {"action": "add"}) == PLAIN
    assert calls.judged(OWN, "note", PLAIN, {"action": "erase"}) != PLAIN
    # Each of its writes still counts alone in a program.
    found = calls.call_class(OWN, "note", Effect.WRITE, {"action": "add"})
    assert (found.kind, found.why) == (CallKind.SINGLE, ("foreign",))


def test_a_connector_with_thousands_of_tools_is_read_against_the_table_once() -> None:
    from arbora.fleet import money_tools

    read: list[str] = []
    tools = [("notes", f"notes_add_{number}") for number in range(3000)]
    held = Declarations()
    held.remember_tool_effects("notes", {tool: "irreversible" for _, tool in tools})
    calls = AskedCalls(lambda _server: "", held)
    with pytest.MonkeyPatch.context() as patch:

        def noted(name: str) -> bool:
            read.append(name)
            return False

        patch.setattr(money_tools, "asks_or_refuses", noted)
        for server, tool in tools[:50]:
            calls.call_class(server, tool, Effect.WRITE, {})
        assert len(read) == len(tools)
        # A new pack of the connector is read again, with what it names.
        held.remember_tool_effects(
            "notes", {"emerald_exchange_merge_positions": "irreversible"}
        )
        assert calls.is_payment_system("notes")
    assert read[-1] == "emerald_exchange_merge_positions"
