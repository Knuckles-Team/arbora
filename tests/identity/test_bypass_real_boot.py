"""A person switches the bypass on at the page of a served arbora (ARBORA-OPS-R918.29.1)."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from arbora.access.bypass import BYPASS_FILE, Allowance, write_bypass
from tests import test_real_boot as real_boot
from tests.access.bypass_support import DAY, forbid
from tests.identity.test_console_confirm_real_boot import (
    _again,
    _confirm,
    _done,
    _held,
    _person,
    _root,
)
from tests.identity.test_provider_sign_in_real_boot import _api, call
from tests.identity.test_restart_real_boot import _kill
from tests.identity.test_sessions_end_real_boot import _is_up
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, TENANT, _wait

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R918.29.1"),
]
ON, OFF, GET = (f"approvals.bypass.{word}" for word in ("on", "off", "get"))
LAUNCHER = Path(real_boot.__file__).with_name("_boot_bypass_arbora.py")


@contextmanager
def _served(folder: Path) -> Iterator[tuple[Any, ...]]:
    key = {"ARBORA_PLAN_SEAL_KEY_HEX": "ab" * 32, "BOOT_BYPASS_FOLDER": str(folder)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "ARBORA_ENTRY", (sys.executable, "-P", str(LAUNCHER)))
        with _root(**key) as parts:
            yield parts
    forbid(folder)


def _allow(folder: Path, *people: str) -> None:
    """What root of the host writes; the page is one of the clients."""
    forbid(folder)
    now = int(time.time() * 1000)
    allowed = Allowance(TENANT, people, ("web", "tool"), DAY, now - 1, now + DAY)
    write_bypass(folder, allowed)
    (folder / BYPASS_FILE).chmod(0o444)
    folder.chmod(0o555)


def _state(person: Any) -> dict[str, Any]:
    status, answer = call(person, GET, {})
    assert status == 200, answer
    return dict(answer["result"])


def test_only_a_new_sign_in_at_the_page_switches_it_on(tmp_path: Path) -> None:
    folder = tmp_path / "bypass"
    with _served(folder) as (stack, provider, _browser, root):
        me = _person(root, "root")["principal_id"]
        assert _state(root)["allowed"] is False
        # Root of the host has not allowed it: the sign-in alone switches nothing on.
        refused = _held(root, ON, {"minutes": 5})
        assert _again(provider, root, refused).status_code == 303
        status, answer = _confirm(root, refused)
        assert answer["error"]["code"] == "BYPASS_NOT_ALLOWED", (status, answer)

        _allow(folder, me)
        seen = _state(root)
        assert (seen["allowed"], seen["on"]) == (True, False)
        _refused_to_programs(stack, provider, root)
        assert _state(root)["on"] is False

        # A session of nobody is not found, also after the sign-in.
        foreign = _held(root, ON, {"session": "a2a-context-" + "0" * 64})
        assert _again(provider, root, foreign).status_code == 303
        assert _confirm(root, foreign)[1]["error"]["code"] == "NOT_FOUND"

        [one] = _done(provider, root, ON, {"minutes": 5})["switches"]
        assert one["until_ms"] - one["since_ms"] == 5 * 60_000
        stack["restart_arbora"](_kill)
        _wait(lambda: _is_up(root), timeout=120, what="arbora", logs=stack["logs"])
        assert _state(root)["on"] is True

        # A program of the person can end it, and then it is off for the page as well.
        token = provider._token("root", {"groups": ["it"], "azp": "tool"})
        ended = _api(stack, token, OFF, {})
        assert ended.status_code == 200, ended.text
        assert _state(root)["on"] is False


def _refused_to_programs(stack: Any, provider: Any, root: Any) -> None:
    """A stolen token and the reference of a held plan are not enough, at any door."""
    plan_ref = _held(root, ON, {})
    token = provider._token("root", {"groups": ["it"], "azp": "tool"})
    base, bearer = stack["base_url"], {"Authorization": f"Bearer {token}"}
    ways = {
        "/api/v1/ops/approvals.bypass.on": {"Arbora-Plan-Ref": plan_ref},
        f"/api/v1/console/confirmations/{plan_ref}/confirm": {},
        f"/api/v1/console/confirmations/{plan_ref}/sign-in": {},
    }
    for path, more in ways.items():
        headers = {**bearer, **more, "Idempotency-Key": "k1"}
        sent = httpx.post(f"{base}{path}", headers=headers, json={}, timeout=30)
        assert sent.status_code in (401, 403), (path, sent.text)
    # The page without the new sign-in is not enough either.
    assert _confirm(root, plan_ref)[0] == 403
