"""Locking somebody out from the host (ARBORA-IDENTITY-R054)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.identity import cli

from .test_identity_cli import Admin

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R054")

ADA = {"principal_id": "usr:1", "username": "ada"}
BOB = {"principal_id": "usr:2", "username": "bob"}
OTHER_BOB = {"principal_id": "usr:3", "username": "bob"}
ROOT = {"principal_id": cli.BOOTSTRAP_PRINCIPAL, "username": "root"}


def _run(
    capsys: pytest.CaptureFixture[str], command: str, person: str, *more: str
) -> tuple[int, dict[str, Any], list[Any]]:
    admin = Admin(
        {
            ("user", "list"): [ADA, BOB, OTHER_BOB, ROOT],
            ("user", "set_status"): None,
            ("session", "revoke_all"): None,
        }
    )
    env = cli.Environment(admin=admin, client=object(), claims={})
    code = cli.main([command, "--person", person, *more], environment=lambda: env)
    changes = [sent for sent in admin.sent if sent[1] != "list"]
    return code, json.loads(capsys.readouterr().out)["detail"], changes


def test_a_disabled_person_is_refused_and_their_sessions_end(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, detail, changes = _run(capsys, "disable", "ada")
    assert (code, detail) == (0, {"person": "usr:1", "status": "disabled"})
    status = {"principal_id": "usr:1", "status": "disabled"}
    assert changes == [
        ("user", "set_status", status),
        ("session", "revoke_all", {"id": "usr:1"}),
    ]
    code, detail, changes = _run(capsys, "enable", "usr:1")
    assert (code, detail) == (0, {"person": "usr:1", "status": "active"})
    active = {**status, "status": "active", "directory_too": False}
    assert changes == [("user", "set_status", active)]
    _code, _detail, changes = _run(capsys, "enable", "usr:1", "--directory-too")
    assert changes == [("user", "set_status", {**active, "directory_too": True})]


def test_all_sessions_end_and_the_person_stays_active(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, detail, changes = _run(capsys, "end-sessions", "ada")
    assert "session at the identity provider goes on" in detail.pop("note")
    assert (code, detail) == (0, {"person": "usr:1", "sessions": "ended"})
    assert changes == [("session", "revoke_all", {"id": "usr:1"})]


@pytest.mark.parametrize(
    ("person", "refusal"),
    [
        ("eve", "PERSON_UNKNOWN"),
        ("bob", "PERSON_AMBIGUOUS"),
        ("root", "EMERGENCY_ACCOUNT"),
    ],
)
def test_a_doubtful_name_and_the_emergency_account_change_nothing(
    capsys: pytest.CaptureFixture[str], person: str, refusal: str
) -> None:
    code, detail, changes = _run(capsys, "disable", person)
    assert (code, detail["code"], changes) == (cli.REFUSED_EXIT, refusal, [])
