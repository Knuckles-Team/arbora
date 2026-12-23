"""The ``arbora-identity`` lifecycle commands over a recorded engine (ARBORA-IDENTITY-R013.1, R013.2)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from arbora.identity import cli, own_keys
from arbora.identity.own_keys import KeyFiles


class Admin:
    """A recorded engine ``Identity`` port: answers by family and op."""

    def __init__(self, answers: dict[tuple[str, str], Any]) -> None:
        self.answers = answers
        self.sent: list[tuple[str, str, dict[str, Any] | None]] = []

    async def identity(
        self,
        client: Any,
        claims: Any,
        family: str,
        op: str,
        request: Any = None,
        *,
        expect: str,
    ) -> Any:
        self.sent.append((family, op, request))
        answer = self.answers[(family, op)]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _body(request: dict[str, Any] | None) -> dict[str, Any]:
    """The recorded request body of one engine call; every call here carries one."""
    assert request is not None
    return request


class Refused(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


class Clock:
    now = 10_000.0

    def __call__(self) -> float:
        return self.now


def _run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    answers: dict[tuple[str, str], Any],
    clock: Clock | None = None,
) -> tuple[int, dict[str, Any], Admin, list[str], list[tuple[str, bool, str]]]:
    admin = Admin(answers)
    shown: list[str] = []
    audits: list[tuple[str, bool, str]] = []
    env = cli.Environment(
        admin=admin,
        client=object(),
        claims={},
        keys=lambda: KeyFiles(tmp_path / "ring"),
        clock=clock or Clock(),
        prompt_password=lambda: "typed-at-the-prompt",
        show_once=shown.append,
        audit=lambda command, ok, code: audits.append((command, ok, code)),
    )
    code = cli.main(argv, environment=lambda: env)
    out = json.loads(capsys.readouterr().out)
    return code, out, admin, shown, audits


@pytest.mark.spec("ARBORA-IDENTITY-R013.1")
def test_claim_and_link_claim_typed_results(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, admin, _, audits = _run(
        tmp_path,
        capsys,
        ["claim", "--username", "root"],
        {("config", "initialize"): {"principal_id": cli.BOOTSTRAP_PRINCIPAL}},
    )
    assert code == 0 and out["ok"] is True and out["command"] == "claim"
    ((_, _, request),) = admin.sent  # nothing is read first
    initialize = _body(request)
    assert initialize["admin_password"] == "typed-at-the-prompt"
    assert "typed-at-the-prompt" not in json.dumps(out)
    assert audits == [("claim", True, "")]

    done = {("config", "initialize"): Refused("IDENTITY_ALREADY_INITIALIZED")}
    code, out, *_ = _run(tmp_path, capsys, ["claim", "--username", "root"], done)
    assert code == 2 and out["detail"]["code"] == "CLAIM_ALREADY_DONE"


@pytest.mark.spec("ARBORA-IDENTITY-R013.1")
def test_link_claim_previews_the_present_link(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The preview is ``idp.resolve_link``: a link never reassigns.
    link = ["link-claim", "--provider", "idp-1", "--subject", "s-1"]
    clean: dict[tuple[str, str], Any] = {
        ("idp", "resolve_link"): None,
        ("idp", "link"): None,
    }
    code, out, admin, *_ = _run(tmp_path, capsys, link, clean)
    assert code == 0 and out["ok"] is True
    assert [o for _, o, _ in admin.sent] == ["resolve_link", "link"]

    own = {("idp", "resolve_link"): {"principal_id": "usr:bootstrap"}}
    code, out, admin, *_ = _run(tmp_path, capsys, link, {**clean, **own})
    assert code == 0 and [o for _, o, _ in admin.sent] == ["resolve_link", "link"]

    moved = {("idp", "resolve_link"): {"principal_id": "usr:other"}}
    code, out, admin, *_ = _run(tmp_path, capsys, link, moved)
    assert code == 2 and out["detail"]["code"] == "LINK_OWNERSHIP_CHANGES"
    assert [o for _, o, _ in admin.sent] == ["resolve_link"]


@pytest.mark.spec("ARBORA-IDENTITY-R013.2")
def test_transition_and_reset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(own_keys, "_marker", lambda: tmp_path / "keys-made.json")
    ring = KeyFiles(tmp_path / "ring")
    own_keys.make_own_keys(store=ring)
    transition = {
        ("config", "get"): {"epoch": 4},
        ("config", "transition"): {},
        ("user", "list"): [{"principal_id": "u1"}, {"principal_id": "u2"}],
        ("session", "revoke_all"): {},
    }
    code, out, admin, *_ = _run(
        tmp_path, capsys, ["transition", "--to", "external"], transition
    )
    assert code == 0 and out["detail"]["sessions_revoked"] == 2
    sent = {op: r for _, op, r in admin.sent if op == "transition"}["transition"]
    named = own_keys.signing_key_name(ring)
    assert re.fullmatch(r"[a-z0-9._:-]{1,256}", named)  # what the engine takes as an id
    assert sent == {"expected_epoch": 4, "issuer_kid": named, "to": "external"}
    assert [r for _, op, r in admin.sent if op == "revoke_all"] == [
        {"id": "u1"},
        {"id": "u2"},
    ]

    stale = {**transition, ("config", "transition"): Refused("IDENTITY_EPOCH_CONFLICT")}
    code, out, *_ = _run(tmp_path, capsys, ["transition", "--to", "local"], stale)
    assert code == 2 and out["detail"]["code"] == "TRANSITION_PRECONDITION_FAILED"

    code, out, admin, shown, _ = _run(
        tmp_path,
        capsys,
        ["reset-admin"],
        {("token", "issue_admin_reset"): {"email": None}},
    )
    assert code == 0 and len(shown) == 1 and shown[0] not in json.dumps(out)
    issued = _body(admin.sent[0][2])
    assert (
        issued["token"] == shown[0]
        and issued["principal_id"] == cli.BOOTSTRAP_PRINCIPAL
    )


# spec: ARBORA-IDENTITY-R013.9
@pytest.mark.spec("ARBORA-IDENTITY-R013.9")
def test_rotate_makes_the_first_key_and_never_replaces_a_lost_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    marker, key = tmp_path / "keys-made.json", tmp_path / "ring" / "issuer-signing-keys"
    monkeypatch.setattr(own_keys, "_marker", lambda: marker)

    def rotate() -> tuple[int, str]:
        code, out, *_ = _run(tmp_path, capsys, ["rotate"], {}, Clock())
        return code, json.dumps(out)

    assert rotate()[0] == 0 and key.exists()
    key.unlink()
    code, said = rotate()
    assert code == 2 and "setup --new-keys" in said
    marker.write_text("damaged", encoding="ascii")
    code, said = rotate()
    assert code == 2 and "keys-made.json" in said
    assert not key.exists()


# spec: ARBORA-IDENTITY-R013.9
@pytest.mark.spec("ARBORA-IDENTITY-R013.9")
def test_rotate_replaces_the_key_that_the_issuer_reads(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(own_keys, "_marker", lambda: tmp_path / "keys-made.json")
    store, clock = KeyFiles(tmp_path / "ring"), Clock()
    own_keys.make_own_keys(store=store)
    code, out, admin, *_ = _run(tmp_path, capsys, ["rotate"], {}, clock)
    present = own_keys.published_keys(store, clock=clock)["keys"][0]
    assert code == 0 and out["detail"]["kid"] == present["kid"]

    clock.now += 10  # inside the overlap window: the previous key is still valid
    code, out, admin, *_ = _run(tmp_path, capsys, ["rotate"], {}, clock)
    assert code == 2 and out["detail"]["code"] == "ROTATION_OVERLAP_ACTIVE"
    assert admin.sent == []

    code, out, admin, *_ = _run(tmp_path, capsys, ["rotate", "--stolen"], {}, clock)
    (only,) = own_keys.published_keys(store, clock=clock)["keys"]
    assert code == 0 and only["kid"] == out["detail"]["kid"] != present["kid"]
    assert "restart" in out["detail"]["next"] and admin.sent == []


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
def test_register_idp_registers_the_registry_id_with_create_and_mapped_roles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [
        "register-idp",
        "--idp-id",
        "primary-oidc",
        "--issuer",
        "https://idp.example",
        "--map",
        "groups=ops=role:operator",
        "--map-privileged",
        "groups=chiefs=role:administrator",
    ]
    code, out, admin, *_ = _run(tmp_path, capsys, argv, {("idp", "upsert"): None})
    assert code == 0 and out["ok"] is True
    [(_, op, request)] = admin.sent
    body = _body(request)
    assert op == "upsert" and body["idp_id"] == "primary-oidc"
    assert body["enabled"] is True and body["jit_policy"] == "create"
    assert json.loads(body["config_json"]) == {"issuer": "https://idp.example"}
    assert body["rules"] == [
        {
            "rule_id": "rule-1",
            "claim_path": "groups",
            "match_kind": "equals",
            "value": "ops",
            "target": "role:operator",
            "privileged": False,
        },
        {
            "rule_id": "rule-2",
            "claim_path": "groups",
            "match_kind": "equals",
            "value": "chiefs",
            "target": "role:administrator",
            "privileged": True,
        },
    ]
