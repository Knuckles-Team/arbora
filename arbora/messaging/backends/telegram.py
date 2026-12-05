"""Telegram Messaging Backend (CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction).

Implements ``MessagingBackend`` for Telegram directly on the Telegram Bot HTTP API
with ``httpx`` (ARBORA-MESSAGING-R800.7), the way the other channel adapters talk to
their platform. It supports forum topics (threads), reactions, media sends, edits and
bidirectional messaging via ``getUpdates`` long-polling or a secret-validated webhook.

Install::

    pip install arbora[messaging-telegram]

Configuration::

    TELEGRAM_BOT_TOKEN=<your-bot-token>

CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction — Native Messaging Backend Abstraction
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
from collections.abc import AsyncIterator, Mapping
from typing import Any

import httpx

from arbora.core.environment import read_env
from arbora.core.messaging_capabilities import CAPABILITY_MATRIX, MessagingCapabilities
from arbora.messaging.base import MessagingBackend
from arbora.messaging.models import (
    EventType,
    InboundEvent,
    MediaAttachment,
    MediaType,
    Message,
    MessageDirection,
    MessagingConfig,
    PlatformId,
    SendResult,
)

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "https://api.telegram.org/bot"
POLL_TIMEOUT_S = 30
REQUEST_TIMEOUT_S = 30.0
POLL_RETRY_S = 1.0
WEBHOOK_BODY_LIMIT = 1_048_576
WEBHOOK_AUTH_HEADER = "x-telegram-bot-api-secret-token"


class TelegramApiError(RuntimeError):
    """The Bot API refused a call, or the call never reached it."""

    def __init__(self, description: str, code: int = 0) -> None:
        super().__init__(description)
        self.code = code


class TelegramConflict(TelegramApiError):
    """HTTP 409: another ``getUpdates`` poller is active for this bot."""


def _text(source: Mapping[str, Any], key: str) -> str:
    """The string at ``key``, or an empty string when absent or null."""
    return str(source.get(key) or "")


def _number(source: Mapping[str, Any], key: str) -> int:
    """The integer at ``key``, or ``0`` when absent or null."""
    return int(source.get(key) or 0)


def _full_name(user: Mapping[str, Any]) -> str:
    return " ".join(
        part for part in (user.get("first_name"), user.get("last_name")) if part
    )


def _render_telegram_text(
    text: str, metadata: dict[str, Any] | None
) -> tuple[str, str]:
    """Markdown -> Telegram's HTML subset, unless the caller opts out.

    The universal agent replies in Markdown; Telegram renders only a small HTML
    subset, so by default we convert Markdown -> that subset and send with
    ``parse_mode=HTML`` — otherwise ``**bold**`` / ``## heading`` / `` `code` ``
    arrive as raw markers (the "markdown didn't render" bug). A caller may pass
    ``metadata={"preformatted": True}`` or a different ``parse_mode`` to send
    the text as-is.
    """
    parse_mode = (metadata or {}).get("parse_mode", "HTML")
    if parse_mode == "HTML" and not (metadata or {}).get("preformatted"):
        from arbora.messaging.render import markdown_to_telegram_html

        return markdown_to_telegram_html(text), parse_mode
    return text, parse_mode


def _telegram_inbound_event(
    msg: Mapping[str, Any], attachments: list[MediaAttachment]
) -> InboundEvent:
    """Normalize a Bot API ``Message`` object into the shared InboundEvent shape."""
    user = msg.get("from") or {}
    user_id = _text(user, "id")
    user_name = _full_name(user)
    content = _text(msg, "text") or _text(msg, "caption")
    chat = msg.get("chat") or {}
    chat_id = _text(chat, "id")
    return InboundEvent(
        event_type=EventType.MESSAGE,
        platform=PlatformId.TELEGRAM,
        channel_id=chat_id,
        thread_id=_text(msg, "message_thread_id"),
        user_id=user_id,
        user_name=user_name,
        content=content,
        message=Message(
            id=_text(msg, "message_id"),
            content=content,
            channel_id=chat_id,
            author_id=user_id,
            author_name=user_name,
            platform=PlatformId.TELEGRAM,
            direction=MessageDirection.INBOUND,
            attachments=attachments,
        ),
        raw={"chat_type": _text(chat, "type")},
    )


def _unwrap(method: str, response: httpx.Response) -> Any:
    """The ``result`` of an ``ok`` Bot API answer; a refusal raises its error."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, Mapping):
        body = {}
    if body.get("ok") is True:
        return body.get("result")
    code = _number(body, "error_code") or response.status_code
    description = _text(body, "description") or f"HTTP {response.status_code}"
    error = TelegramConflict if code == 409 else TelegramApiError
    raise error(f"{method}: {description}", code)


