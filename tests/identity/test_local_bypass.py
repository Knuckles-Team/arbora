"""The local person switches the bypass on at the page of their arbora (ARBORA-OPS-R918.29.6).

Engine, arbora, page and connector are real. Only the folder that root of the host writes
is one of the test.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.access.bypass import BYPASS_FILE, Allowance, write_bypass
from tests import test_real_boot as real_boot
from tests.access.bypass_support import DAY, forbid
from tests.identity import test_local_person_mode as local_mode
from tests.identity.test_local_person_mode import _held, _Local, _wipe

local = local_mode.local

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R918.29.6"),
]
ON, OFF, GET = (f"approvals.bypass.{word}" for word in ("on", "off", "get"))
LAUNCHER = Path(real_boot.__file__).with_name("_boot_bypass_arbora.py")


@pytest.fixture(scope="module", autouse=True)
def folder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Before ``local`` starts: where its arbora reads what the host allows."""
    host = tmp_path_factory.mktemp("host")
    found, started = host / "bypass", host / "arbora_of_the_test.py"
    started.write_text(
        "import os, runpy\n"
        f"os.environ['BOOT_BYPASS_FOLDER'] = {str(found)!r}\n"
        f"runpy.run_path({str(LAUNCHER)!r}, run_name='__main__')\n"
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "ARBORA_ENTRY", (sys.executable, "-P", str(started)))
        yield found
    forbid(found)


def _allow(folder: Path) -> None:
    forbid(folder)
    now = int(time.time() * 1000)
    allowed = Allowance("local", ("anonymous",), ("local",), DAY, now - 1, now + DAY)
    write_bypass(folder, allowed)
    (folder / BYPASS_FILE).chmod(0o444)
    folder.chmod(0o555)


def _confirm(local: _Local, plan: str, **headers: str) -> dict[str, Any]:
    key = {"idempotency-key": uuid.uuid4().hex, **headers}
    path = f"/api/v1/console/confirmations/{plan}/confirm"
    return dict(local.page.post(path, json={}, headers=key).json())


def test_only_a_click_at_the_local_page_switches_it_on(
    local: _Local, folder: Path
) -> None:
    held = local.ask(ON, {"minutes": 5})
    plan = held["error"]["details"]["plan_ref"]
    # Nobody allowed it on the host, so the click alone does nothing.
    assert _confirm(local, plan)["error"]["code"] == "BYPASS_NOT_ALLOWED"
    _allow(folder)
    assert local.ask(GET, {})["result"]["on"] is False

    # A program of this computer has the local secret, and it is not the page.
    asked = local.ask(ON, {"minutes": 5}, page=False)
    assert asked["ok"] is False, asked
    plan = local.ask(ON, {"minutes": 5})["error"]["details"]["plan_ref"]
    assert local.ask(ON, {"minutes": 5}, plan, page=False)["ok"] is False
    assert local.ask(GET, {})["result"]["on"] is False

    done = _confirm(local, plan)
    assert done["ok"] is True and done["result"]["on"] is True, done

    # What a program asks for runs now. A tool that says nothing about itself still waits.
    covered = _forgotten(local, "covered")
    assert covered["ok"] is True, f"{json.dumps(covered)}\n{local.logs()}"
    plan = _held(local, _wipe("/unknown"), page=False)
    refused = local.ask("fleet.call", _wipe("/unknown"), plan, page=False)
    assert "APPROVAL_REQUIRED" in json.dumps(refused) and local.wiped() == [], refused

    # Any program can end it, and the next call waits for the person again.
    assert local.ask(OFF, {}, page=False)["ok"] is True
    refused = _forgotten(local, "after")
    assert "APPROVAL_REQUIRED" in json.dumps(refused), refused


def _forgotten(local: _Local, key: str) -> dict[str, Any]:
    """A program deletes a memory entry of the person, which needs an approval."""
    note = {"key": key, "value": {"text": "kept"}}
    kept = local.confirmed("memory.write", note, page=False)
    assert kept["ok"] is True, kept
    return local.confirmed("memory.delete", {"key": key}, page=False)
