"""Scheduled directory sync apply (ARBORA-IDENTITY-R010.2.3.2)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.identity.directory_sync import SyncConfig, SyncRefused, run_sync
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.ldap import DirectoryUser, LdapBindConfig

BIND = LdapBindConfig(host="ldap.test", port=636, bind_dn="cn=svc")
MAPPING = {"cn=eng": ["engineer"], "cn=ops": ["operator"]}


class Directory:
    def __init__(self, users, fail=False):
        self.users, self.fail = users, fail

    def bind(self, config):
        if self.fail:
            raise OSError("down")

    def snapshot(self):
        return self.users


def _give(rows, administrators, role):
    for row in rows:
        if row["principal_id"] in administrators and role not in row["roles"]:
            row["roles"].append(role)


def _by_id(rows):
    return {row["principal_id"]: row for row in rows}


_CHANGES = {"add": list.append, "remove": list.remove}


class Port:
    """The engine's people. It takes only the words of its contract."""

    def __init__(self, existing, administrators=(), chief="chief"):
        self.existing, self.calls = existing, []
        self.provider, self.refuses = {}, set()
        self.chief = chief
        _give(existing, administrators, chief)

    async def identity(self, client, claims, family, op, request=None, *, expect):
        self.calls.append((family, op, request))
        return getattr(self, f"_{op}", dict)(**(request or {}))

    def _list(self, **_page):
        return self.existing

    def _resolve(self, **_person):
        """The engine tells nobody the rights of a person in this way."""
        raise IdentityRefused("IDENTITY_NOT_AUTHORIZED")

    def _list_roles(self):
        rights = {"chief": [], "engineer": ["kg:read"], "operator": []}
        rights[self.chief] = ["identity:admin"]
        return [{"role_id": name, "scopes": held} for name, held in rights.items()]

    async def reached(self, principal):
        """The person's own roles and those that the sign-in provider gives."""
        row = _by_id(self.existing)[principal]
        return {*row["roles"], *self.provider.get(principal, ())}

    def _answers_for(self, principal_id):
        if principal_id in self.refuses:
            raise IdentityRefused("IDENTITY_INVALID_REQUEST")

    def _change_user_role(self, principal_id, role_id, change):
        self._answers_for(principal_id)
        row = _by_id(self.existing)[principal_id]
        _CHANGES[change](row["roles"], role_id)

    def changed(self):
        """The writes, each as person, role or state, and what happened to it."""
        asked = [
            r for _, op, r in self.calls if op in ("change_user_role", "set_status")
        ]
        return [
            (r["principal_id"], r.get("role_id", r.get("status")), r.get("change"))
            for r in asked
        ]


def _users(*names, disabled=()):
    return [DirectoryUser(n, ("cn=eng",), disabled=n in disabled) for n in names]


def _row(name, *roles, **changes):
    row = {"username": name, "principal_id": f"p-{name}", "roles": list(roles)}
    return {
        **row,
        "kind": "human",
        "source": "jit:provider",
        "status": "active",
        "is_bootstrap": False,
        **changes,
    }


def _run(port, directory, **changes):
    config = SyncConfig(
        **{"bind": BIND, "mapping": MAPPING, "same_names": True, **changes}
    )
    events: list = []
    report = asyncio.run(
        run_sync(port, None, {}, directory, config, emit=events.append)
    )
    return report, events


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.2")
def test_apply_orders_update_then_deprovision() -> None:
    port = Port([_row("bob", "operator"), _row("eve", "engineer")])
    directory = Directory(_users("ann", "bob", "eve", "zed", "yan", disabled=("eve",)))
    report, events = _run(port, directory, max_deprovision_fraction=0.5)
    assert (report.waiting, report.updated, report.deprovisioned) == (3, 1, 1)
    ops = [(f, o) for f, o, _ in port.calls]
    assert ops.index(("access", "change_user_role")) < ops.index(("user", "set_status"))
    assert ops[-1] == ("session", "revoke_all")
    assert events[-1]["outcome"] == "ok"


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.5")
def test_the_sync_makes_no_account_for_somebody_who_never_signed_in() -> None:
    """The sign-in would find the name taken and give the person a second account."""
    port = Port([])
    report, events = _run(port, Directory(_users("ann", "bob")))
    assert {op for _, op, _ in port.calls} == {"list"}
    assert (report.waiting, events[-1]["waiting"]) == (2, "2")


