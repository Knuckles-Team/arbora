"""``arbora-identity add-approver``: the first person who may approve (ARBORA-IDENTITY-R013.4)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora import identity_cli
from arbora.api.ops.registry_factory import get_registry
from arbora.identity import cli
from arbora.identity.first_approver import APPROVER_GROUP
from arbora.identity.own_keys import KeyFiles

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R013.4")

ANN = {"principal_id": "usr:ann", "kind": "human", "status": "active"}
BOB = {"principal_id": "usr:bob", "kind": "human", "status": "active"}
BOT = {"principal_id": "svc:bot", "kind": "service", "status": "active"}


class Directory:
    """The engine's directory, as far as this command reads and changes it."""

    def __init__(self) -> None:
        self.links = {("idp", "sub-ann"): "usr:ann", ("other", "sub-two"): "usr:ann"}
        self.providers = ["idp", "other"]
        self.users: list[dict[str, Any]] = [dict(ANN), dict(BOB), dict(BOT)]
        self.groups: dict[str, dict[str, Any]] = {}
        self.roles: dict[str, list[str]] = {}
        self.changes: list[str] = []
        self.events: list[tuple[str, dict[str, str]]] = []
        self.told: list[tuple[str, str]] = []
        self.lost = False
        self.audit_answers = True
        self.outcome_lost = False

    def tell(self, person: str, text: str) -> bool:
        self.told.append((person, text))
        return True

    async def record(
        self, _claims: Any, op: str, status: str, request_id: str, evidence: Any
    ) -> None:
        if not self.audit_answers or (self.outcome_lost and status == "ok"):
            raise RuntimeError("AUDIT_WRITER_UNAVAILABLE")
        assert request_id
        self.changes.append(f"audit {status}")
        self.events.append((op, evidence))

    async def identity(
        self,
        _client: Any,
        _claims: Any,
        family: str,
        op: str,
        request: Any = None,
        *,
        expect: str,
    ) -> Any:
        assert expect
        return getattr(self, f"{family}_{op}")(request or {})

    def idp_list(self, _request: Any) -> Any:
        return [{"idp_id": name} for name in self.providers]

    def idp_resolve_link(self, request: Any) -> Any:
        return {"principal_id": self.links.get((request["idp_id"], request["subject"]))}

    def user_list(self, _request: Any) -> Any:
        return self.users

    def access_list_groups(self, _request: Any) -> Any:
        return list(self.groups.values())

    def access_list_roles(self, _request: Any) -> Any:
        return [{"role_id": name} for name in self.roles]

    def access_upsert_role(self, request: Any) -> None:
        self.changes.append("role")
        self.roles[request["role_id"]] = request["scopes"]

    def access_upsert_group(self, request: Any) -> None:
        self.changes.append("group")
        held = self.groups.get(request["group_id"], {})
        self.groups[request["group_id"]] = {"members": {}, **held, **request}

    def idp_link(self, request: Any) -> None:
        self.changes.append("link")
        self.links[(request["idp_id"], request["subject"])] = request["principal_id"]

    def access_change_membership(self, request: Any) -> None:
        self.changes.append("member")
        if not self.lost:
            group = self.groups[request["group_id"]]
            group["members"] = {**group["members"], request["principal_id"]: {}}


def _run(
    directory: Directory,
    capsys: pytest.CaptureFixture[str],
    *argv: str,
    answer: str | None = None,
) -> tuple[int, dict[str, Any], list[str], list[tuple[str, bool, str]]]:
    shown: list[str] = []
    audits: list[tuple[str, bool, str]] = []

    def confirm(text: str, expected: str) -> bool:
        shown.append(text)
        return (expected if answer is None else answer) == expected

    env = cli.Environment(
        admin=directory,
        client=object(),
        claims={},
        keys=lambda: KeyFiles(Path("unused")),
        confirm=confirm,
        notify=directory.tell,
        audit=lambda command, ok, code: audits.append((command, ok, code)),
    )
    code = cli.main(["add-approver", *argv], environment=lambda: env)
    return code, json.loads(capsys.readouterr().out)["detail"], shown, audits


def _args(subject: str = "sub-ann", provider: str = "idp") -> list[str]:
    return ["--provider", provider, "--subject", subject]


