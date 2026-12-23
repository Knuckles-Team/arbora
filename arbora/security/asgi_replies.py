"""Read one ASGI request body and answer one in JSON, for the identity middleware."""

from __future__ import annotations

import json
from typing import Any

__all__ = ["read_body", "send_json"]


async def send_json(send: Any, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def read_body(receive: Any, limit: int = 1_048_576) -> bytes | None:
    """The whole request body, or ``None`` past ``limit`` bytes or on a disconnect."""
    body = bytearray()
    while True:
        message = await receive()
        if message.get("type") != "http.request":
            return None
        body.extend(message.get("body", b""))
        if len(body) > limit:
            return None
        if not message.get("more_body", False):
            return bytes(body)
