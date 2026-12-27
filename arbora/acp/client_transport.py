"""The one way of a run to the client: plain reads pass, all else needs its own yes.

``permit`` asks the person and keeps the yes under the digest of the exact effect. ``call``
spends that yes once and sends the effect (ARBORA-ACP-R001.10.1). A refusal is typed and
returns before anything is sent (ARBORA-ACP-R001.6), and each decision is traced
(ARBORA-ACP-R001.7).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import acp
from meristem.host_ports import ClientCapabilityRefused

from .client_answers import checked_name, checked_text
from .client_refusals import client_refusal, refused
from .coding_session import READS, ClientCapability, FolderKind
from .dangers import without_secret_files
from .effect_book import UNKEPT, EffectBook, Entry
from .effect_question import about, options, preview, question
from .effects import Effect, spare_the_operators_files
from .session_policy import AcpRefusal, AcpRefusalReason
from .trace import AcpTraceRecord, emit_acp_record

if TYPE_CHECKING:
    from .adapter import HostedACPAgent
    from .run_updates import RunUpdates

__all__ = ["ClientTransport"]


async def _may_act() -> None:
    """Outside a governed run nothing else decides whether a step may go on."""


#: What the record says about a yes, by the outcome of the decision.
_DECISIONS: Mapping[str, str] = MappingProxyType(
    {"granted": "once", "standing": "session"}
)


class ClientTransport:
    """The client side of one turn of one session."""

    def __init__(
        self,
        agent: HostedACPAgent,
        session_id: str,
        updates: RunUpdates | None = None,
        *,
        book: EffectBook = UNKEPT,
        gate: Callable[[], Awaitable[None]] = _may_act,
    ) -> None:
        """``gate`` waits or ends the run when it may not act at this moment."""
        self._agent = agent
        self._session_id = session_id
        self._updates = updates
        #: The yes for an effect, by its digest; each one is spent by one call.
        self._granted: dict[str, list[str]] = {}
        self._book = book
        self._gate = gate
        #: The commands that this turn started, and so may watch, end and release.
        self._terminals: set[str] = set()
        self._running: dict[str, Entry] = {}

    async def permit(self, method: str, params: Mapping[str, Any]) -> None:
        """Wait for the yes to exactly this effect, however long a person takes."""
        await self._gate()
        effect, session = self._effect(method, params)
        if _is_plain_read(effect):
            return
        call_id = self._updates.call_of(effect, params) if self._updates else None
        decision = await self._decided(session, effect, call_id)
        self._trace(effect.method, decision.outcome, decision.refusal_reason)
        if decision.outcome not in ("granted", "standing"):
            await self._book.not_sent(effect, "refused")
            raise ClientCapabilityRefused(AcpRefusalReason.PERMISSION_DENIED.value)
        self._granted.setdefault(effect.digest, []).append(decision.outcome)

    async def _decided(self, session: Any, effect: Effect, call_id: str | None) -> Any:
        """The decision about one effect, after the person read it where that is needed."""
        decision = await self._decide(session, effect, None)
        if decision.outcome == "permission_required":
            answer = await self._ask(effect, call_id or uuid4().hex)
            # The run may have been stopped, or the right withdrawn, while a person read.
            await self._gate()
            session = self._agent._session(self._session_id)
            return await self._decide(session, effect, answer)
        if call_id:
            # Nobody is asked, so the card itself shows the change.
            card = acp.update_tool_call(call_id, content=preview(effect))
            await self._agent._send_update(self._session_id, card)
        return decision

    async def call(self, method: str, params: Mapping[str, Any]) -> str:
        """Send one step; an effect without its own yes is asked about first."""
        effect, session = self._effect(method, params)
        if method in _TERMINAL_STEPS:
            return await self._watch(effect)
        if _is_plain_read(effect):
            await self._gate()
            self._read(session, method)
            return await self._sent(effect)
        if not self._granted.get(effect.digest):
            await self.permit(method, params)
        return await self._act(effect, self._granted[effect.digest].pop())

    async def _act(self, effect: Effect, outcome: str) -> str:
        """Send one effect that has its yes; it is on record before and after."""
        await self._gate()
        session = self._agent._session(self._session_id, touch=False)
        await self._decide(session, effect, "allow_once")
        entry = await self._book.begin(effect, _DECISIONS[outcome])
        try:
            answer = await self._sent(effect)
        except ClientCapabilityRefused as refused:
            if refused.reason not in _END_UNKNOWN:
                await self._ended(entry, "refused")
            raise
        if effect.method == ClientCapability.TERMINAL_CREATE:
            terminal = json.loads(answer)["terminalId"]
            self._terminals.add(terminal)
            self._running[terminal] = entry
        else:
            await self._ended(entry, "done")
        return answer

    async def _watch(self, effect: Effect) -> str:
        """A step about a command that this turn started, and about no other one."""
        terminal = str(effect.params.get("terminalId"))
        if terminal not in self._terminals:
            raise ClientCapabilityRefused("capability_not_declared")
        answer = await self._sent(effect)
        if effect.method in _COMMAND_ENDS and terminal in self._running:
            await self._ended(self._running.pop(terminal), "done")
        if effect.method == ClientCapability.TERMINAL_RELEASE:
            self._terminals.discard(terminal)
        return answer

    async def _ended(self, entry: Entry, result: str) -> None:
        """Record the end; the person reads it when that is not possible."""
        if await self._book.end(entry, result) or result != "done":
            return
        title = f"Done, but not recorded: {entry.name}"
        card = acp.start_tool_call(uuid4().hex, title, kind="other", status="failed")
        await self._agent._send_update(self._session_id, card)

    async def _sent(self, effect: Effect) -> str:
        """The checked answer of the client to one step."""
        self._agent._session(self._session_id, touch=False)
        try:
            return await self._forward(effect)
        except acp.RequestError as error:
            refusal = client_refusal(error)
            if refusal is None:
                raise
            raise refusal from None

    def _effect(self, method: str, params: Mapping[str, Any]) -> tuple[Effect, Any]:
        session = self._agent._session(self._session_id)
        request = session.admission.request
        effect = Effect.of(method, params, request.workspace_root)
        spare_the_operators_files(effect, links=request.folder is not FolderKind.CLIENT)
        return effect, session

    def _trace(
        self, method: str, outcome: str | None, reason: AcpRefusalReason | None
    ) -> None:
        admission = self._agent._session(self._session_id, teardown=True).admission
        principal = admission.snapshot.principal
        emit_acp_record(
            AcpTraceRecord(
                session_id=self._session_id,
                principal_id=principal.principal_id,
                tenant=principal.tenant,
                workspace_root=admission.request.traced_root,
                capability=method,
                permission_outcome=outcome,
                refusal_reason=reason.value if reason else None,
            )
        )

    async def _decide(self, session: Any, effect: Effect, answer: str | None) -> Any:
        agent = self._agent
        try:
            return agent._admission.decide_effect(
                session.admission,
                effect.method,
                client_connected=agent._client is not None,
                chat_adapter_available=agent.available,
                can_stand=effect.can_stand,
                permission_answer=answer,
            )
        except AcpRefusal as exc:
            self._trace(effect.method, None, exc.reason)
            await self._book.not_sent(effect, "policy")
            raise refused(exc) from None

    def _read(self, session: Any, method: str) -> None:
        agent = self._agent
        try:
            session.admission = agent._admission.check_capability(
                session.admission,
                method,
                client_connected=agent._client is not None,
                chat_adapter_available=agent.available,
            )
        except AcpRefusal as exc:
            raise refused(exc) from None

    async def _ask(self, effect: Effect, call_id: str) -> str:
        """Ask the person; a question that is closed without an answer is a no."""
        chosen = await self._agent.ask_person(
            self._session_id, question(effect, call_id), options(effect), about(effect)
        )
        return chosen or "reject"

    async def _forward(self, effect: Effect) -> str:
        client: Any = self._agent._client
        if client is None:
            raise ClientCapabilityRefused("client_disconnected")
        sid, sent = self._session_id, effect.params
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
                arbora={"digest": effect.digest, "base": effect.base},
            )
            return "written"
        return await self._terminal(client, effect)

    def _text(self, value: Any) -> str:
        return checked_text(value, self._agent.max_answer_bytes)

    async def _terminal(self, client: Any, effect: Effect) -> str:
        sid, sent = self._session_id, effect.params
        if effect.method == ClientCapability.TERMINAL_CREATE:
            started = await client.create_terminal(
                sid,
                sent["command"],
                args=list(sent.get("args") or ()),
                cwd=sent["cwd"],
                output_byte_limit=sent.get("outputByteLimit"),
                arbora={"digest": effect.digest},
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


_SEARCHES = frozenset({ClientCapability.SEARCH_FILES})
_TERMINAL_STEPS = frozenset(
    {
        ClientCapability.TERMINAL_OUTPUT,
        ClientCapability.TERMINAL_WAIT_FOR_EXIT,
        ClientCapability.TERMINAL_KILL,
        ClientCapability.TERMINAL_RELEASE,
    }
)
#: A command has ended when one of these was answered.
_COMMAND_ENDS = frozenset(
    {ClientCapability.TERMINAL_WAIT_FOR_EXIT, ClientCapability.TERMINAL_KILL}
)
#: After these nobody knows whether the client did the step.
_END_UNKNOWN = frozenset({"client_disconnected", "outcome_unknown", "invalid_response"})
_EXTENSIONS = frozenset({ClientCapability.LIST_FILES, ClientCapability.SEARCH_FILES})


def _is_plain_read(effect: Effect) -> bool:
    """A read that needs no yes; one of a file with secrets needs its own."""
    return effect.method in READS and not effect.dangers


def _json(answer: Any) -> str:
    if answer is None:
        return ""
    return json.dumps(answer.model_dump(by_alias=True, exclude_none=True, mode="json"))