def test_the_first_approver_is_shown_added_and_read_back(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    code, out, (shown,), audits = _run(directory, capsys, *_args())
    assert code == 0 and out["person"] == "usr:ann"
    assert all(text in shown for text in ("idp", "sub-ann", "usr:ann"))
    group = directory.groups[APPROVER_GROUP]
    assert set(group["members"]) == {"usr:ann"}
    assert group["roles"] == ["action-approvers", "operator"]
    held = directory.roles[APPROVER_GROUP]
    assert held == ["approvals:read", "approvals:decide"]
    # What the group gives opens the list, one item and the decision.
    registry = get_registry()
    for name in ("approvals.list", "approvals.get", "approvals.decide"):
        operation = registry.get(name)
        assert operation is not None and operation.scopes <= set(held), name
    assert audits == [("add-approver", True, "")]
    # Again: the same person, no second link and no changed role or group.
    directory.changes.clear()
    assert _run(directory, capsys, *_args())[0] == 0
    assert directory.changes == ["member"]


def test_an_unlinked_subject_needs_a_named_person(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    code, out, shown, _ = _run(directory, capsys, *_args("sub-new"))
    assert (code, out["code"], shown) == (2, "SUBJECT_NOT_LINKED", [])
    code, _, _, _ = _run(directory, capsys, *_args("sub-new"), "--person", "usr:bob")
    assert code == 0 and directory.links[("idp", "sub-new")] == "usr:bob"


def _second_approver(directory: Directory) -> None:
    directory.groups[APPROVER_GROUP] = {
        "group_id": APPROVER_GROUP,
        "members": {"usr:bob": {}},
    }


def _service(directory: Directory) -> None:
    directory.links[("idp", "sub-ann")] = "svc:bot"


def _disabled(directory: Directory) -> None:
    directory.users[0]["status"] = "disabled"


def _two_providers(directory: Directory) -> None:
    directory.links[("other", "sub-ann")] = "usr:ann"


@pytest.mark.parametrize(
    ("change", "argv", "code"),
    [
        (_second_approver, _args(), "APPROVER_EXISTS"),
        (_service, _args(), "NOT_AN_ACTIVE_PERSON"),
        (_disabled, _args(), "NOT_AN_ACTIVE_PERSON"),
        (_two_providers, _args(), "SUBJECT_AMBIGUOUS"),
        (None, _args(provider="absent"), "PROVIDER_UNKNOWN"),
        (None, [*_args(), "--person", "usr:bob"], "LINK_OWNERSHIP_CHANGES"),
    ],
)
def test_a_refused_request_changes_nothing(
    change: Any, argv: list[str], code: str, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = Directory()
    if change is not None:
        change(directory)
    exit_code, out, shown, audits = _run(directory, capsys, *argv)
    assert (exit_code, out["code"], shown) == (2, code, [])
    assert directory.changes == []
    assert audits == [("add-approver", False, code)]


def test_without_the_typed_confirmation_nothing_changes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    code, out, _, _ = _run(directory, capsys, *_args(), answer="")
    assert (code, out["code"], directory.changes) == (2, "NOT_CONFIRMED", [])


def test_a_change_that_did_not_land_is_not_a_success(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    directory.lost = True
    code, out, _, _ = _run(directory, capsys, *_args())
    assert (code, out["code"]) == (2, "NOT_ADDED")


def test_only_the_host_command_reaches_it() -> None:
    root = Path(identity_cli.__file__).parent
    readers = [
        str(path.relative_to(root))
        for path in sorted(root.rglob("*.py"))
        if "first_approver" in path.read_text(encoding="utf-8")
    ]
    # `setup` is a command of the same tool.
    assert readers == ["identity/cli.py", "identity/installation.py"]


_ANOTHER = "--even-if-one-exists"


@pytest.mark.spec("ARBORA-IDENTITY-R013.7")
def test_another_approver_is_recorded_first_and_the_present_ones_are_told(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    _second_approver(directory)
    held = dict(directory.groups[APPROVER_GROUP]["members"])
    code, out, (shown,), _ = _run(directory, capsys, *_args(), _ANOTHER)
    assert code == 0 and out["person"] == "usr:ann" and out["not_notified"] == []
    assert shown.index("usr:bob") < shown.index("usr:ann")
    assert directory.changes[0] == "audit reserved"
    assert directory.changes[-1] == "audit ok"
    assert {op for op, _ in directory.events} == {"identity.approver.add_another"}
    assert directory.events[0][1]["person"] == "usr:ann"
    members = directory.groups[APPROVER_GROUP]["members"]
    assert members == {**held, "usr:ann": {}}
    assert [person for person, _ in directory.told] == ["usr:bob"]
    assert "usr:ann" in directory.told[0][1]


@pytest.mark.spec("ARBORA-IDENTITY-R013.7")
def test_another_approver_needs_the_option_and_the_typed_person(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    _second_approver(directory)
    code, out, _, _ = _run(directory, capsys, *_args())
    assert (code, out["code"]) == (2, "APPROVER_EXISTS")
    assert _ANOTHER in out["detail"]
    for typed in ("", "sub-ann", "usr:bob"):
        code, out, _, _ = _run(directory, capsys, *_args(), _ANOTHER, answer=typed)
        assert (code, out["code"]) == (2, "NOT_CONFIRMED")
    assert directory.changes == [] and directory.told == []


@pytest.mark.spec("ARBORA-IDENTITY-R013.7")
def test_nothing_changes_without_the_audit_event(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    _second_approver(directory)
    directory.audit_answers = False
    code, out, _, _ = _run(directory, capsys, *_args(), _ANOTHER)
    assert (code, out["code"]) == (2, "AUDIT_UNAVAILABLE")
    assert directory.changes == [] and directory.told == []


@pytest.mark.spec("ARBORA-IDENTITY-R013.7")
def test_the_present_approvers_are_told_also_when_the_outcome_is_not_recorded(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    _second_approver(directory)
    directory.outcome_lost = True
    code, out, _, _ = _run(directory, capsys, *_args(), _ANOTHER)
    assert code == 0 and out["outcome_recorded"] is False
    assert "usr:ann" in directory.groups[APPROVER_GROUP]["members"]
    assert [person for person, _ in directory.told] == ["usr:bob"]


def test_who_can_approve_through_another_group_is_a_present_approver(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    directory.groups["leads"] = {
        "group_id": "leads",
        "roles": ["operator"],
        "members": {directory.users[1]["principal_id"]: {}},
    }
    argv = ("--provider", "idp", "--subject", "sub-ann")
    code, detail, _shown, _audits = _run(directory, capsys, *argv)
    assert code != 0 and "APPROVER_EXISTS" in json.dumps(detail)
    assert directory.changes == []


def test_who_can_approve_by_a_role_of_their_own_is_a_present_approver(
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = Directory()
    directory.users[1]["roles"] = ["operator"]
    argv = ("--provider", "idp", "--subject", "sub-ann")
    code, detail, _shown, _audits = _run(directory, capsys, *argv)
    assert code != 0 and "APPROVER_EXISTS" in json.dumps(detail)
    assert directory.changes == []
