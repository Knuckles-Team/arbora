"""A person confirms what changes the installation by signing in again (real engine)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import tempfile
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests import test_real_boot as real_boot
from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_provider_sign_in_real_boot import (
    _api,
    call,
    enter,
    installation,
)
from tests.identity.test_restart_real_boot import _kill
from tests.identity.test_sessions_end_real_boot import (
    _is_up,
    _sent_with_its_plan,
)
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _wait
from tests.test_real_boot_everyday_person import _entries

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R918.12.2"),
]
IT = {"groups": ["it"]}
_BACKUP = {"label": "before the change"}
_SETTING = {"key": "FLEET_PINNED_CAP", "value": 7}


@contextlib.contextmanager
def _backup_folder() -> Iterator[None]:
    """The engine's private folder for backups, as each deployment names one."""
    allowed = real_boot._INHERITED_ENV | {"MEDULLA_BACKUP_ROOT"}
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        patch.setenv("MEDULLA_BACKUP_ROOT", folder)
        patch.setattr(real_boot, "_INHERITED_ENV", allowed)
        yield


@contextlib.contextmanager
def _root(**settings: Any) -> Iterator[tuple[Any, ...]]:
    with (
        _backup_folder(),
        installation(**settings) as (stack, env, provider, browser),
    ):
        code, out = run_command(env, "setup")
        assert code == 0, out
        root = enter(provider, browser, "root", **IT)
        try:
            yield stack, provider, browser, root
        except AssertionError:
            print(stack["logs"]()[-12_000:])
            raise


def _held(person: Any, operation: str, body: dict[str, Any]) -> str:
    """The reference of the plan that arbora holds for this call."""
    status, answer = call(person, operation, body)
    assert status == 428, (operation, status, answer)
    error = answer["error"]
    assert error["code"] == "STEP_UP_REQUIRED", answer
    plan_ref = str(error["details"]["plan_ref"])
    assert error["details"]["console_url"] == f"/console/confirm/{plan_ref}"
    return plan_ref


def _again(provider: Any, person: Any, plan_ref: str, who: str = "root") -> Any:
    """The way to the provider and back, for one held plan."""
    page = f"/api/v1/console/confirmations/{plan_ref}"
    shown = person.send("GET", page)
    assert shown.status_code == 200, shown.text
    started = person.send("POST", f"{page}/sign-in")
    assert started.status_code == 200, started.text
    query = provider.approve(started.json()["result"]["address"], who, {})
    return person.send("GET", "/auth/fresh/callback", params=query)


def _confirm(person: Any, plan_ref: str) -> tuple[int, Any]:
    done = person.send("POST", f"/api/v1/console/confirmations/{plan_ref}/confirm")
    return done.status_code, done.json()


def _done(provider: Any, person: Any, operation: str, body: dict[str, Any]) -> Any:
    plan_ref = _held(person, operation, body)
    back = _again(provider, person, plan_ref)
    assert back.status_code == 303, back.text
    assert back.headers["location"] == f"/console/confirm/{plan_ref}"
    status, answer = _confirm(person, plan_ref)
    assert status == 200, f"{operation} {json.dumps(answer)}"
    return answer["result"]


def _person(person: Any, name: str) -> dict[str, Any]:
    """One person as an administrator reads them on the page."""
    status, answer = call(person, "identity.users.list", {})
    assert status == 200, answer
    [found] = [
        row for row in answer["result"]["value"]["users"] if name in row["username"]
    ]
    return dict(found)


def _schedules(person: Any) -> str:
    status, answer = call(person, "evolution.schedules.list", {})
    assert status == 200, answer
    return json.dumps(answer)


def _backup_entries(stack: Any) -> list[str]:
    return [line for line in asyncio.run(_entries(stack)) if "ops.backup" in line]


def _asked_for_a_backup(stack: Any, who: dict[str, Any]) -> None:
    """Arbora's process asked the engine; the entries name the person who asked arbora."""
    lines = _backup_entries(stack)
    named = [line for line in lines if f"=actor={who['principal_id']};" in line]
    assert len(named) >= 2, lines


