"""A loopback embedding model for the memory tests: equal meaning, equal direction."""

from __future__ import annotations

import http.server
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager

#: The words of one row mean the same here; every other word counts a little for the last.
_MEANINGS = (
    {"tea", "drink", "drinks", "beverage"},
    {"meeting", "appointment", "calendar"},
    {"zephyr", "project"},
)


def vector_of(text: str) -> list[float]:
    words = re.findall(r"[a-z]+", text.lower())
    return [*(float(sum(w in same for w in words)) for same in _MEANINGS), 0.1]


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        rows = [
            {"index": place, "embedding": vector_of(text)}
            for place, text in enumerate(asked["input"])
        ]
        body = json.dumps({"data": rows}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def embeddings() -> Iterator[dict[str, str]]:
    """The settings of an engine that embeds with this model."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield {
            "MEDULLA_EMBEDDING_URL": f"http://127.0.0.1:{server.server_port}/v1",
            "MEDULLA_EMBEDDING_MODEL": "boot-embeddings",
            "MEDULLA_EMBEDDING_DIMS": "4",
        }
    finally:
        server.shutdown()
        server.server_close()
