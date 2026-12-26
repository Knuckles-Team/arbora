"""A call without a sign-in says where to sign in, and does not wait (ARBORA-IDENTITY-R059.6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.api.errors import _fleet_details
from arbora.fleet.account_store import SignInNeeded
from arbora.fleet.connected_account import sign_in_refusal
from arbora.security import anonymous, local_access, local_open
from arbora.security.local_access import LocalAccess

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.6")

ADDRESS = "/auth/connect?server=notes"
OPEN = "arbora open --port 8000 --connect notes"


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> LocalAccess:
    holder = LocalAccess(8000, tmp_path / "access")
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", holder)
    return holder


def _refused(code: str = "INTERACTION_REQUIRED") -> dict[str, str]:
    said = sign_in_refusal("notes", SignInNeeded("notes"))
    assert said is not None
    detail = said[1]
    return _fleet_details(code, {"server": "notes", "tool": "read", "detail": detail})


def test_with_sign_in_the_refusal_names_the_page() -> None:
    told = _refused()
    assert told["connect_url"] == ADDRESS and "open_command" not in told
    assert told["detail"].startswith("sign-in to notes needed; nothing was done.")
    assert told["detail"].endswith(ADDRESS)


def test_without_sign_in_it_also_names_the_command(local: LocalAccess) -> None:
    local.note_page(8000, full=True)
    told = _refused()
    assert (told["connect_url"], told["open_command"]) == (ADDRESS, OPEN)
    assert told["detail"].endswith(OPEN)


def test_without_a_page_it_names_no_address_and_says_how_to_get_one(
    local: LocalAccess,
) -> None:
    told = _refused()
    assert "connect_url" not in told and "open_command" not in told
    assert told["install_command"] == "pip install 'arbora[overstory]'"
    assert told["detail"].endswith(told["start_command"])


def test_no_other_refusal_sends_anybody_to_the_page() -> None:
    assert "connect_url" not in _refused("CHILD_REFUSED")


def test_the_name_of_a_server_becomes_no_other_address_and_no_other_command(
    local: LocalAccess,
) -> None:
    local.note_page(8000, full=True)
    ways = anonymous.how_to_connect("a&b=/../x; rm")
    assert ways["connect_url"] == "/auth/connect?server=a%26b%3D%2F..%2Fx%3B%20rm"
    assert ways["open_command"].endswith("--connect 'a&b=/../x; rm'")


@pytest.mark.parametrize("full", [True, False])
def test_the_command_opens_the_page_of_this_server(
    full: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    directory = tmp_path / "installation"
    for module in (local_open, local_access):
        monkeypatch.setattr(module, "access_dir", lambda: directory)
    holder = LocalAccess(8000, directory)
    holder.note_page(8000, full=full)
    assert local_open.main(["--connect", "notes", "--print"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith(f"http://127.0.0.1:8000{ADDRESS}#code=")
    holder.close()
