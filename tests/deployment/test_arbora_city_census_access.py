"""The census read of ``up`` proves itself at the local door (ARBORA-DEPLOY-R019.8)."""

from __future__ import annotations

import json
import threading
import urllib.error
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import arbora_city
from arbora.security.local_access import LocalAccess, LocalSecretRequired

PAGE = {
    "ok": True,
    "result": {
        "value": {
            "servers": [{"server": "fixture-a", "surfaces": {"tools": {"count": 2}}}],
            "next_cursor": None,
        }
    },
}


class _Door(BaseHTTPRequestHandler):
    """A listener that admits a request as the serving process does."""

    access: LocalAccess | None = None

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["content-length"]))
        assert self.access is not None
        try:
            self.access.admit({k.lower(): v for k, v in self.headers.items()})
            status = 200
        except LocalSecretRequired:
            status = 401
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(PAGE).encode())

    def log_message(self, *_: Any) -> None:
        return None


@pytest.fixture
def door(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Door)
    access = LocalAccess(server.server_port)
    monkeypatch.setattr(_Door, "access", access)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    access.close()
    server.shutdown()
    server.server_close()


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_census_read_sends_the_local_secret(
    door: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = f"http://127.0.0.1:{door}"
    assert arbora_city._catalog_tools(url) == {"fixture-a": 2}
    # The serving process looks for its secret in the same folder as ``up`` does.
    data = arbora_city.child_environment({})["XDG_DATA_HOME"]
    monkeypatch.setenv("XDG_DATA_HOME", data + "-other")
    with pytest.raises(urllib.error.HTTPError, match="401"):
        arbora_city._catalog_tools(url)
