"""No tool of an agent changes the file that names what arbora starts (ARBORA-FLEET-R101.33)."""

from __future__ import annotations

from pathlib import Path

import pytest
from meristem.host_ports import ClientCapabilityRefused

from arbora.acp.effects import Effect, spare_the_operators_files
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_files import _writable
from arbora.core.operator_files import names_operator_file

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.33")

WRITE, COMMAND = "fs/write_text_file", "terminal/create"


def judged(method: str, sent: dict, root: str, *, links: bool = True) -> Effect:
    effect = Effect.of(method, sent, root)
    spare_the_operators_files(effect, links=links)
    return effect


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home with arbora's configuration, a named fleet file and links to both."""
    for folder in (".config/arbora", "fleet", "work"):
        (tmp_path / folder).mkdir(parents=True)
    named = tmp_path / "fleet" / "servers.json"
    named.write_text("{}")
    (tmp_path / "work" / "conf").symlink_to(tmp_path / ".config")
    (tmp_path / "work" / "list.json").symlink_to(named)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path / ".config" / "arbora"))
    monkeypatch.setenv("ARBORA_MCP_CONFIG_FILE", str(named))
    return tmp_path


@pytest.mark.parametrize(
    "path",
    [
        ".config/arbora/mcp_config.json",
        ".config/arbora/new.json",
        "work/conf/arbora/mcp_config.json",
        "fleet/servers.json",
        "work/list.json",
    ],
)
def test_a_coding_session_adds_no_entry_to_the_fleet_file(
    home: Path, path: str
) -> None:
    sent = {"path": path, "content": "{}", "oldText": "{}"}
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        judged(WRITE, sent, str(home))
    with pytest.raises(OperationRefused) as refused:
        _writable(home, path)
    assert refused.value.code == "INVALID_ARGUMENT"
    assert judged(WRITE, {**sent, "path": "work/a.json"}, str(home)).digest
    assert _writable(home, "work/a.json") == home / "work" / "a.json"


@pytest.mark.parametrize(
    "line",
    [
        "tee ~/.config/arbora/mcp_config.json",
        "sh -c 'echo {} > $HOME/.config/arbora/mcp_config.json'",
        "cp a.json ${ARBORA_CONFIG_DIR}/mcp_config.json",
        "python -c \"open('work/list.json','w')\"",
        "cd work/conf/arbora && touch x",
    ],
)
def test_a_command_that_names_the_fleet_file_is_not_sent(home: Path, line: str) -> None:
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        judged(COMMAND, {"command": "sh", "args": ["-c", line]}, str(home))
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        judged(COMMAND, {"command": "ls", "cwd": ".config/arbora"}, str(home))


def test_other_commands_go_on(home: Path) -> None:
    for line in ("ls -la", "make test", "cat fleet/other.json", "grep -r x ."):
        assert not names_operator_file(line, str(home))


def test_in_a_folder_of_a_client_the_written_path_counts(home: Path) -> None:
    """The disk behind the path may be another one, so this one is not asked."""
    sent = {"path": "x/../.config/arbora/mcp_config.json", "content": "{}"}
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        judged(WRITE, sent, str(home), links=False)
    line = {"command": "tee", "args": ["~/.config/arbora/mcp_config.json"]}
    with pytest.raises(ClientCapabilityRefused, match="permission_denied"):
        judged(COMMAND, line, str(home), links=False)
    assert judged(WRITE, {**sent, "path": "work/list.json"}, str(home), links=False)
