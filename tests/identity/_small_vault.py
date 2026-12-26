"""A secret store for tests: the few requests of a KV v2 store that arbora sends."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

TOKEN = "vault-token-of-the-test"  # sanitizer:ignore - synthetic


class SmallVault:
    """Each key with its values; a write counts only on the version it names."""

    def __init__(self) -> None:
        self.held: dict[str, list[dict[str, Any]]] = {}
        #: Keys whose newest value somebody deleted by hand; their versions still count.
        self.emptied: set[str] = set()
        #: The status of a deletion that the store does not do.
        self.keeps_former: int = 0
        self._lock = threading.Lock()

    def answer(self, method: str, path: str, sent: Any) -> tuple[int, dict[str, Any]]:
        kind, _, key = path.removeprefix("/v1/secret/").partition("/")
        acts = {
            ("GET", "data"): {True: self._read_emptied}.get(
                key in self.emptied, self._read
            ),
            ("POST", "data"): self._write,
            ("DELETE", "metadata"): {0: self._drop}.get(
                self.keeps_former, self._keep_former
            ),
        }
        if (method, kind) in acts:
            with self._lock:
                return acts[method, kind](key, sent)
        return (200, {"data": {"id": "t"}}) if "lookup-self" in path else (404, {})

    def _read(self, key: str, _sent: Any) -> tuple[int, dict[str, Any]]:
        versions = self.held.get(key)
        if not versions:
            return 404, {"errors": []}
        found = {"data": versions[-1], "metadata": {"version": len(versions)}}
        return 200, {"data": found}

    def _write(self, key: str, sent: Any) -> tuple[int, dict[str, Any]]:
        versions = self.held.setdefault(key, [])
        if sent.get("options", {}).get("cas", len(versions)) != len(versions):
            said = "check-and-set parameter did not match the current version"
            return 400, {"errors": [said]}
        versions.append(sent["data"])
        self.emptied.discard(key)
        return 200, {"data": {"version": len(versions)}}

    def _read_emptied(self, key: str, _sent: Any) -> tuple[int, dict[str, Any]]:
        """As a KV v2 store answers for a version that was deleted but not destroyed."""
        versions = len(self.held[key])
        gone = {"version": versions, "deletion_time": "2026-01-01T00:00:00Z"}
        return 404, {"data": {"data": None, "metadata": gone}}

    def _keep_former(self, _key: str, _sent: Any) -> tuple[int, dict[str, Any]]:
        return self.keeps_former, {"errors": ["permission denied"]}

    def _drop(self, key: str, _sent: Any) -> tuple[int, dict[str, Any]]:
        self.held.pop(key, None)
        return 204, {}


@contextmanager
def served_vault(vault: SmallVault) -> Iterator[str]:
    """``vault`` behind a real listener; its address."""

    class Handler(BaseHTTPRequestHandler):
        def _answers(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            sent = json.loads(self.rfile.read(length) or b"null")
            path = unquote(urlsplit(self.path).path)
            known = self.headers.get("X-Vault-Token") == TOKEN
            said = vault.answer(self.command, path, sent) if known else (403, {})
            body = b"" if said[0] == 204 else json.dumps(said[1]).encode()
            self.send_response(said[0])
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_DELETE = _answers

        def log_message(self, format: str, *args: Any) -> None:
            """Quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
