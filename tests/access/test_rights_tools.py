"""A tool that changes credentials or rights asks one person (ARBORA-OPS-R918.28)."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from arbora.access.rights_tools import LISTED
from arbora.access.shown_arguments import shown_plan_arguments
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet.asked_calls import UNLISTED
from tests._stated_calls import stated_calls

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.28")

SECRET = "hunter2-hunter2"  # sanitizer:ignore - synthetic
ASKED = (Effect.DESTRUCTIVE, Confirm.PLAN, PrincipalRule.ANY)
PLAIN = (Effect.WRITE, Confirm.NONE, PrincipalRule.ANY)


@pytest.mark.parametrize("effect", [Effect.READ, Effect.WRITE])
@pytest.mark.parametrize("tool", sorted(LISTED))
def test_each_listed_tool_asks_on_every_server(tool: str, effect: Effect) -> None:
    declared = (effect, Confirm.NONE, PrincipalRule.ANY)
    for name in (tool, f"other-mcp__{tool.upper()}", tool.replace("_", "-")):
        assert UNLISTED.judged("another-server", name, declared) == ASKED
        assert UNLISTED.built_in("another-server", name, Effect.DESTRUCTIVE)


@pytest.mark.parametrize(
    "tool",
    [
        "craft_suite_delete_comment_handler",
        "craft_suite_login_handler",
        "keycloak_create_user_note",
        "portainer_create_team",
    ],
)
def test_another_writing_tool_runs_as_it_declares(tool: str) -> None:
    calls = stated_calls(("another-server", tool))
    assert calls.judged("another-server", tool, PLAIN) == PLAIN


def test_the_check_names_a_tool_that_each_version_marks(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "check_tool_marks.py"
    marked, half = "keycloak_create_user", "github_add_collaborator"
    rows = [(marked, True), (half, True), (marked, True), (half, False), ("x", True)]
    given = tmp_path / "tools.jsonl"
    given.write_text(
        "\n".join(json.dumps({"tool": t, "destructiveHint": d}) for t, d in rows)
    )
    ran = subprocess.run(
        [sys.executable, str(script), str(given)], capture_output=True, text=True
    )
    assert ran.returncode == 1, ran.stderr
    assert marked in ran.stdout and half not in ran.stdout


def _read(tool: str, arguments: Mapping[str, object]) -> dict[str, object]:
    params = {"server": "hub", "tool": tool, "arguments": arguments}
    return dict(json.loads(shown_plan_arguments("fleet.call", params, None)))


def test_an_approver_reads_who_gets_which_right_on_what() -> None:
    who = {"owner": "acme", "repo": "site", "username": "sam", "permission": "admin"}
    shown = _read("github_add_collaborator", who)
    assert {name: shown[f"arguments.{name}"] for name in who} == who
    assert "note" not in shown


def test_the_secret_of_a_new_account_stays_masked() -> None:
    user = {"username": "sam", "password": SECRET, "note": SECRET, "is_admin": True}
    shown = _read("mealie_post_admin_users", {"data": user})
    assert shown["arguments.data.username"] == "sam"
    assert shown["arguments.data.is_admin"] is True
    assert SECRET not in str(shown)
    assert "masked" in str(shown["note"]) and "target" not in str(shown["note"])


@pytest.mark.parametrize("value", ["a" * 141, "a\nb", "a\u202eb", 1.5, None])
def test_a_value_that_is_no_short_line_is_not_shown(value: object) -> None:
    shown = _read("github_add_collaborator", {"username": value})
    assert shown["arguments.username"] == "[NOT_SHOWN]"
    assert "target is not shown" in str(shown["note"])


def test_a_name_counts_in_each_way_of_writing() -> None:
    given = {"body": {"UserId": "u-1", "IsAdministrator": True, "groupId": ["g"]}}
    shown = _read("jellyfin_update_user_policy", given)
    assert shown["arguments.body.UserId"] == "u-1"
    assert shown["arguments.body.IsAdministrator"] is True
    assert shown["arguments.body.groupId[0]"] == "g"


def test_another_tool_shows_no_value_by_its_name() -> None:
    shown = _read("mail_send", {"username": "sam"})
    assert shown["arguments.username"] == "[NOT_SHOWN]"


def test_no_number_of_arguments_pushes_out_who_gets_the_right() -> None:
    many: dict[str, object] = {f"a{i:03}": True for i in range(90)}
    shown = _read("github_add_collaborator", many | {"username": "sam", "repo": "site"})
    assert shown["arguments.username"] == "sam" and shown["arguments.repo"] == "site"
    assert "more" in str(shown["..."])
    members: dict[str, object] = {"user_ids": ["u-1", "u-2"], "role": "admin"}
    shown = _read("github_add_collaborator", many | members)
    assert shown["arguments.user_ids[1]"] == "u-2"
    assert shown["arguments.role"] == "admin"