def test_an_administrator_confirms_changes_of_five_kinds() -> None:
    with _root() as (stack, provider, browser, root):
        enter(provider, browser, "ada")
        kept = _done(provider, root, "ops.backup", _BACKUP)
        assert kept["value"]["backup_id"].startswith("backup-"), kept
        _asked_for_a_backup(stack, _person(root, "root"))
        elsewhere = {**_BACKUP, "destination": "/srv/other"}
        assert call(root, "ops.backup", elsewhere)[0] == 400
        _done(provider, root, "ops.config.set", _SETTING)
        ada = _person(root, "ada")
        given = {"user_id": ada["principal_id"], "role_id": "administrator"}
        _done(provider, root, "identity.roles.assign", given)
        assert "administrator" in json.dumps(_person(root, "ada")), ada
        server = {"name": "spare", "config": {"url": "https://spare.example/mcp"}}
        _done(provider, root, "fleet.servers.register", server)
        _done(provider, root, "fleet.servers.remove", {"name": "spare"})
        interval = {"interval": {"every_ms": 3_600_000, "start_ms": 0}}
        plan = {"name": "hourly", "task_kind": "association.refresh", "spec": interval}
        made = _sent_with_its_plan(root, "schedules.create", plan)
        assert made.status_code == 200, made.text
        # A schedule is the person's own, so their word on the plan is enough.
        ended = _sent_with_its_plan(root, "schedules.delete", {"name": "hourly"})
        assert ended.status_code == 200, ended.text
        assert "hourly" not in _schedules(root)
        _a_shared_query_waits_for_an_approver(provider, root)


def _queries(person: Any) -> str:
    status, answer = call(person, "query.workspace.list", {})
    assert status == 200, answer
    return json.dumps(answer)


def _a_shared_query_waits_for_an_approver(provider: Any, root: Any) -> None:
    query = {"name": "spare", "language": "uql", "text": "MATCH (:Agent) |> LIMIT 1"}
    saved = _sent_with_its_plan(root, "query.workspace.save", query)
    assert saved.status_code == 200, saved.text
    gone = {"name": "spare", "reason": "superseded"}
    waits = _sent_with_its_plan(root, "query.workspace.delete", gone)
    assert waits.json()["error"]["code"] == "APPROVAL_REQUIRED", waits.text
    assert "spare" in _queries(root)
    _approved_by_who_asked(provider, root, waits.json()["error"]["details"])
    plan = {"Arbora-Plan-Ref": waits.request.headers["Arbora-Plan-Ref"]}
    plan["Idempotency-Key"] = secrets.token_hex(8)
    path = "/api/v1/ops/query.workspace.delete"
    done = root.send("POST", path, json=gone, headers=plan)
    assert done.status_code == 200, done.text
    assert "spare" not in _queries(root)


def _approved_by_who_asked(provider: Any, person: Any, waits: Any) -> None:
    """The only approver decides about their own request (ARBORA-OPS-R918.12.3)."""
    given = {"approval_id": waits["approval_id"]}
    status, answer = call(person, "approvals.get", given)
    assert status == 200, answer
    item = answer["result"]["item"]
    decision = {**given, "plan_digest": item["plan_digest"], "decision": "approved"}
    decision["reason"] = "the query is not needed"
    # Without a second factor the request is no confirmation, so it is previewed first.
    sent = _sent_with_its_plan(person, "approvals.decide", decision)
    answer = sent.json()
    assert (sent.status_code, answer["error"]["code"]) == (403, "SELF_APPROVAL"), answer
    told = answer["error"]["details"]
    assert told["reason"] == "second_factor_too_old", answer
    assert "console_url" in told, f"{json.dumps(told)} {json.dumps(item)}"
    assert told["console_url"] == item["decide"]["approve"]["console_url"], item
    assert told["console_url"] == f"/console/approve/{waits['approval_id']}"

    page = f"/api/v1/console/approvals/{waits['approval_id']}"
    shown = person.send("GET", page)
    assert shown.status_code == 200, shown.text
    assert shown.json()["result"]["plan_digest"] == item["plan_digest"]
    seen = {"plan_digest": item["plan_digest"]}
    refused = person.send("POST", f"{page}/confirm", json=seen)
    assert refused.json()["error"]["details"]["reason"] == "fresh_sign_in_spent"
    started = person.send("POST", f"{page}/sign-in")
    assert started.status_code == 200, started.text
    query = provider.approve(started.json()["result"]["address"], "root", {})
    back = person.send("GET", "/auth/fresh/callback", params=query)
    assert (back.status_code, back.headers["location"]) == (303, told["console_url"])
    assert person.send("POST", f"{page}/confirm").status_code == 409
    decided = person.send("POST", f"{page}/confirm", json=seen)
    assert decided.status_code == 200, decided.text
    assert decided.json()["result"]["single_operator_reauth"] is True


