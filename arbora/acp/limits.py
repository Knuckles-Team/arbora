"""The limits of coding sessions, all of them settings (ARBORA-ACP-R001.10.4).

The values hold for a working day. Whatever a limit cuts or ends says the name of its
setting, so a person can change it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from datetime import timedelta
from typing import Any

from arbora.core.environment import read_env

from .session_policy import AcpSessionPolicy

__all__ = ["PREFIX", "QUESTION_ROOM", "AcpLimits", "show_thinking"]

PREFIX = "ACP_"
#: What a frame needs beside the question that it carries.
QUESTION_ROOM = 65536


@dataclass(frozen=True)
class AcpLimits:
    """One field for each setting: ``prompt_bytes`` is ``ACP_PROMPT_BYTES``."""

    session_idle_seconds: float
    session_seconds: float
    sessions: int
    prompt_bytes: int
    turn_bytes: int
    frame_bytes: int
    messages: int
    request_bytes: int
    output_bytes: int
    timeout_seconds: float
    command_seconds: float
    run_seconds: float
    run_requests: int
    notes_bytes: int
    history_turns: int
    history_bytes: int
    connections: int
    person_connections: int
    queued_frames: int
    queued_bytes: int
    person_check_seconds: float

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{self.setting(field.name)} must be above zero")

    @staticmethod
    def setting(name: str) -> str:
        return f"{PREFIX}{name}".upper()

    @classmethod
    def from_config(cls) -> AcpLimits:
        """What the configuration says; each setting declares its default."""
        return cls(
            session_idle_seconds=read_env("ACP_SESSION_IDLE_SECONDS"),
            session_seconds=read_env("ACP_SESSION_SECONDS"),
            sessions=read_env("ACP_SESSIONS"),
            prompt_bytes=read_env("ACP_PROMPT_BYTES"),
            turn_bytes=read_env("ACP_TURN_BYTES"),
            frame_bytes=read_env("ACP_FRAME_BYTES"),
            messages=read_env("ACP_MESSAGES"),
            request_bytes=read_env("ACP_REQUEST_BYTES"),
            output_bytes=read_env("ACP_OUTPUT_BYTES"),
            timeout_seconds=read_env("ACP_TIMEOUT_SECONDS"),
            command_seconds=read_env("ACP_COMMAND_SECONDS"),
            run_seconds=read_env("ACP_RUN_SECONDS"),
            run_requests=read_env("ACP_RUN_REQUESTS"),
            notes_bytes=read_env("ACP_NOTES_BYTES"),
            history_turns=read_env("ACP_HISTORY_TURNS"),
            history_bytes=read_env("ACP_HISTORY_BYTES"),
            connections=read_env("ACP_CONNECTIONS"),
            person_connections=read_env("ACP_PERSON_CONNECTIONS"),
            queued_frames=read_env("ACP_QUEUED_FRAMES"),
            queued_bytes=read_env("ACP_QUEUED_BYTES"),
            person_check_seconds=read_env("ACP_PERSON_CHECK_SECONDS"),
        )

    @property
    def policy(self) -> AcpSessionPolicy:
        return AcpSessionPolicy(
            timedelta(seconds=self.session_idle_seconds),
            timedelta(seconds=self.session_seconds),
        )

    @property
    def tools(self) -> Any:
        """The limits of one step of a client tool, as the harness takes them."""
        from meristem.graph.state import ClientToolLimits

        return ClientToolLimits(
            request_bytes=self.request_bytes,
            output_bytes=self.output_bytes,
            timeout_seconds=self.timeout_seconds,
            command_seconds=self.command_seconds,
            setting_prefix=PREFIX,
        )


def show_thinking() -> bool:
    """Whether the person who started a run sees the thinking of its model."""
    return bool(read_env("ACP_SHOW_THINKING"))


def folder_only() -> bool:
    """Whether every coding session here has the tools of its folder only."""
    return bool(read_env("ACP_FOLDER_ONLY"))
