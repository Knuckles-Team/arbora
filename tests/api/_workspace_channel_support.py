"""A fake channel relay for the workspace channel tests (ARBORA-OPS-R946.2)."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_channels import KIND_SCOPES, RelayOpened


@dataclass
class Frame:
    seq: int
    payload: Any
    heartbeat: bool = False


class FakeChannel:
    def __init__(self, session_id: str = "sess-1", *, limit: int = 1 << 20) -> None:
        self.session_id = session_id
        self.last_received = 0
        self.sent: list[Any] = []
        self.inbox: deque[Frame] = deque()
        self.closed = False
        self.limit = limit

    async def send(self, payload: Any) -> int:
        if len(payload) > self.limit:
            raise OperationRefused("CHANNEL_MESSAGE_TOO_LARGE")
        self.sent.append(payload)
        return len(self.sent)

    async def receive(self) -> Frame:
        while not self.inbox:
            if self.closed:
                raise OperationRefused("CHANNEL_STATE_ILLEGAL")
            await asyncio.sleep(0.005)
        frame = self.inbox.popleft()
        self.last_received = frame.seq
        return frame

    async def close(self) -> None:
        self.closed = True


class FakeRelay:
    def __init__(self, *, scope: str | None = None, fail: str | None = None) -> None:
        self.scope, self.fail = scope, fail
        self.opened: list[FakeChannel] = []
        self.calls: list[dict[str, Any]] = []

    async def open(
        self, *, kind: str, principal: str, tenant: str, params: Any, resume: Any
    ) -> RelayOpened:
        self.calls.append(
            {
                "kind": kind,
                "principal": principal,
                "tenant": tenant,
                "params": dict(params),
                "resume": resume,
            }
        )
        if self.fail:
            raise OperationRefused(self.fail)
        channel = FakeChannel(resume[0] if resume else f"sess-{len(self.opened) + 1}")
        if resume:
            channel.last_received = resume[1]
        self.opened.append(channel)
        return RelayOpened(
            channel=channel,
            required_scope=self.scope or KIND_SCOPES[kind],
            secret_bearing=True,
            max_message_bytes=1 << 20,
            replay_bytes=1 << 20,
            resume_window_ms=60000,
        )
