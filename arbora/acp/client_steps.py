"""What arbora sends to the client for one step, and the checked answer (ARBORA-ACP-R001.6)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from meristem.host_ports import ClientCapabilityRefused

from .client_answers import checked_name, checked_text
from .coding_session import ClientCapability
from .dangers import without_secret_files
from .effects import Effect

if TYPE_CHECKING:
    from .adapter import HostedACPAgent

__all__ = ["ClientSteps"]

#: The client reads whether a person answered or the bypass. It takes the second only when
#: its own person accepted that (ARBORA-OPS-R918.29.4).
_BY_PERSON: Mapping[str, Any] = MappingProxyType({})
_BY_BYPASS: Mapping[str, Any] = MappingProxyType({"bypass": True})
_EXTENSIONS = frozenset({ClientCapability.LIST_FILES, ClientCapability.SEARCH_FILES})
_SEARCHES = frozenset({ClientCapability.SEARCH_FILES})


class ClientSteps:
    """The requests of one session to its client."""

    def __init__(self, session_id: str, most: int) -> None:
        """``most`` is how many bytes one answer can have."""
        self._session_id, self._most = session_id, most

    async def forward(self, agent: HostedACPAgent, effect: Effect, said_by: str) -> str:
        """``said_by`` is the outcome of the decision that the client acts on."""
        client: Any = agent._client
        if client is None:
            raise ClientCapabilityRefused("client_disconnected")
        sid, sent = self._session_id, effect.params
        said = _BY_BYPASS if said_by == "bypass" else _BY_PERSON
        if effect.method in _EXTENSIONS:
            found = await client.ext_method(effect.method, {"sessionId": sid, **sent})
            return _listed(effect.method, self._text(found.get("content")))
        if effect.method == ClientCapability.READ_TEXT_FILE:
            wanted = {key: sent[key] for key in ("line", "limit") if key in sent}
            answer = await client.read_text_file(sid, sent["path"], **wanted)
            return self._text(answer.content)
        if effect.method == ClientCapability.WRITE_TEXT_FILE:
            await client.write_text_file(
                content=sent["content"],
                path=sent["path"],
                session_id=sid,
                arbora={"digest": effect.digest, "base": effect.base, **said},
            )
            return "written"
        return await self._terminal(client, effect, said)

    def _text(self, value: Any) -> str:
        return checked_text(value, self._most)

    async def _terminal(
        self, client: Any, effect: Effect, said: Mapping[str, Any]
    ) -> str:
        sid, sent = self._session_id, effect.params
        if effect.method == ClientCapability.TERMINAL_CREATE:
            started = await client.create_terminal(
                sid,
                sent["command"],
                args=list(sent.get("args") or ()),
                cwd=sent["cwd"],
                output_byte_limit=sent.get("outputByteLimit"),
                arbora={"digest": effect.digest, **said},
            )
            checked_name(started.terminal_id)
            return _json(started)
        terminal = sent["terminalId"]
        steps: dict[str, Callable[..., Awaitable[Any]]] = {
            ClientCapability.TERMINAL_OUTPUT: client.terminal_output,
            ClientCapability.TERMINAL_WAIT_FOR_EXIT: client.wait_for_terminal_exit,
            ClientCapability.TERMINAL_KILL: client.kill_terminal,
            ClientCapability.TERMINAL_RELEASE: client.release_terminal,
        }
        answer = await steps[effect.method](session_id=sid, terminal_id=terminal)
        return self._text(_json(answer))


def _listed(method: str, text: str) -> str:
    """What a list or a search found; a search never shows a line of a secrets file."""
    return without_secret_files(text) if method in _SEARCHES else text


def _json(answer: Any) -> str:
    if answer is None:
        return ""
    return json.dumps(answer.model_dump(by_alias=True, exclude_none=True, mode="json"))