def test_nothing_but_the_person_who_signs_in_again_confirms() -> None:
    with _root() as (stack, provider, browser, root):
        plan_ref = _held(root, "ops.backup", _BACKUP)

        def refused(answer: tuple[int, Any], reason: str) -> None:
            status, body = answer
            assert status == 403, body
            assert body["error"]["details"]["reason"] == reason, body

        # The reference alone, sent as an ordinary call of the page.
        sent = root.send(
            "POST",
            "/api/v1/ops/ops.backup",
            json=_BACKUP,
            headers={
                "Arbora-Plan-Ref": plan_ref,
                "Idempotency-Key": secrets.token_hex(8),
            },
        )
        assert sent.status_code == 403, sent.text
        refused(_confirm(root, plan_ref), "fresh_sign_in_spent")
        # A program with the token of the same person, on both doors.
        token = provider._token("root", {**IT, "azp": "tool"})
        headers = {"Authorization": f"Bearer {token}", "Arbora-Plan-Ref": plan_ref}
        sent = _api(stack, token, "ops.backup", _BACKUP)
        assert sent.status_code == 403, sent.text

        door = f"{stack['base_url']}/api/v1/console/confirmations/{plan_ref}/confirm"
        asked = httpx.post(door, headers=headers, timeout=30)
        refused((asked.status_code, asked.json()), "not_the_page")
        # The provider answers without asking, does not say when, or signs in another one.
        for stated, said in (
            (
                {"auth_time": int(time.time()) - 3600},
                "did not ask you to sign in again",
            ),
            ({"auth_time": None}, "does not say when you signed in"),
        ):
            provider.signs_in_again = stated
            back = _again(provider, root, plan_ref)
            assert (back.status_code, said in back.text) == (403, True), back.text
            refused(_confirm(root, plan_ref), "fresh_sign_in_spent")
        provider.signs_in_again = {}
        back = _again(provider, root, plan_ref, who="ada")
        assert (back.status_code, "Somebody else" in back.text) == (403, True)
        # Another browser of the same person has no proof.
        assert _again(provider, root, plan_ref).status_code == 303
        other = enter(provider, browser, "root", **IT)
        refused(_confirm(other, plan_ref), "fresh_sign_in_spent")
        # The proof is for this plan alone, and it is gone after the attempt.
        second = _held(root, "ops.config.set", _SETTING)
        refused(_confirm(root, second), "changed")
        refused(_confirm(root, plan_ref), "fresh_sign_in_spent")
        # Once more, properly: it runs once.
        assert _again(provider, root, plan_ref).status_code == 303
        assert _confirm(root, plan_ref)[0] == 200
        assert _confirm(root, plan_ref)[0] in (403, 409, 410)


def test_the_operator_demands_a_stronger_sign_in() -> None:
    with _root(ARBORA_CONFIRM_AMR="otp") as (stack, provider, _browser, root):
        plan_ref = _held(root, "ops.backup", _BACKUP)
        back = _again(provider, root, plan_ref)
        assert (back.status_code, "stronger sign-in" in back.text) == (403, True)
        provider.signs_in_again = {"amr": ["pwd", "otp"], "acr": "2"}
        assert _again(provider, root, plan_ref).status_code == 303
        status, answer = _confirm(root, plan_ref)
        assert status == 200, json.dumps(answer)
        # The entry of the audit says how the person signed in.
        assert "amr=pwd otp" in "\n".join(_backup_entries(stack))


def test_a_confirmation_given_before_a_restart_still_counts_after_it() -> None:
    # Without a key of its own, arbora seals the plans anew after each start.
    key = {"ARBORA_PLAN_SEAL_KEY_HEX": secrets.token_hex(32)}
    with _root(**key) as (stack, provider, _browser, root):
        plan_ref = _held(root, "ops.backup", _BACKUP)
        assert _again(provider, root, plan_ref).status_code == 303
        stack["restart_arbora"](_kill)
        _wait(lambda: _is_up(root), timeout=120, what="arbora", logs=stack["logs"])
        status, answer = _confirm(root, plan_ref)
        assert status == 200, json.dumps(answer)
