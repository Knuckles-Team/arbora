"""Arbora has one A2A address and one public card, however it is started (ARBORA-A2A-R042.1).

Read from the routes of the applications that a started arbora really serves: its own door
and its page, with all that is mounted in them, for each way of signing in.
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from types import MappingProxyType

import httpx
import pytest

from tests._boot_noted_routes import watched
from tests.test_real_anonymous_boot import anonymous_boot
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    _booted_stack,
    _free_port,
    _wait,
)

pytestmark = [
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-A2A-R042.1"),
]

ONLY = {("POST", "/a2a"): 1, ("GET", "/.well-known/agent-card.json"): 1}
#: Addresses that arbora had once, and one that it never had.
GONE = ("/a2a/.well-known/agent-card.json", "/a2a/agent", "/a2a/other")


def _of_a2a(method: str, path: str) -> bool:
    """A route of the protocol: below its address, or a card under any name."""
    parts = path.lower().split("/")
    card = parts[-1].startswith(("agent-card", "agent.json"))
    return method != "HEAD" and ("a2a" in parts or card)


@contextmanager
def _open(root: Path, page: int) -> Iterator[str]:
    with anonymous_boot(root, **_page(page, "none")) as stack:
        yield stack["url"]


def _signed_in(mode: str) -> Callable[[Path, int], AbstractContextManager[str]]:
    @contextmanager
    def boot(_root: Path, page: int) -> Iterator[str]:
        client = {
            "WEBUI_OIDC_CLIENT_ID": "boot-page",
            "WEBUI_OIDC_CLIENT_SECRET": uuid.uuid4().hex,
        }
        env = client if mode == "oidc" else {}
        with _booted_stack(extra_config=_page(page, mode), extra_env=env) as stack:
            yield stack["base_url"]

    return boot


def _page(port: int, mode: str) -> dict[str, str]:
    origin = {} if mode == "none" else {"WEBUI_ORIGIN": f"http://127.0.0.1:{port}"}
    named = {"ENABLE_WEB_UI": "true", "ARBORA_WEBUI_PORT": str(port)}
    return {**named, **origin, "WEBUI_AUTH_MODE": mode}


MODES: MappingProxyType[str, Callable[[Path, int], AbstractContextManager[str]]] = (
    MappingProxyType(
        {
            "no sign-in": _open,
            "a provider and its page": _signed_in("oidc"),
            "a provider, tokens only": _signed_in("required"),
        }
    )
)


@pytest.mark.parametrize("mode", MODES)
def test_the_served_applications_have_one_a2a_address_and_one_card(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    path, noted = watched(tmp_path / "noted")
    monkeypatch.setenv("PYTHONPATH", path)
    page = _free_port()
    root = tmp_path / "root"
    root.mkdir()

    def served() -> dict[int, list[tuple[str, str]]]:
        lines = noted.read_text().splitlines() if noted.exists() else ()
        rows = [json.loads(line) for line in lines]
        return {row["port"]: [tuple(one) for one in row["routes"]] for row in rows}

    with MODES[mode](root, page) as url:
        _wait(lambda: page in served(), timeout=120, what="the page", logs=None)
        door = served()[int(url.rpartition(":")[2])]
        # The note is of the whole application, or it would prove nothing.
        assert {("GET", "/health"), ("GET", "/.well-known/agent-card.json")} <= {*door}
        assert len(served()[page]) > 10, served()[page]
        found = Counter(
            one for routes in served().values() for one in routes if _of_a2a(*one)
        )
        assert found == ONLY
        card = httpx.get(f"{url}/.well-known/agent-card.json", trust_env=False)
        assert card.status_code == 200 and card.json()["url"] == f"{url}/a2a"
        slash = httpx.post(f"{url}/a2a/", json={}, trust_env=False)
        assert slash.headers.get("location") in {None, f"{url}/a2a"}, slash.text
        assert slash.status_code in {307, 401, 404, 405}
        for gone in GONE:
            for method in ("GET", "POST"):
                answer = httpx.request(method, url + gone, json={}, trust_env=False)
                assert answer.status_code in {401, 404, 405}, (
                    method,
                    gone,
                    answer.text,
                )
