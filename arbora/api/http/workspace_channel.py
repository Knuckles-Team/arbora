"""``GET /api/v1/workspaces/{id}/channel/{kind}``: the workspace channel endpoint (ARBORA-OPS-R946.2).

The route holds no admission rule of its own. ``workspace.channel.open`` is the admission,
through the one invoke chokepoint; it parked the host channel behind a one-use ticket. The
WebSocket upgrade presents the ticket as the subprotocol ``arbora.channel.<channel_id>``, never
in the URL and never with a credential, and redeems it through the broker's state machine.
The route relays bounded frames, closes the channel within 5 s of a revocation, and logs
only the kind, the sequence number, the size and a 4-byte hash prefix of the ticket.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from types import MappingProxyType
from typing import Any

from fastapi import FastAPI, WebSocket

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_channels import (
    QUEUE_FRAMES,
    REVOCATION_POLL_S,
    SUBPROTOCOL_PREFIX,
    ChannelBroker,
    TicketEvent,
    default_broker,
    id_hash,
)

logger = logging.getLogger(__name__)

#: WebSocket close codes: refusals are 4xxx, a frame over the limit is 1009.
CLOSE_REFUSED = MappingProxyType(
    {
        "CHANNEL_STATE_ILLEGAL": 4409,
        "CHANNEL_MESSAGE_TOO_LARGE": 1009,
        "CHANNEL_BACKPRESSURE": 4429,
        "REVOKED": 4401,
    }
)


def _ticket(websocket: WebSocket) -> str | None:
    for protocol in websocket.scope.get("subprotocols") or ():
        if protocol.startswith(SUBPROTOCOL_PREFIX) and len(protocol) > len(
            SUBPROTOCOL_PREFIX
        ):
            return protocol[len(SUBPROTOCOL_PREFIX) :]
    return None


def _code(error: OperationRefused) -> str:
    return str(error.code)


async def _close(websocket: WebSocket, code: str) -> None:
    try:
        await websocket.close(code=CLOSE_REFUSED.get(code, 4400), reason=code)
    except RuntimeError:  # already closed by the peer
        pass


def mount_workspace_channel_route(
    app: FastAPI, *, broker: ChannelBroker | None = None
) -> None:
    """Add the channel route to ``app``; ``broker`` defaults to the process broker."""

    async def workspace_channel(
        websocket: WebSocket, workspace_id: str, kind: str
    ) -> None:
        active = broker or default_broker()
        channel_id = _ticket(websocket)
        if channel_id is None:
            await _close(websocket, "CHANNEL_STATE_ILLEGAL")
            return
        try:
            ticket, opened = await active.redeem(
                channel_id, workspace_id=workspace_id, kind=kind
            )
        except OperationRefused as refused:
            await _close(websocket, refused.code)
            return
        await websocket.accept(subprotocol=f"{SUBPROTOCOL_PREFIX}{channel_id}")
        outcome = "CLOSED"
        try:
            outcome = await _relay(websocket, active, ticket, opened)
        finally:
            await active.close(
                channel_id,
                TicketEvent.REVOKE if outcome == "REVOKED" else TicketEvent.CLOSE,
            )
        await _close(websocket, outcome)

    workspace_channel.__name__ = "http_workspace_channel"
    app.add_api_websocket_route(
        "/workspaces/{workspace_id}/channel/{kind}", workspace_channel
    )


async def _relay(
    websocket: WebSocket, broker: ChannelBroker, ticket: Any, opened: Any
) -> str:
    """Relay frames both ways until the peer leaves, a bound breaks or a grant is revoked."""
    channel = opened.channel
    queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=QUEUE_FRAMES)
    tag = id_hash(ticket.channel_id)

    async def upstream() -> str:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return "CLOSED"
            payload = message.get("text")
            if payload is None:
                payload = message.get("bytes")
            try:
                seq = await channel.send(payload)
            except OperationRefused as error:
                return _code(error)
            logger.debug("channel kind=%s id=%s out seq=%d", ticket.kind, tag, seq)

    async def downstream() -> str:
        while True:
            try:
                frame = await channel.receive()
            except OperationRefused as error:
                return _code(error)
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                return "CHANNEL_BACKPRESSURE"

    async def writer() -> str:
        while True:
            frame = await queue.get()
            body = frame.payload
            if isinstance(body, (bytes, bytearray)):
                data = {
                    "seq": frame.seq,
                    "payload_base64": base64.b64encode(bytes(body)).decode(),
                }
            else:
                data = {"seq": frame.seq, "payload": body}
            await websocket.send_json(data)
            logger.debug("channel kind=%s id=%s in seq=%d", ticket.kind, tag, frame.seq)

    async def revocation() -> str:
        while True:
            await asyncio.sleep(REVOCATION_POLL_S)
            if await broker.revocation(ticket) is not None:
                return "REVOKED"

    tasks = [
        asyncio.ensure_future(job())
        for job in (upstream, downstream, writer, revocation)
    ]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        return next(iter(done)).result() or "CLOSED"
    except OperationRefused as error:
        return _code(error)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
