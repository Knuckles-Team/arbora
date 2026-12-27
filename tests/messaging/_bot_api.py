"""A Telegram Bot API on this machine, which a test speaks through as the person."""

from __future__ import annotations

import http.server
import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ._fakes import synthetic_token

__all__ = ["TOKEN", "BotApi", "bot_api"]

TOKEN = synthetic_token("123456", ":", "chat", "secret")


class BotApi:
    """``say`` is a message of a person; ``sent`` holds what arbora wrote, in order."""

    def __init__(self) -> None:
        self._new = threading.Condition()
        self._updates: list[dict[str, Any]] = []
        self._number = 0
        self.sent: list[tuple[int, str]] = []
        #: How many of the next sends the platform refuses.
        self.refuse = 0
        self.address = ""

    def say(self, text: str, *, user: int = 7, kind: str = "private") -> None:
        with self._new:
            self._number += 1
            message = {
                "message_id": self._number,
                "date": int(time.time()),
                "chat": {"id": user if kind == "private" else -user, "type": kind},
                "from": {"id": user, "first_name": "Ada"},
                "text": text,
            }
            self._updates.append({"update_id": self._number, "message": message})
            self._new.notify_all()

    def texts(self) -> list[str]:
        return [text for _chat, text in self.sent]

    def answer(self, method: str, asked: dict[str, Any]) -> tuple[int, Any]:
        if method == "getUpdates":
            return 200, self._after(int(asked.get("offset") or 0))
        if method == "sendMessage":
            if self.refuse:
                self.refuse -= 1
                return 429, None
            self.sent.append((int(asked["chat_id"]), str(asked["text"])))
            return 200, {"message_id": 1000 + len(self.sent)}
        return 200, {"id": 1, "username": "arbora_bot", "is_bot": True}

    def _after(self, offset: int) -> list[dict[str, Any]]:
        with self._new:
            self._updates = [u for u in self._updates if u["update_id"] >= offset]
            if not self._updates:
                self._new.wait(1.0)
            return list(self._updates)


@contextmanager
def bot_api() -> Iterator[BotApi]:
    api = BotApi()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            asked = json.loads(self.rfile.read(size) or b"{}")
            is_known = self.path.startswith(f"/bot{TOKEN}/")
            method = self.path.rsplit("/", 1)[-1]
            status, result = api.answer(method, asked) if is_known else (404, None)
            told: dict[str, Any] = {"ok": status == 200, "result": result}
            if status == 429:
                told |= {"error_code": 429, "parameters": {"retry_after": 1}}
            body = json.dumps(told).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST

        def log_message(self, format: str, *args: Any) -> None:
            """Nothing: a line would hold the token of the address."""

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    api.address = f"http://127.0.0.1:{server.server_address[1]}/bot"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield api
    finally:
        server.shutdown()
        server.server_close()
