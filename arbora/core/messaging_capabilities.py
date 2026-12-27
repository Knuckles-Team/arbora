"""Messaging Platform Capability Matrix (CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction).

Declares what the adapter of each messaging platform does, allowing the
agent to dynamically adapt its behavior based on the channel context.

This is the Python equivalent of OpenClaw's ``ChannelCapabilities`` system
from ``src/channels/plugins/types.core.ts``.

CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction — Native Messaging Backend Abstraction

Usage::

    from arbora.core.messaging_capabilities import CAPABILITY_MATRIX

    caps = CAPABILITY_MATRIX["discord"]
    if caps.threads:
        await backend.create_thread(channel_id, msg_id, "Discussion")
    if caps.reactions:
        await backend.send_reaction(channel_id, msg_id, "👍")
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class MessagingCapabilities:
    """Declares the feature set supported by a messaging platform.

    CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction

    Attributes:
        send_text: Can send plain text messages.
        send_media: Can send images, videos, files natively.
        receive_files: Hands the files of an incoming message to the agent.
        threads: Can open a thread below a message.
        reactions: Supports emoji reactions on messages.
        typing_indicator: Can show "user is typing..." status.
        rich_formatting: Supports rich text (embeds, blocks, cards, HTML).
        inbound_listen: Can receive inbound messages in real-time.
        user_directory: Can list users / members of a channel.
        slash_commands: Supports bot slash commands.
        voice_call: Supports voice/video calling.
        webhooks: Supports webhook-based event delivery.
        edit_messages: Can edit previously sent messages.
        mentions: Supports @mentions for users/roles/channels.
        max_message_length: Maximum characters per message (0 = unlimited).
    """

    send_text: bool = True
    send_media: bool = False
    receive_files: bool = False
    threads: bool = False
    reactions: bool = False
    typing_indicator: bool = False
    rich_formatting: bool = False
    inbound_listen: bool = False
    user_directory: bool = False
    slash_commands: bool = False
    voice_call: bool = False
    webhooks: bool = False
    edit_messages: bool = False
    mentions: bool = False
    max_message_length: int = 0


# ── Capability Matrix for All 17 Platforms ───────────────────────────
# CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction
#
# Each entry maps a PlatformId string to its MessagingCapabilities.
# An entry says what the adapter of arbora does, not what the platform could do. A test
# compares each entry with the methods of its adapter (ARBORA-MESSAGING-R800.9).

CAPABILITY_MATRIX: Mapping[str, MessagingCapabilities] = MappingProxyType(
    {
        "discord": MessagingCapabilities(
            send_text=True,
            threads=True,
            reactions=True,
            typing_indicator=True,
            rich_formatting=True,  # Embeds
            receive_files=True,
            inbound_listen=True,  # Gateway WebSocket
            user_directory=True,
            webhooks=True,
            mentions=True,
            max_message_length=2000,
        ),
        "slack": MessagingCapabilities(
            send_text=True,
            threads=True,
            reactions=True,
            typing_indicator=True,
            rich_formatting=True,  # Blocks / Block Kit
            receive_files=True,
            inbound_listen=True,  # Socket Mode / Events API
            webhooks=True,
            mentions=True,
            max_message_length=40000,
        ),
        "telegram": MessagingCapabilities(
            send_text=True,
            send_media=True,
            reactions=True,
            typing_indicator=True,
            rich_formatting=True,  # HTML / Markdown
            receive_files=True,
            inbound_listen=True,  # Polling or Webhooks
            slash_commands=True,  # Bot commands
            webhooks=True,
            edit_messages=True,
            mentions=True,
            max_message_length=4096,
        ),
        "whatsapp": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,  # WebSocket (neonize) / Webhooks (Business)
            webhooks=True,  # Business API
            mentions=True,
            max_message_length=65536,
        ),
        "teams": MessagingCapabilities(
            send_text=True,
            threads=True,
            typing_indicator=True,
            rich_formatting=True,  # Adaptive Cards
            inbound_listen=True,  # Bot Framework webhook
            webhooks=True,
            mentions=True,
            max_message_length=28000,
        ),
        "googlechat": MessagingCapabilities(
            send_text=True,
            threads=True,
            rich_formatting=True,  # Cards
            inbound_listen=True,  # Pub/Sub or webhook
            webhooks=True,
            mentions=True,
            max_message_length=4096,
        ),
        "googlemeet": MessagingCapabilities(
            send_text=False,  # Meet is voice/video, not text
            inbound_listen=True,  # Meeting events
            voice_call=True,
            webhooks=True,  # Calendar event hooks
            max_message_length=0,
        ),
        "mattermost": MessagingCapabilities(
            send_text=True,
            threads=True,
            reactions=True,
            rich_formatting=True,  # Markdown + attachments
            receive_files=True,
            inbound_listen=True,  # WebSocket
            webhooks=True,
            edit_messages=True,
            mentions=True,
            max_message_length=16383,
        ),
        "matrix": MessagingCapabilities(
            send_text=True,
            reactions=True,
            rich_formatting=True,  # HTML
            inbound_listen=True,  # Sync API
            mentions=True,
            max_message_length=65536,
        ),
        "irc": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,  # TCP socket
            mentions=True,  # Nick highlighting
            max_message_length=512,
        ),
        "signal": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,  # signal-cli / semaphore-bot
            mentions=True,
            max_message_length=65536,
        ),
        "imessage": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,  # AppleScript polling
            max_message_length=20000,
        ),
        "line": MessagingCapabilities(
            send_text=True,
            rich_formatting=True,  # Flex Messages
            inbound_listen=True,  # Webhook
            webhooks=True,
            mentions=True,
            max_message_length=5000,
        ),
        "twitch": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,  # IRC / EventSub
            webhooks=True,  # EventSub
            mentions=True,
            max_message_length=500,
        ),
        "synology": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,  # Incoming webhook
            webhooks=True,
            max_message_length=4096,
        ),
        "voicecall": MessagingCapabilities(
            send_text=True,  # SMS/text via Twilio
            inbound_listen=True,  # Webhook for inbound calls/SMS
            voice_call=True,
            webhooks=True,
            max_message_length=1600,  # SMS limit
        ),
        "nextcloud": MessagingCapabilities(
            send_text=True,
            reactions=True,
            rich_formatting=True,  # Markdown
            inbound_listen=True,  # Long-polling / SSE
            mentions=True,
            max_message_length=32000,
        ),
        "bluebubbles": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            webhooks=True,
            max_message_length=20000,
        ),
        "buzz": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=8000,
        ),
        "dingtalk": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=20000,
        ),
        "feishu": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            webhooks=True,
            max_message_length=150000,
        ),
        "nostr": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=8000,
        ),
        "ntfy": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=4096,
        ),
        "photon": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=20000,
        ),
        "qqbot": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=2000,
        ),
        "raft": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=32000,
        ),
        "reef": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=16000,
        ),
        "simplex": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=15000,
        ),
        "sms": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            webhooks=True,
            max_message_length=1600,
        ),
        "tlon": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=8000,
        ),
        "webhook": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            webhooks=True,
            max_message_length=0,
        ),
        "wecom": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            webhooks=True,
            max_message_length=2048,
        ),
        "weixin": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=4096,
        ),
        "x": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=280,
        ),
        "yuanbao": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=4096,
        ),
        "zalo": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            webhooks=True,
            max_message_length=2000,
        ),
        "zalouser": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=2000,
        ),
        "email": MessagingCapabilities(
            send_text=True,
            inbound_listen=True,
            max_message_length=0,
        ),
    }
)


def get_capabilities(platform_id: str) -> MessagingCapabilities:
    """Get capabilities for a specific platform.

    CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction

    Args:
        platform_id: Platform identifier (e.g., ``"discord"``).

    Returns:
        ``MessagingCapabilities`` for the platform.

    Raises:
        KeyError: If the platform is not in the capability matrix.
    """
    if platform_id not in CAPABILITY_MATRIX:
        raise KeyError(
            f"Unknown platform '{platform_id}'. "
            f"Known platforms: {', '.join(sorted(CAPABILITY_MATRIX))}"
        )
    return CAPABILITY_MATRIX[platform_id]
