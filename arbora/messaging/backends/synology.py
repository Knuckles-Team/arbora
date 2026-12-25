"""Synology Chat Backend (CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction). Webhook-based via httpx.

Install: ``pip install arbora[messaging-synology]``
CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction — Native Messaging Backend Abstraction
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from arbora.core.environment import read_env
from arbora.core.messaging_capabilities import CAPABILITY_MATRIX, MessagingCapabilities
from arbora.messaging.base import MessagingBackend
from arbora.messaging.models import (
    InboundEvent,
    MessagingConfig,
    PlatformId,
    SendResult,
)
from arbora.messaging.transport import channel_http_client, resolve_secret
from arbora.security.named_secrets import OPERATOR

logger = logging.getLogger(__name__)


def _configured_webhook(config: MessagingConfig) -> str:
    """Resolve the webhook from an injected profile or a secret reference."""
    if config.webhook_url:
        return str(config.webhook_url)
    reference = str(read_env("SYNOLOGY_CHAT_WEBHOOK_URL_REF") or "").strip()
    if not reference:
        return ""
    return resolve_secret(reference, by=OPERATOR)


class SynologyChatBackend(MessagingBackend):
    """Synology Chat backend via incoming/outgoing webhooks. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction"""

    def __init__(self, config: MessagingConfig | None = None) -> None:
        super().__init__(config)
        self._client: Any = None
        self._event_queue: asyncio.Queue[InboundEvent] = asyncio.Queue()

    @property
    def id(self) -> str:
        return "synology"

    @property
    def capabilities(self) -> MessagingCapabilities:
        return CAPABILITY_MATRIX["synology"]

    async def connect(self) -> None:
        """Connect to Synology Chat webhook. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction"""
        webhook_url = _configured_webhook(self.config)
        if not webhook_url:
            raise ValueError("Configure a Synology webhook reference.")
        self._client = channel_http_client(
            "synology-chat",
        )
        self._connected = True
        logger.info(
            "[CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction] Synology Chat backend connected."
        )

    async def disconnect(self) -> None:
        if self._client:
            await self._client.aclose()
        await super().disconnect()

    async def send_message(
        self,
        channel_id: str,
        text: str,
        *,
        thread_id: str = "",
        reply_to_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        try:
            webhook = _configured_webhook(self.config)
            payload = f'payload={{"text": "{text}"}}'
            resp = await self._client.post(
                webhook,
                content=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            return SendResult(
                success=resp.status_code == 200,
                platform=PlatformId.SYNOLOGY,
                channel_id=channel_id,
            )
        except Exception as e:
            logger.warning("send message failed", exc_info=True)
            return SendResult(
                success=False,
                platform=PlatformId.SYNOLOGY,
                error=type(e).__name__,
            )

    async def listen(self) -> AsyncIterator[InboundEvent]:
        while self._connected:
            try:
                event = await asyncio.wait_for(self._event_queue.get(), timeout=1.0)
                yield event
            except TimeoutError:
                continue
