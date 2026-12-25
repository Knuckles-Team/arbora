"""A request without sign-in, from its admission to the check of a personal act."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.invoke.attended import attended_refusal, with_own_client
from arbora.core.settings import RuntimeConfig
from arbora.security import anonymous
from arbora.security.local_access import LocalAccess, issue_code

PORT, ORIGIN = 8000, "http://127.0.0.1:8000"


@pytest.mark.parametrize(
    "act",
    [
        "fleet.tools.toggle",
        # What decides about later calls: a program would open the door for itself.
        "approvals.rules.set",
        "approvals.rules.remove",
        "policy.action_rules.remove",
        "policy.update",
        "fleet.server.admit",
    ],
)
@pytest.mark.parametrize("way", ["page", "secret"])
@pytest.mark.spec("ARBORA-OPS-R918.27")
async def test_only_the_session_of_the_page_carries_out_a_personal_act(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, way: str, act: str
) -> None:
    holder = LocalAccess(PORT, tmp_path / "access")
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", holder)
    given = {"host": "127.0.0.1:8000"}
    if way == "page":
        code = issue_code(PORT, tmp_path / "access")
        given |= {"origin": ORIGIN, "x-arbora-page-session": holder.redeem(code)}
    else:
        given["authorization"] = f"Bearer {holder.secret_path.read_text()}"
    scope = {
        "type": "http",
        "scheme": "http",
        "method": "POST",
        "path": "/api/v1/ops/fleet.tools.toggle",
        "client": ("127.0.0.1", 50000),
        "headers": [(k.encode(), v.encode()) for k, v in given.items()],
    }

    async def local(_request: Any) -> Any:
        return anonymous.session()

    request: Any = SimpleNamespace(
        scope=scope,
        cookies={},
        headers=SimpleNamespace(get=lambda *_: "", getlist=lambda _: []),
    )
    caller = await AmbientHTTPAuthenticator(session_for_request=local).authenticate(
        request
    )
    asked = with_own_client(act, {}, caller, nested=False)
    refusal = attended_refusal(act, {}, asked, RuntimeConfig())
    assert (refusal is None) is (way == "page")
    asked = with_own_client("preferences.set", {}, caller, nested=False)
    assert attended_refusal("preferences.set", {}, asked, RuntimeConfig()) is None
