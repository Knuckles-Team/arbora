"""A downstream fleet server stub that records the bearer of each call."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from joserfc import jwt

from arbora.core.settings import RuntimeConfig
from arbora.security.forward_credential import process_signing_key

NOW_OFFSET = 0

#: The host config view the test credential is minted and verified under.
CONFIG = RuntimeConfig()


class Downstream:
    """An HTTP-shaped client: its transport carries headers, its call records them."""

    def __init__(self, server_id: str) -> None:
        self.server_id = server_id
        self.transport = SimpleNamespace(headers={})
        self.bearers: list[str] = []
        self.opened = False

    async def __aenter__(self) -> Downstream:
        self.opened = True
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def call_tool(self, tool: str, arguments: dict[str, Any]) -> Any:
        header = self.transport.headers.get("Authorization", "")
        self.bearers.append(header.removeprefix("Bearer "))
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps({"ok": 1}))])

    def accepts(self, token: str) -> bool:
        """Audience validation as this server performs it."""
        claims = jwt.decode(token, process_signing_key(CONFIG)).claims
        return claims.get("aud") == self.server_id
