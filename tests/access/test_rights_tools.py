"""A tool that changes credentials or rights asks one person (ARBORA-OPS-R918.28)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from arbora.access.rights_tools import LISTED
from arbora.api.registry import Confirm, Effect, PrincipalRule
from arbora.fleet.asked_calls import UNLISTED

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.28")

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
    assert UNLISTED.judged("another-server", tool, PLAIN) == PLAIN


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
