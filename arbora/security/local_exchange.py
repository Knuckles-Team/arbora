"""The one route of the mode without sign-in that needs no secret: a code exchange."""

from __future__ import annotations

import json
from typing import Any

from arbora.security import anonymous
from arbora.security.local_access import LocalSecretRequired

_MAX_BODY = 1024
#: What a web listener never serves without proof of the person.
_GUARDED = ("/api", "/chat", "/configure", "/ag-ui", "/mcp", "/a2a", "/metrics")


def is_page_read(scope: Any) -> bool:
    """A read of the page's own files, or its question which mode this is."""
    path = str(scope.get("path", ""))
    return scope.get("method") in {"GET", "HEAD"} and not any(
        path == prefix or path.startswith(prefix + "/") for prefix in _GUARDED
    )


async def _body(receive: Any) -> bytes:
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if len(body) > _MAX_BODY:
            raise ValueError("Request body too large")
        if not message.get("more_body"):
            return body


async def _reply(send: Any, status: int, document: dict[str, str]) -> None:
    payload = json.dumps(document).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"cache-control", b"no-store"),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


async def _exchange(scope: Any, receive: Any) -> str:
    if "origin" not in anonymous.check_ingress(scope):
        raise PermissionError("The exchange is for arbora's own page")
    document = json.loads(await _body(receive))
    code = document.get("code") if isinstance(document, dict) else None
    if not isinstance(code, str):
        raise ValueError("A code is required")
    return anonymous.local_access().redeem(code)


async def answer_exchange(scope: Any, receive: Any, send: Any) -> bool:
    """Answer a ``POST`` to the exchange path; ``False`` for every other request."""
    if scope.get("method") != "POST" or scope.get("path") != anonymous.EXCHANGE_PATH:
        return False
    try:
        session = await _exchange(scope, receive)
    except LocalSecretRequired as exc:
        await _reply(send, 401, {"error": str(exc), "code": exc.code})
    except (PermissionError, ValueError, UnicodeError):
        await _reply(send, 403, {"error": "Anonymous local request refused"})
    else:
        await _reply(send, 200, {"session": session})
    return True
