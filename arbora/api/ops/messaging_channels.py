"""Channels an operator configured, and a message to one of them (ARBORA-MESSAGING-R010).

``messaging.channels.list`` names the configured channels. ``messaging.send`` sends to one
of them through the present messaging service. A message cannot be taken back, so the
operation is destructive: a person approves each one, also when a plan, a schedule or an
agent asks for it.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Mapping
from typing import Any

from pydantic import Field, ValidationInfo, model_validator
from pydantic_core import PydanticCustomError

from arbora.api.ops import messaging
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.registry import Effect, OpSpec, Verb
from arbora.api.registry.spec import CALLED
from arbora.core.environment import read_env

NOT_CONFIGURED = "CHANNEL_NOT_CONFIGURED"
_TEXT = 4_000


def configured_channels() -> tuple[tuple[str, str], ...]:
    """``(platform, channel)`` of the default channel and of ``MESSAGING_CHANNELS``."""
    named = [
        part.strip().partition(":")
        for part in str(read_env("MESSAGING_CHANNELS") or "").split(",")
    ]
    default = (
        str(read_env("MESSAGING_DEFAULT_PLATFORM") or ""),
        str(read_env("MESSAGING_DEFAULT_CHANNEL") or ""),
    )
    pairs = [default, *((platform, channel) for platform, _, channel in named)]
    return tuple(dict.fromkeys(pair for pair in pairs if all(pair)))


class ChannelListParams(Params):
    #: The user of a platform whose last channel is marked; empty for the operator.
    user_id: str = Field(default="", max_length=256)


class ChannelState(Params):
    platform: str
    channel_id: str
    default: bool
    last_active: bool
    connected: bool


class ChannelList(Params):
    channels: list[ChannelState]


class MessageSendParams(Params):
    platform: str = Field(min_length=1, max_length=64)
    channel_id: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=_TEXT)

    @model_validator(mode="after")
    def _configured(self, info: ValidationInfo) -> MessageSendParams:
        """Refuse another channel before anyone is asked to approve the message.

        Only a call is checked: an example of the operation names no real channel.
        """
        pair = (self.platform, self.channel_id)
        if info.context == CALLED and pair not in configured_channels():
            raise PydanticCustomError(
                NOT_CONFIGURED, "the operator has not configured this channel"
            )
        return self


async def handle_channels_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The configured channels with their platform's state; it opens no connection."""
    del op
    from arbora.messaging.service import MessagingService

    service = MessagingService.instance()
    with messaging.caller_session(context):
        connected = set(service.backend_status()["connected"])
        last = await asyncio.to_thread(
            functools.partial(service.resolve_channel, params.get("user_id") or None)
        )
    channels = configured_channels()
    default = str(read_env("MESSAGING_DEFAULT_CHANNEL") or "")
    return ChannelList(
        channels=[
            ChannelState(
                platform=platform,
                channel_id=channel,
                default=index == 0 and channel == default,
                last_active=(platform, channel) == tuple(last),
                connected=platform in connected,
            )
            for index, (platform, channel) in enumerate(channels)
        ]
    ).model_dump()


async def handle_message_send(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Send one approved message to one configured channel."""
    del op
    platform, channel = str(params["platform"]), str(params["channel_id"])
    if (platform, channel) not in configured_channels():
        raise messaging.refused("INVALID_ARGUMENT", NOT_CONFIGURED)
    return await messaging.deliver(
        context,
        platform,
        channel,
        str(params["text"]),
        source="messaging.send",
        reason="an approved message",
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="messaging.channels.list",
            verb=Verb.ASK,
            summary="List the messaging channels that the operator configured",
            examples=("which channels can I send a message to",),
            params=ChannelListParams,
            result=ChannelList,
            handler="arbora.api.ops.messaging_channels.handle_channels_list",
            scope="kg:read",
        ),
        build_write_op(
            op_id="messaging.send",
            effect=Effect.DESTRUCTIVE,
            summary="Send a message to a configured channel after a person approves it",
            examples=("send this message to the team channel",),
            params=MessageSendParams,
            result=messaging.MessagingAlertResult,
            handler="arbora.api.ops.messaging_channels.handle_message_send",
            scope="kg:write",
        ),
    )


specs = operations
