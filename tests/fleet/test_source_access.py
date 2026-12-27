"""Who uses a server that arbora calls with one login (ARBORA-IDENTITY-R047)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.ingest.source_readers import SourceReaders
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.registry import Effect
from arbora.fleet.entry_fields import entry_fault
from arbora.fleet.oauth_brokers import answers_per_person
from arbora.fleet.source_access import SourceAccess
from arbora.security import anonymous
from tests.fleet._stated_writes import asked_of_plain_writes

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R047")

SERVER = "notes"


def _person(name: str = "usr:ada", *, roles: Any = (), groups: Any = ()) -> Any:
    actor = SimpleNamespace(roles=("kg:read", *roles), groups=groups, person_id=name)
    return SimpleNamespace(
        principal=name,
        session=SimpleNamespace(actor=actor),
        own_process=False,
        direct=True,
    )


def _access(entry: Any = None, record: Any = None) -> SourceAccess:
    readers = SourceReaders()
    entry = {"url": "https://notes.example/mcp"} if entry is None else entry
    readers.bind(lambda _: entry, lambda _: record, answers_per_person)
    return SourceAccess(readers)


def _may(access: SourceAccess, caller: Any) -> tuple[bool, bool, bool]:
    """Whether the caller sees the server, reads there and changes something there."""

    def goes(reads: bool) -> bool:
        try:
            access.require(SERVER, caller, reads=reads)
        except OperationRefused as refused:
            assert refused.code == "POLICY_DENIED"
            assert "fleet.server.set_readers" in refused.details["next_step"]
            return False
        return True

    return access.may_open(SERVER, caller), goes(True), goes(False)


ALL, NONE = (True, True, True), (False, False, False)


def test_without_a_list_only_an_administrator_uses_the_shared_login() -> None:
    access = _access()
    assert _may(access, _person()) == NONE
    assert _may(access, _person(roles=("administrator",))) == ALL


@pytest.mark.parametrize(
    "caller",
    [
        _person(),
        _person("usr:bob", roles=("finance",)),
        _person("usr:c", groups=("n",)),
    ],
)
@pytest.mark.parametrize("where", ["entry", "record"])
def test_a_person_a_role_and_a_group_open_it_each_for_its_own_part(
    caller: Any, where: str
) -> None:
    named = ("usr:ada", "idm:finance", "group:n")
    lists: dict[str, Any] = {"readers": named}

    def access() -> SourceAccess:
        if where == "entry":
            return _access({"url": "https://notes.example/mcp", **lists})
        return _access(record=SimpleNamespace(**lists))

    assert _may(access(), caller) == (True, True, False)
    assert _may(access(), _person("usr:dora")) == NONE
    lists = {"writers": named}
    assert _may(access(), caller) == ALL


def test_the_file_is_the_last_word() -> None:
    entry = {"url": "https://notes.example/mcp", "readers": ["usr:bob"]}
    access = _access(entry, SimpleNamespace(readers=("usr:ada",)))
    assert _may(access, _person())[1] is False
    assert _may(access, _person("usr:bob"))[1] is True


def test_the_login_of_a_person_serves_that_person_alone() -> None:
    access = _access({"credential_owner": "usr:ada"})
    assert _may(access, _person()) == ALL
    assert _may(access, _person("usr:bob", roles=("administrator",))) == NONE


def test_who_registered_a_server_owns_no_login() -> None:
    """The login of a registered server is one that the installation gives it."""
    access = _access(record=SimpleNamespace(connected_by="usr:ada"))
    assert _may(access, _person()) == NONE
    assert _may(access, _person("usr:bob", roles=("administrator",))) == ALL


@pytest.mark.parametrize(
    "names",
    [[], ["role:x"], ["ada"], ["usr:"], ["group: x"], ["everybody", "usr:ada"]],
)
@pytest.mark.parametrize("field", ["readers", "writers"])
def test_a_malformed_list_refuses_the_entry_and_says_what_is_wrong(
    names: list[str], field: str
) -> None:
    entry = {"url": "https://notes.example/mcp", field: names}
    fault = entry_fault(entry, "connector")
    assert f"{field}: " in fault
    assert "leave the field out" in fault if not names else names[0] in fault


def test_a_service_is_not_everybody() -> None:
    access = _access({"url": "https://notes.example/mcp", "readers": ["everybody"]})
    service = _person("svc:job")
    service.session.actor.person_id = ""
    assert _may(access, _person())[1] is True
    assert _may(access, service)[1] is False


def test_who_is_not_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    own = _access({"url": "https://x.example/mcp", "oauth_provider": {"issuer": "i"}})
    assert _may(own, _person()) == ALL
    arbora = _person("svc:arbora")
    arbora.own_process = True
    assert _may(_access(), arbora) == ALL
    monkeypatch.setattr(anonymous, "enabled", lambda: True)
    assert _may(_access(), _person("local")) == ALL


def test_a_server_of_the_registry_without_an_entry_stays_closed() -> None:
    readers = SourceReaders()
    readers.bind(lambda _: None, lambda _: SimpleNamespace(), answers_per_person)
    assert _may(SourceAccess(readers), _person()) == NONE


def test_a_change_asks_the_writers_and_a_read_the_readers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = {"url": "https://notes.example/mcp", "readers": ["usr:ada"]}
    calls = asked_of_plain_writes(
        monkeypatch, SERVER, "save_note", access=_access(entry)
    )
    calls.require_direct(SERVER, _person())
    calls.require_named(SERVER, "get_note", (Effect.READ, {}), _person())
    for tool, effect, arguments in (
        ("save_note", Effect.WRITE, {}),
        # It calls itself a read, and its arguments say otherwise.
        ("read_sql", Effect.READ, {"sql": "DELETE FROM notes"}),
    ):
        with pytest.raises(OperationRefused) as refused:
            calls.require_named(SERVER, tool, (effect, arguments), _person())
        assert refused.value.details["reason"] == "not_a_writer_of_this_server"
    with pytest.raises(OperationRefused) as refused:
        calls.require_direct(SERVER, _person("usr:bob"))
    assert refused.value.details["reason"] == "not_a_reader_of_this_server"