class TelegramBackend(MessagingBackend):
    """Telegram messaging backend on the Bot HTTP API. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction"""

    def __init__(self, config: MessagingConfig | None = None) -> None:
        super().__init__(config)
        self._http: httpx.AsyncClient | None = None
        self._event_queue: asyncio.Queue[InboundEvent] = asyncio.Queue()
        self._polling = False
        self._offset = 0
        self._intake_task: asyncio.Task[None] | None = None
        self._webhook_server: asyncio.AbstractServer | None = None
        self._webhook_secret: str | None = None

    @property
    def id(self) -> str:
        return "telegram"

    @property
    def capabilities(self) -> MessagingCapabilities:
        return CAPABILITY_MATRIX["telegram"]

    # ── Bot API transport ───────────────────────────────────────────

    def _api_base(self) -> str:
        # A self-hosted Bot API server (or a test double) replaces the public one.
        base = str(read_env("TELEGRAM_API_BASE_URL") or "").strip()
        return base or DEFAULT_API_BASE

    async def _call(
        self,
        method: str,
        payload: Mapping[str, Any] | None = None,
        *,
        timeout: float = REQUEST_TIMEOUT_S,
    ) -> Any:
        """POST one Bot API method and return its ``result``.

        A refusal raises :class:`TelegramApiError` (:class:`TelegramConflict` for 409).
        The error text never carries the request URL, which holds the bot token.
        """
        if self._http is None:
            raise TelegramApiError("Telegram backend is not connected")
        url = f"{self._api_base()}{self.config.token}/{method}"
        try:
            response = await self._http.post(
                url, json=dict(payload or {}), timeout=timeout
            )
        except httpx.HTTPError as exc:
            raise TelegramApiError(f"{method}: {type(exc).__name__}") from None
        return _unwrap(method, response)

    async def connect(self) -> None:
        """Connect to the Telegram Bot API — send-ready, no poller. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction

        Polling for inbound updates is started lazily by :meth:`listen` (the inbound
        stream), NOT here, so a send-only consumer (e.g. the ``graph_reach`` MCP tool
        in a client process) never starts a second ``getUpdates`` poller that would
        409-conflict with the daemon's inbound listener.
        """
        if not self.config.token:
            raise ValueError("Set TELEGRAM_BOT_TOKEN or MESSAGING_TELEGRAM_TOKEN.")
        from arbora.messaging.transport import channel_http_client

        self._http = channel_http_client("telegram", timeout=REQUEST_TIMEOUT_S)
        self._connected = True
        logger.info(
            "[CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction] Telegram backend connected (send-ready)."
        )

    async def disconnect(self) -> None:
        """Disconnect from Telegram. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction"""
        await self._stop_polling_quietly()
        server, self._webhook_server = self._webhook_server, None
        if server is not None:
            server.close()
            await server.wait_closed()
        http, self._http = self._http, None
        if http is not None:
            await http.aclose()
        await super().disconnect()

    async def _stop_polling_quietly(self) -> None:
        """Best-effort stop of the poll task so a failed or retried intake never
        leaks a half-open ``getUpdates`` poller (which would itself 409 the next attempt).

        CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction — safe to call whether or
        not the poller started; always clears ``_polling``.
        """
        self._polling = False
        task, self._intake_task = self._intake_task, None
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    # ── outbound ────────────────────────────────────────────────────

    async def send_message(
        self,
        channel_id: str,
        text: str,
        *,
        thread_id: str = "",
        reply_to_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        """Send a Telegram message. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction

        The universal agent replies in Markdown; Telegram renders only a small HTML subset, so
        by default we convert Markdown → that subset and send with ``parse_mode=HTML`` —
        otherwise ``**bold**`` / ``## heading`` / `` `code` `` arrive as raw markers (the
        "markdown didn't render" bug). A caller may pass ``metadata={"preformatted": True}`` or a
        different ``parse_mode`` to send the text as-is. If Telegram rejects the formatted HTML,
        we retry once as plain text so a render edge-case never drops the reply.
        """
        base: dict[str, Any] = {"chat_id": int(channel_id)}
        if thread_id:
            base["message_thread_id"] = int(thread_id)
        if reply_to_id:
            base["reply_parameters"] = {"message_id": int(reply_to_id)}

        send_text, parse_mode = _render_telegram_text(text, metadata)

        try:
            msg = await self._call(
                "sendMessage", {"text": send_text, "parse_mode": parse_mode, **base}
            )
            return self._sent(msg, channel_id)
        except Exception as e:
            # A formatting parse error must never lose the message — resend as plain text.
            logger.warning(
                "[CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction] Telegram %s send failed (%s); retrying as plain text.",
                parse_mode,
                e,
                exc_info=True,
            )
            try:
                msg = await self._call("sendMessage", {"text": text, **base})
                return self._sent(msg, channel_id)
            except Exception as e2:
                logger.error(
                    "[CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction] Telegram send failed: %s",
                    e2,
                    exc_info=True,
                )
                return SendResult(
                    success=False, platform=PlatformId.TELEGRAM, error=str(e2)
                )

    @staticmethod
    def _sent(msg: Any, channel_id: str, fallback_id: str = "") -> SendResult:
        message_id = (
            msg.get("message_id", fallback_id)
            if isinstance(msg, Mapping)
            else fallback_id
        )
        return SendResult(
            success=True,
            message_id=str(message_id),
            platform=PlatformId.TELEGRAM,
            channel_id=channel_id,
        )

    async def edit_message(
        self,
        channel_id: str,
        message_id: str,
        text: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        """Edit a Telegram message in place via ``editMessageText``. CONCEPT:MERISTEM-ORCH.execution.messaging-orchestration-transparency

        Mirrors :meth:`send_message`'s Markdown→HTML rendering and its plain-text retry, so a
        live-updating status message renders the same way a fresh reply would. A failed edit
        NEVER raises — it returns an unsuccessful ``SendResult`` so the caller can fall back to
        sending the final reply as a new message.
        """
        send_text, parse_mode = _render_telegram_text(text, metadata)

        base: dict[str, Any] = {
            "chat_id": int(channel_id),
            "message_id": int(message_id),
        }
        try:
            msg = await self._call(
                "editMessageText", {"text": send_text, "parse_mode": parse_mode, **base}
            )
            return self._sent(msg, channel_id, message_id)
        except Exception as e:
            # A formatting parse error must never lose the update — retry once as plain text.
            logger.warning(
                "[CONCEPT:MERISTEM-ORCH.execution.messaging-orchestration-transparency] Telegram %s edit failed (%s); retrying as plain text.",
                parse_mode,
                e,
                exc_info=True,
            )
            try:
                msg = await self._call("editMessageText", {"text": text, **base})
                return self._sent(msg, channel_id, message_id)
            except Exception as e2:  # plain-text retry failure correctly surfaced via SendResult(success=False)
                logger.debug(
                    "[CONCEPT:MERISTEM-ORCH.execution.messaging-orchestration-transparency] Telegram edit failed: %s",
                    e2,
                    exc_info=True,
                )
                return SendResult(
                    success=False, platform=PlatformId.TELEGRAM, error=str(e2)
                )

    async def send_media(
        self,
        channel_id: str,
        attachment: MediaAttachment,
        *,
        caption: str = "",
        thread_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        """Send media to Telegram. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction"""
        try:
            payload: dict[str, Any] = {"chat_id": int(channel_id)}
            if caption:
                payload["caption"] = caption
            if thread_id:
                payload["message_thread_id"] = int(thread_id)

            if attachment.media_type == MediaType.IMAGE:
                method, field = "sendPhoto", "photo"
            elif attachment.media_type in (MediaType.VIDEO, MediaType.GIF):
                method, field = "sendVideo", "video"
            elif attachment.media_type in (MediaType.AUDIO, MediaType.VOICE_NOTE):
                method, field = "sendAudio", "audio"
            else:
                method, field = "sendDocument", "document"
            payload[field] = attachment.url
            return self._sent(await self._call(method, payload), channel_id)
        except Exception as e:
            logger.warning("send media failed", exc_info=True)
            return SendResult(success=False, platform=PlatformId.TELEGRAM, error=str(e))

    async def send_typing(self, channel_id: str) -> None:
        """Send typing action. CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction"""
        await self._call(
            "sendChatAction", {"chat_id": int(channel_id), "action": "typing"}
        )

    async def send_reaction(self, channel_id: str, message_id: str, emoji: str) -> None:
        """React to a message with an emoji (CONCEPT:MERISTEM-ECO.messaging.messaging-renderer-core-reaction) via setMessageReaction."""
        await self._call(
            "setMessageReaction",
            {
                "chat_id": int(channel_id),
                "message_id": int(message_id),
                "reaction": [{"type": "emoji", "emoji": emoji}],
            },
        )

    async def register_commands(self, commands: list[dict[str, str]]) -> None:
        """Publish the universal command set to Telegram's command menu (CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher)."""
        try:
            await self._call(
                "setMyCommands",
                {
                    "commands": [
                        {"command": c["command"], "description": c["description"]}
                        for c in commands
                    ]
                },
            )
            logger.info(
                "[CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher] Registered %d Telegram commands.",
                len(commands),
            )
        except Exception as e:
            logger.warning(
                "[CONCEPT:MERISTEM-ECO.messaging.single-inbound-command-dispatcher] Telegram setMyCommands failed: %s",
                e,
                exc_info=True,
            )

    # ── inbound ─────────────────────────────────────────────────────

    async def _attachment_from(
        self, source: Mapping[str, Any], media_type: MediaType, *, filename: str = ""
    ) -> MediaAttachment:
        """Resolve one Telegram file handle into a shared :class:`MediaAttachment`."""
        file = await self._call("getFile", {"file_id": source["file_id"]})
        return MediaAttachment(
            media_type=media_type,
            url=_text(file or {}, "file_path"),
            filename=filename,
            mime_type=_text(source, "mime_type"),
            size_bytes=_number(source, "file_size"),
        )

    async def _collect_attachments(
        self, msg: Mapping[str, Any]
    ) -> list[MediaAttachment]:
        """Fetch file info for each attachment kind Telegram delivered on this message."""
        attachments: list[MediaAttachment] = []
        if msg.get("photo"):
            attachments.append(
                await self._attachment_from(msg["photo"][-1], MediaType.IMAGE)
            )
        if msg.get("document"):
            document = msg["document"]
            attachments.append(
                await self._attachment_from(
                    document, MediaType.FILE, filename=document.get("file_name") or ""
                )
            )
        if msg.get(
            "voice"
        ):  # CONCEPT:MERISTEM-ECO.messaging.telegram-voice-note — voice note → transcribed downstream
            attachments.append(
                await self._attachment_from(msg["voice"], MediaType.VOICE_NOTE)
            )
        if msg.get("audio"):
            audio = msg["audio"]
            attachments.append(
                await self._attachment_from(
                    audio, MediaType.AUDIO, filename=audio.get("file_name") or ""
                )
            )
        return attachments

    async def _accept_update(self, update: Mapping[str, Any]) -> None:
        msg = update.get("message")
        if not msg:
            return
        attachments = await self._collect_attachments(msg)
        await self._event_queue.put(_telegram_inbound_event(msg, attachments))

    async def _fetch_updates(self, timeout: int) -> None:
        """One ``getUpdates`` round: queue each message and advance the offset."""
        updates = await self._call(
            "getUpdates",
            {
                "offset": self._offset,
                "timeout": timeout,
                "allowed_updates": ["message"],
            },
            timeout=timeout + REQUEST_TIMEOUT_S,
        )
        for update in updates or ():
            self._offset = max(self._offset, int(update["update_id"]) + 1)
            await self._accept_update(update)

    async def _poll_loop(self) -> None:
        """Long-poll until cancelled; a 409 ends the loop and surfaces through ``listen``."""
        while True:
            try:
                await self._fetch_updates(POLL_TIMEOUT_S)
            except TelegramConflict:
                raise
            except TelegramApiError as exc:
                logger.warning("Telegram getUpdates failed (%s); retrying.", exc)
                await asyncio.sleep(POLL_RETRY_S)

    async def _start_intake(self) -> None:
        """Start inbound intake once: webhook push if configured, else long-polling.

        CONCEPT:MERISTEM-ECO.messaging.telegram-webhook-receiver-started — webhook mode binds
        a LOCAL port (``MESSAGING_WEBHOOK_PORT``) that your tunnel/edge
        (pangolin/Cloudflare/Caddy) forwards the public ``webhook_url`` to, registers it
        with ``setWebhook`` and accepts only requests that carry Telegram's
        ``secret_token`` header — so nothing is exposed directly.
        """
        if self._polling:
            return

        base = str(read_env("MESSAGING_WEBHOOK_BASE_URL")).strip()
        if base:
            import secrets

            port = int(read_env("MESSAGING_WEBHOOK_PORT"))
            self._webhook_secret = str(
                read_env("MESSAGING_WEBHOOK_SECRET", "")
            ) or secrets.token_hex(16)
            url_path = "messaging/webhook/telegram"
            self._webhook_server = await asyncio.start_server(
                self._serve_webhook, "127.0.0.1", port
            )
            await self._call(
                "setWebhook",
                {
                    "url": f"{base.rstrip('/')}/{url_path}",
                    "secret_token": self._webhook_secret,
                    "allowed_updates": ["message"],
                },
            )
            self._polling = True
            logger.info(
                "[CONCEPT:MERISTEM-ECO.messaging.telegram-webhook-receiver-started] Telegram webhook receiver started on 127.0.0.1:%s "
                "(public %s/%s, secret-validated).",
                port,
                base.rstrip("/"),
                url_path,
            )
            return
        try:
            await self._call("deleteWebhook", {})
            await self._fetch_updates(0)
        except TelegramConflict as exc:
            # HTTP 409: another ``getUpdates`` poller is active for this bot. This is
            # almost always a RESTART RACE — a new pod's poller colliding with the old
            # pod's still-expiring long-poll — which clears on its own within the poll
            # timeout; occasionally it is a genuine second instance. Either way, do NOT
            # swallow it into a dead generator: stop cleanly (so we never leak a
            # half-open poller that would 409 the next attempt), log a clear WARNING,
            # and let it propagate to the router's supervisor for a backed-off retry.
            await self._stop_polling_quietly()
            bot_ref = self.config.token.split(":", 1)[0] if self.config.token else "?"
            logger.warning(
                "[CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction] Telegram getUpdates conflict "
                "(409) for bot id %s — another getUpdates poller is active (restart race across "
                "pods, or a second instance). Stopped cleanly; the supervisor will retry with "
                "backoff. Detail: %s",
                bot_ref,
                exc,
            )
            raise
        self._intake_task = asyncio.ensure_future(self._poll_loop())
        self._polling = True
        logger.info(
            "[CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction] Telegram polling started."
        )

    def _webhook_authorized(self, headers: Mapping[str, str]) -> bool:
        """Whether the request carries the configured webhook secret."""
        secret = self._webhook_secret
        if not secret:
            return False
        return hmac.compare_digest(headers.get(WEBHOOK_AUTH_HEADER, ""), secret)

    async def _serve_webhook(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Accept one Telegram webhook POST: check the secret header, queue the update."""
        status = "400 Bad Request"
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            headers = {
                key.strip().lower(): value.strip()
                for key, _, value in (line.partition(":") for line in lines[1:])
            }
            length = int(headers.get("content-length") or 0)
            if length > WEBHOOK_BODY_LIMIT:
                status = "413 Payload Too Large"
            elif not self._webhook_authorized(headers):
                status = "403 Forbidden"
            else:
                update = json.loads(await reader.readexactly(length))
                await self._accept_update(update)
                status = "200 OK"
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
            status = "400 Bad Request"
        except Exception:
            logger.warning("Telegram webhook update failed", exc_info=True)
            status = "500 Internal Server Error"
        writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n".encode())
        with contextlib.suppress(ConnectionError):
            await writer.drain()
        writer.close()

    def _raise_if_poller_ended(self) -> None:
        """Re-raise the error that ended the poller (a 409) for the supervisor."""
        task = self._intake_task
        if task is not None and task.done():
            self._intake_task = None
            self._polling = False
            task.result()

    async def listen(self) -> AsyncIterator[InboundEvent]:
        """Yield inbound Telegram events (webhook push or polling). CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction/4.66"""
        await self._start_intake()
        while self._connected:
            self._raise_if_poller_ended()
            try:
                event = await asyncio.wait_for(self._event_queue.get(), timeout=1.0)
                yield event
            except TimeoutError:
                continue
