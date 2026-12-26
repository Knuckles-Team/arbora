"""The page that connects an account, as a browser gets it (ARBORA-IDENTITY-R059.2)."""

from __future__ import annotations

import re
from typing import Any

import httpx
import pytest

from arbora.api.http.connect_page import CONNECT_CALLBACK
from arbora.fleet.connect_machine import way_of
from arbora.security.local_access import PAGE_HEADER
from arbora.webui_host.connect_shell import CONNECT_PATHS, ConnectShell

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.2")

SCRIPT = "/auth/connect/page.js"
BACK = f"{CONNECT_CALLBACK}/{way_of('https://login.example')}"


async def _behind(_scope: Any, _receive: Any, send: Any) -> None:
    await send({"type": "http.response.start", "status": 299, "headers": []})
    await send({"type": "http.response.body", "body": b"behind"})


@pytest.fixture
def http() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(ConnectShell(_behind))
    return httpx.AsyncClient(transport=transport, base_url="https://arbora.example")


async def test_every_file_comes_under_the_strict_policy(http: Any) -> None:
    for path in (*CONNECT_PATHS, BACK):
        answer = await http.get(path)
        assert answer.status_code == 200
        policy = answer.headers["content-security-policy"]
        assert "default-src 'none'" in policy and "script-src 'self'" in policy
        assert "unsafe" not in policy and "frame-ancestors 'none'" in policy
        assert answer.headers["cache-control"] == "no-store"
        assert answer.headers["referrer-policy"] == "no-referrer"
        head = await http.head(path)
        assert head.headers["content-length"] == str(len(answer.content))
        assert head.content == b""


async def test_the_page_repeats_nothing_of_its_address(http: Any) -> None:
    plain = await http.get(BACK)
    asked = {"code": "code-1", "state": "s<script>", "error": "x", "iss": "y"}
    answered = await http.get(BACK, params=asked)
    assert answered.content == plain.content


async def test_the_page_has_one_script_file_and_says_what_to_do_without_it(
    http: Any,
) -> None:
    page = (await http.get("/auth/connect", params={"server": "notes"})).text
    assert re.findall(r"<script[^>]*>[^<]*", page) == [f'<script src="{SCRIPT}">']
    assert not re.search(r"\son\w+=|style=|https?:", page)
    assert "<noscript>" in page and "needs JavaScript" in page
    script = (await http.get(SCRIPT)).text
    assert not re.search(r"innerHTML|insertAdjacentHTML|document\.write|eval\(", script)
    # Arbora hears at whose return address the browser came back.
    assert "callback\\/([0-9a-f]{64})$/.exec(location.pathname)" in script
    assert "{ way: back[1] }" in script
    # The person reads whose page comes next, and goes there by a click of their own.
    assert "belongs to ' + address.host + ' and not to arbora" in script
    assert re.findall(r"location\.assign\([^)]*\)", script) == [
        "location.assign(address.href)"
    ]
    # Loaded again, the page has no answer any more and asks arbora nothing.
    assert "else if (query.has('state')) finish()" in script
    # Without sign-in arbora knows the page by its session in this header alone.
    assert f"{{ '{PAGE_HEADER}': session }}" in script.lower()
    # The answer leaves the address before the first request goes out.
    assert script.index("history.replaceState") < script.index("fetch(")


async def test_everything_else_goes_to_the_interface_behind_it(http: Any) -> None:
    for method, path in (
        ("POST", BACK),
        ("GET", CONNECT_CALLBACK),
        ("GET", f"{BACK}/x"),
        ("GET", f"{BACK}0"),
        ("GET", "/auth/connect/other"),
        ("GET", "/auth/connect/"),
        ("GET", "/"),
    ):
        assert (await http.request(method, path)).text == "behind"
