"""The Telegram adapter speaks the Bot HTTP API directly (ARBORA-MESSAGING-R800.7)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from arbora.messaging.backends.telegram import TelegramApiError, TelegramBackend
from arbora.messaging.models import MediaAttachment, MediaType, MessagingConfig

from ._fakes import synthetic_token

pytestmark = pytest.mark.spec("ARBORA-MESSAGING-R800.7")

TOKEN = synthetic_token("123456", ":", "botsecret")


class _BotApi:
    """A Bot API double: records each call and answers from a method table."""

    def __init__(self, answers: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answers = answers or {}

    def transport(self) -> httpx.MockTransport:
        def answer(request: httpx.Request) -> httpx.Response:
            method = request.url.path.rsplit("/", 1)[-1]
            assert request.url.path.startswith(f"/bot{TOKEN}/")
            payload = json.loads(request.content or b"{}")
            self.calls.append((method, payload))
            reply = self.answers.get(method, {"message_id": 9})
            if callable(reply):
                reply = reply(payload)
            if isinstance(reply, httpx.Response):
                return reply
            return httpx.Response(200, json={"ok": True, "result": reply})

        return httpx.MockTransport(answer)


async def _backend(api: _BotApi, monkeypatch: pytest.MonkeyPatch) -> TelegramBackend:
    monkeypatch.setenv("TELEGRAM_API_BASE_URL", "http://bot.test/bot")
    monkeypatch.setattr(
        "arbora.messaging.transport.channel_http_client",
        lambda service, **kw: httpx.AsyncClient(transport=api.transport()),
    )
    backend = TelegramBackend(MessagingConfig(token=TOKEN))
    await backend.connect()
    return backend


async def test_send_message_posts_the_bot_api_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _BotApi()
    backend = await _backend(api, monkeypatch)

    result = await backend.send_message("42", "**hi**", thread_id="7", reply_to_id="5")

    assert result.success and result.message_id == "9" and result.channel_id == "42"
    method, payload = api.calls[0]
    assert method == "sendMessage"
    assert payload["chat_id"] == 42 and payload["message_thread_id"] == 7
    assert payload["reply_parameters"] == {"message_id": 5}
    assert payload["parse_mode"] == "HTML" and "<b>hi</b>" in payload["text"]
    await backend.disconnect()


async def test_a_formatting_rejection_is_retried_as_plain_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refusals = iter(
        [
            httpx.Response(
                400, json={"ok": False, "error_code": 400, "description": "bad entity"}
            )
        ]
    )
    api = _BotApi({"sendMessage": lambda p: next(refusals, {"message_id": 3})})
    backend = await _backend(api, monkeypatch)

    result = await backend.send_message("42", "text")

    assert result.success and result.message_id == "3"
    assert "parse_mode" in api.calls[0][1] and "parse_mode" not in api.calls[1][1]


async def test_a_refused_send_returns_an_error_without_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refusal = httpx.Response(
        403, json={"ok": False, "error_code": 403, "description": "bot was blocked"}
    )
    api = _BotApi({"sendMessage": refusal})
    backend = await _backend(api, monkeypatch)

    result = await backend.send_message("42", "x")

    assert result.success is False and "bot was blocked" in result.error
    assert TOKEN not in result.error


async def test_edit_media_reaction_and_commands_use_their_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _BotApi()
    backend = await _backend(api, monkeypatch)

    assert (await backend.edit_message("42", "8", "new")).message_id == "9"
    for kind in (
        MediaType.IMAGE,
        MediaType.VIDEO,
        MediaType.VOICE_NOTE,
        MediaType.FILE,
    ):
        sent = await backend.send_media(
            "42", MediaAttachment(media_type=kind, url="http://x/f"), caption="c"
        )
        assert sent.success
    await backend.send_typing("42")
    await backend.send_reaction("42", "8", "👍")
    await backend.register_commands([{"command": "help", "description": "Help"}])

    assert [m for m, _ in api.calls] == [
        "editMessageText",
        "sendPhoto",
        "sendVideo",
        "sendAudio",
        "sendDocument",
        "sendChatAction",
        "setMessageReaction",
        "setMyCommands",
    ]
    reaction = dict(api.calls)["setMessageReaction"]["reaction"]
    assert reaction == [{"type": "emoji", "emoji": "👍"}]
    assert (
        api.calls[1][1]["photo"] == "http://x/f" and api.calls[1][1]["caption"] == "c"
    )


async def test_a_missing_token_refuses_to_connect() -> None:
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        await TelegramBackend(MessagingConfig(token="")).connect()


async def test_a_call_before_connect_is_refused() -> None:
    with pytest.raises(TelegramApiError):
        await TelegramBackend(MessagingConfig(token=TOKEN))._call("getMe")


async def test_polling_yields_a_message_with_its_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MESSAGING_WEBHOOK_BASE_URL", "")
    update = {
        "update_id": 10,
        "message": {
            "message_id": 11,
            "message_thread_id": 3,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 5, "first_name": "Ada", "last_name": "L"},
            "caption": "look",
            "photo": [
                {"file_id": "small"},
                {"file_id": "big", "file_size": 99},
            ],
        },
    }
    served = iter([[update]])
    api = _BotApi(
        {
            "getUpdates": lambda p: next(served, []),
            "getFile": {"file_path": "photos/1.jpg"},
        }
    )
    backend = await _backend(api, monkeypatch)

    async def first() -> Any:
        async for event in backend.listen():
            return event

    event = await asyncio.wait_for(first(), timeout=5)
    await backend.disconnect()

    assert event.channel_id == "42" and event.thread_id == "3"
    assert event.user_id == "5" and event.user_name == "Ada L"
    assert event.content == "look" and event.raw == {"chat_type": "private"}
    attachment = event.message.attachments[0]
    assert attachment.media_type == MediaType.IMAGE
    assert attachment.handle == "big" and attachment.size_bytes == 99
    # Nothing is asked about the file before somebody reads it.
    assert "getFile" not in dict(api.calls)
    assert ("deleteWebhook", {}) in api.calls


async def test_the_webhook_accepts_only_the_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MESSAGING_WEBHOOK_BASE_URL", "https://edge.test")
    monkeypatch.setenv("MESSAGING_WEBHOOK_SECRET", "s3cret")
    probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()
    monkeypatch.setenv("MESSAGING_WEBHOOK_PORT", str(port))
    api = _BotApi()
    backend = await _backend(api, monkeypatch)
    await backend._start_intake()

    body = json.dumps(
        {
            "update_id": 1,
            "message": {
                "message_id": 2,
                "chat": {"id": 42, "type": "private"},
                "text": "hi",
            },
        }
    )

    async def post(secret: str) -> str:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(
            (
                "POST /messaging/webhook/telegram HTTP/1.1\r\n"
                f"X-Telegram-Bot-Api-Secret-Token: {secret}\r\n"
                f"Content-Length: {len(body)}\r\n\r\n{body}"
            ).encode()
        )
        status = (await reader.readline()).decode()
        writer.close()
        return status

    assert "403" in await post("wrong")
    assert backend._event_queue.empty()
    # Telegram hears that all went well only after the message was taken.
    answered = asyncio.create_task(post("s3cret"))
    assert (await backend._event_queue.get()).content == "hi"
    await asyncio.sleep(0.05)
    assert not answered.done()
    backend._event_queue.task_done()
    assert "200" in await answered
    set_webhook = dict(api.calls)["setWebhook"]
    assert set_webhook["url"] == "https://edge.test/messaging/webhook/telegram"
    assert set_webhook["secret_token"] == "s3cret"
    await backend.disconnect()