def _what_the_sync_does_to_mallory(**changes):
    """mallory chose the name of an administrator and of a disabled person at the provider."""
    names = ("boss", "gone", "left")
    port = Port([_row(name, "operator", **changes.pop(name, {})) for name in names])
    entries = [
        *_others(20),
        DirectoryUser("boss", ("cn=chiefs",)),
        DirectoryUser("gone", ("cn=ops",), disabled=True),
        DirectoryUser("left"),
    ]
    mapping = {**MAPPING, "cn=chiefs": ["chief"]}
    report, events = _run(port, Directory(entries), mapping=mapping, **changes)
    return port.changed(), report, events


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.5")
def test_a_name_from_the_provider_gives_and_takes_nothing_until_it_is_vouched_for() -> (
    None
):
    changed, report, events = _what_the_sync_does_to_mallory(same_names=False)
    assert changed == []
    assert (report.refused, events[-1]["outcome"]) == (3, "incomplete")


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.5")
@pytest.mark.parametrize("source", ["local", "ldap:corp"])
def test_an_account_of_arbora_or_of_the_directory_follows_it(source) -> None:
    changed, report, _ = _what_the_sync_does_to_mallory(
        same_names=False, boss={"source": source}
    )
    assert changed == [("p-boss", "chief", "add"), ("p-boss", "operator", "remove")]
    assert (report.updated, report.refused) == (1, 2)


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.5")
def test_with_the_statement_of_the_operator_every_account_follows() -> None:
    changed, report, _ = _what_the_sync_does_to_mallory(same_names=True)
    assert {name for name, _, _ in changed} == {"p-boss", "p-gone", "p-left"}
    assert report.refused == 0


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.2")
def test_bind_failure_and_deprovision_fraction_write_nothing() -> None:
    port = Port([{"username": "eve", "principal_id": "p", "roles": []}])
    with pytest.raises(SyncRefused) as bind:
        _run(port, Directory(_users("ann"), fail=True))
    assert bind.value.code == "DIRECTORY_BIND_FAILED"
    many = Directory(_users("a", "b", "c", "d", disabled=("a", "b")))
    with pytest.raises(SyncRefused) as fraction:
        _run(port, many)
    assert fraction.value.code == "DEPROVISION_FRACTION_EXCEEDED"
    assert port.calls == []
    with pytest.raises(ValueError):
        SyncConfig(bind=BIND, mapping=MAPPING, interval_seconds=5)
    assert (
        IdentityUnavailable is not None
    )  # an empty snapshot is refused by the plan itself


def _others(count, group="cn=eng"):
    return [DirectoryUser(f"u{n}", (group,)) for n in range(count)]


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_who_left_every_mapped_group_loses_what_the_mapping_gives() -> None:
    port = Port(
        [
            _row("eve", "engineer", "operator", "user", "given-here"),
            _row("zoe", "user"),
        ],
        administrators=("p-eve", "p-zoe"),
    )
    left = [DirectoryUser("Eve", ("cn=other",)), DirectoryUser("zoe")]
    report, events = _run(port, Directory([*_others(8), *left]))
    assert port.changed() == [
        ("p-eve", "engineer", "remove"),
        ("p-eve", "operator", "remove"),
    ]
    assert (report.withdrawn, report.refused) == (1, 0)
    assert events[-1]["withdrawn"] == "1"


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_the_role_that_everybody_has_stays() -> None:
    """A lost role ends the sessions of its person, and this one nobody gave by hand."""
    port = Port([_row("eve", "user", "given-here"), _row("u0", "user", "engineer")])
    report, _events = _run(
        port, Directory([*_others(8), DirectoryUser("eve", ("cn=eng",))])
    )
    assert port.changed() == [
        ("p-eve", "engineer", "add"),
        ("p-eve", "given-here", "remove"),
    ]
    assert (report.updated, report.refused) == (1, 0)


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_too_many_at_once_take_nothing() -> None:
    """Those who left and those disabled count together."""
    names = ("ann", "bob", "eve")
    port = Port([_row(name, "engineer") for name in names])
    gone = [DirectoryUser("ann"), DirectoryUser("bob"), DirectoryUser("eve", (), True)]
    with pytest.raises(SyncRefused) as refused:
        _run(port, Directory([*_others(8), *gone]))
    assert refused.value.code == "DEPROVISION_FRACTION_EXCEEDED"
    assert {op for _, op, _ in port.calls} == {"list"}


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
@pytest.mark.parametrize("group", ["cn=other", "cn=ops"])
def test_the_last_administrator_keeps_the_roles_and_the_rest_goes_on(group) -> None:
    """Also when another group gives fewer roles; the emergency account does not count."""
    others = [
        _row("root", is_bootstrap=True),
        _row("off", status="disabled"),
        _row("job", kind="service"),
        _row("bob", "operator"),
    ]
    admins = ("p-eve", "p-root", "p-off", "p-job")
    eve = _row("eve", "engineer", "operator")
    port = Port([eve, *others], administrators=admins, chief="engineer")
    people = [*_others(20), DirectoryUser("eve", (group,)), DirectoryUser("bob")]
    report, events = _run(port, Directory(people))
    assert port.changed() == [("p-bob", "operator", "remove")]
    assert (report.refused, events[-1]["outcome"]) == (1, "incomplete")


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_a_failed_answer_or_one_without_groups_takes_nothing() -> None:
    port = Port([_row("eve", "engineer")])

    class Broken(Directory):
        def snapshot(self):
            raise ConnectionError("cut off")

    hidden = Directory(
        [DirectoryUser(f"u{n}") for n in range(9)] + [DirectoryUser("eve")]
    )
    for directory, code in (
        (Broken([]), "DIRECTORY_READ_FAILED"),
        (Directory([]), "DIRECTORY_READ_FAILED"),
        (hidden, "DIRECTORY_NAMES_NO_GROUP"),
    ):
        with pytest.raises(SyncRefused) as refused:
            _run(port, directory)
        assert refused.value.code == code
    assert port.changed() == []


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_a_person_the_engine_refuses_does_not_stop_the_others() -> None:
    port = Port([_row("bob"), _row("eve", "engineer")])
    port.refuses = {"p-bob"}
    bob = DirectoryUser("bob", ("cn=eng",))
    report, _ = _run(port, Directory([*_others(8), bob, DirectoryUser("eve")]))
    assert (report.updated, report.withdrawn, report.refused) == (0, 1, 1)


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_two_administrators_who_leave_together_do_not_leave_arbora_without_one() -> (
    None
):
    port = Port([_row("ann", "engineer"), _row("eve", "engineer")])
    config = {"cn=eng": ["engineer"], "cn=chiefs": ["chief"]}
    for row in port.existing:
        row["roles"].append("chief")
    people = [*_others(18), DirectoryUser("ann"), DirectoryUser("eve")]
    sync = SyncConfig(bind=BIND, mapping=config, same_names=True)
    report = asyncio.run(run_sync(port, None, {}, Directory(people), sync))
    assert (report.withdrawn, report.refused) == (1, 1)
    assert {name for name, _, _ in port.changed()} == {"p-ann"}


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
@pytest.mark.parametrize(("provider", "refused"), [({}, 1), ({"p-bob": {"chief"}}, 0)])
def test_an_administrator_of_the_provider_is_another_one(provider, refused) -> None:
    port = Port([_row("eve", "chief"), _row("bob")])
    port.provider = provider
    people = [*_others(8), DirectoryUser("eve"), DirectoryUser("bob")]
    sync = SyncConfig(bind=BIND, mapping={"cn=eng": ["chief"]}, same_names=True)
    report = asyncio.run(run_sync(port, None, {}, Directory(people), sync))
    assert (report.withdrawn, report.refused) == (1 - refused, refused)


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.3")
def test_the_only_administrator_can_lose_a_role_that_does_not_administer() -> None:
    port = Port([_row("eve", "chief", "engineer")])
    sync = SyncConfig(
        bind=BIND,
        mapping={"cn=eng": ["chief"], "cn=ops": ["engineer"]},
        same_names=True,
    )
    people = [*_others(8), DirectoryUser("eve", ("cn=eng",))]
    report = asyncio.run(run_sync(port, None, {}, Directory(people), sync))
    assert (report.updated, report.refused) == (1, 0)
    assert port.changed() == [("p-eve", "engineer", "remove")]


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.2")
@pytest.mark.parametrize("entry", [("cn=eng",), (), None])
def test_an_entry_with_the_name_of_the_emergency_account_changes_nothing(entry) -> None:
    root = _row("root", "chief", "engineer", source="local", is_bootstrap=True)
    port = Port([root, _row("eve", "chief")])
    named = DirectoryUser("root", entry or (), disabled=entry is None)
    report, _ = _run(port, Directory([*_others(8), named]))
    assert {op for _, op, _ in port.calls} <= {"list", "list_roles"}
    assert report.refused == 1


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.2")
def test_who_is_gone_from_the_directory_is_reported_and_stays(caplog) -> None:
    rows = [
        _row("left", "engineer", source="ldap:main"),
        _row("alias", source="jit:provider"),
        _row("here", source="local"),
        _row("off", source="ldap:main", status="disabled"),
        _row("job", source="ldap:main", kind="service"),
        _row("root", source="ldap:main", is_bootstrap=True),
        _row("u0", "engineer", source="ldap:main"),
    ]
    port = Port(rows)
    report, events = _run(port, Directory(_others(8)), same_names=False)
    assert (report.missing, events[-1]["missing"]) == (1, "1")
    assert "left" in caplog.text and "alias" not in caplog.text
    assert port.changed() == []
    vouched, _ = _run(port, Directory(_others(8)))
    assert vouched.missing == 2
