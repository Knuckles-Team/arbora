"""A file that comes with a Telegram message is read, and the token stays inside (R800.8).

The address of such a file holds the token of the bot. So a real server fails in each way,
and the token is searched for in everything that is written down or handed on.
"""

from __future__ import annotations

import asyncio
import json
import logging
import traceback
from collections.abc import AsyncIterator
from typing import Any

import pytest

from arbora.messaging import media
from arbora.messaging.backends import telegram
from arbora.messaging.backends.telegram import TelegramBackend
from arbora.messaging.chat_intake import turn_of
from arbora.messaging.models import MediaAttachment, MediaType, MessagingConfig
from arbora.modality import Modality, ModalityNormalizer, ModalityRefused
from arbora.modality.speech import SpeechHandler

from ..modality._fakes import FakeFleet, wav
from ._fakes import synthetic_token

pytestmark = pytest.mark.spec("ARBORA-MESSAGING-R800.8")

TOKEN = synthetic_token("123456", ":", "bot", "secret")
_FAILS = ("404", "timeout", "broken", "redirect", "gone")


class _Api:
    """A Bot API on this machine; ``fails`` says how the read of a file goes wrong."""

    def __init__(self) -> None:
        self.fails = ""
        self.path = "voice/file 1.oga"
        self.updates: list[dict[str, Any]] = []
        self.asked: list[str] = []
        self.sent: list[dict[str, Any]] = []
        self.base = ""

    async def answer(self, reader: Any, writer: Any) -> None:
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            size = [
                line
                for line in head.split("\r\n")
                if line.lower()[:15] == "content-length:"
            ]
            body = await reader.readexactly(int(size[0][15:])) if size else b"{}"
            path = head.split(" ")[1]
            self.asked.append(path)
            if path.startswith(f"/file/bot{TOKEN}/"):
                await self._file(writer)
            else:
                method = path.removeprefix(f"/bot{TOKEN}/")
                await _write(writer, 200, self._result(method, json.loads(body)))
        finally:
            writer.close()

    def _result(self, method: str, payload: dict[str, Any]) -> bytes:
        found: Any = {"message_id": 9}
        if method == "getFile":
            found = {"file_path": self.path}
        elif method == "getUpdates":
            found, self.updates = self.updates, []
        elif method == "sendMessage":
            self.sent.append(payload)
        return json.dumps({"ok": True, "result": found}).encode()

    async def _file(self, writer: Any) -> None:
        if self.fails == "404":
            await _write(writer, 404, b"{}")
        elif self.fails == "redirect":
            own = f"Location: {self.base}file/bot{TOKEN}/other\r\n"
            await _write(writer, 302, b"", own)
        elif self.fails == "timeout":
            await asyncio.sleep(1)
        elif self.fails == "broken":
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 90\r\n\r\nabc")
            await writer.drain()
        else:
            await _write(writer, 200, wav())


async def _write(writer: Any, status: int, body: bytes, more: str = "") -> None:
    head = f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)}\r\n{more}"
    writer.write(f"{head}Connection: close\r\n\r\n".encode() + body)
    await writer.drain()


@pytest.fixture
async def api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Api]:
    api = _Api()
    server = await asyncio.start_server(api.answer, "127.0.0.1", 0)
    api.base = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
    monkeypatch.setenv("TELEGRAM_API_BASE_URL", f"{api.base}bot")
    monkeypatch.setenv("MESSAGING_WEBHOOK_BASE_URL", "")
    monkeypatch.setattr(media, "FILE_TIMEOUT_S", 0.2)
    async with server:
        yield api


def _update(**file: Any) -> dict[str, Any]:
    message = {
        "message_id": 11,
        "chat": {"id": 42, "type": "private"},
        "from": {"id": 7, "first_name": "Ada"},
        **file,
    }
    return {"update_id": 10, "message": message}


_VOICE = {"voice": {"file_id": "v1", "mime_type": "audio/ogg", "file_size": 9}}
_PHOTO = {"photo": [{"file_id": "small"}, {"file_id": "big", "file_size": 99}]}


async def _first(backend: TelegramBackend) -> Any:
    async with asyncio.timeout(5):
        async for event in backend.listen():
            return event


async def _received(api: _Api, **message: Any) -> tuple[TelegramBackend, Any]:
    api.updates = [_update(**message)]
    backend = TelegramBackend(MessagingConfig(token=TOKEN))
    await backend.connect()
    return backend, await _first(backend)


@pytest.mark.parametrize(
    ("message", "kind"), [(_VOICE, MediaType.VOICE_NOTE), (_PHOTO, MediaType.IMAGE)]
)
async def test_a_file_of_a_message_is_read(
    api: _Api, message: dict[str, Any], kind: MediaType
) -> None:
    backend, event = await _received(api, **message)
    [file] = event.message.attachments
    assert file.media_type == kind
    assert await backend.fetch_attachment(file, 100_000) == wav()
    # The largest size of a photo, and a space in a name stays part of the name.
    files = [path for path in api.asked if path.startswith("/file/")]
    assert files == [f"/file/bot{TOKEN}/voice/file%201.oga"]
    assert TOKEN not in event.model_dump_json() + repr(event)
    with pytest.raises(ModalityRefused, match="exceeds 5 bytes"):
        await backend.fetch_attachment(file, 5)
    await backend.disconnect()


def _chain(failed: BaseException | None) -> str:
    """Everything that an error holds on to, also what a traceback does not print."""
    told = ""
    while failed is not None:
        told += "".join(traceback.format_exception(failed)) + repr(vars(failed))
        failed = failed.__cause__ or failed.__context__
    return told


@pytest.mark.parametrize("fails", _FAILS)
async def test_no_failure_tells_the_token(
    api: _Api,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    fails: str,
) -> None:
    with caplog.at_level(logging.DEBUG):
        backend, event = await _received(api, **_VOICE)
        api.fails = fails
        if fails == "gone":
            # No connection at all, neither for the file nor for the question about it.
            nowhere = "http://127.0.0.1:1/bot"
            monkeypatch.setattr(backend, "_api_base", lambda: nowhere)
        [file] = event.message.attachments
        with pytest.raises(ModalityRefused) as refused:
            await backend.fetch_attachment(file, 100_000)
        await backend.disconnect()
    assert refused.value.code == "MEDIA_UNREADABLE"
    assert not [path for path in api.asked if path.endswith("/other")]
    told = [refused.value.user_message(), _chain(refused.value), caplog.text]
    told += [repr(vars(record)) for record in caplog.records]
    assert "HTTP Request" in caplog.text  # the client's own line was seen and changed
    assert TOKEN not in "\n".join(told) and "secret" not in "\n".join(told)


@pytest.mark.parametrize("path", ["", "/etc/passwd", "../other", "a/../../b", "a\\b"])
async def test_a_path_that_leaves_the_place_of_the_files_is_refused(
    api: _Api, path: str
) -> None:
    backend, event = await _received(api, **_VOICE)
    api.path = path
    with pytest.raises(ModalityRefused, match="no usable file"):
        await backend.fetch_attachment(event.message.attachments[0], 1_000)
    await backend.disconnect()
    assert not [asked for asked in api.asked if asked.startswith("/file/")]


def test_the_address_is_the_platforms_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_API_BASE_URL", "")
    backend = TelegramBackend(MessagingConfig(token=TOKEN))
    assert backend._file_url("photos/a?b#c.jpg") == (
        f"https://api.telegram.org/file/bot{TOKEN}/photos/a%3Fb%23c.jpg"
    )


async def test_a_reply_names_the_message_that_it_answers(api: _Api) -> None:
    backend, event = await _received(
        api, text="yes", reply_to_message={"message_id": 5}
    )
    await backend.disconnect()
    assert event.message.reply_to_id == "5" and event.content == "yes"


@pytest.mark.parametrize("message", [_VOICE, {**_PHOTO, "caption": "look"}])
async def test_a_voice_note_and_a_photo_become_the_text_of_a_turn(
    api: _Api, message: dict[str, Any]
) -> None:
    """From the update to the text; the message that arbora keeps holds no token."""
    speech = SpeechHandler(FakeFleet(), max_duration_s=60)
    normalizer = ModalityNormalizer({Modality.AUDIO: speech}, max_bytes=100_000)
    backend, event = await _received(api, **message)
    kept = turn_of(event)
    assert event.private is True and TOKEN not in repr(kept)
    files = [MediaAttachment.model_validate(one) for one in kept.files]
    text = await media.normalize_files(
        files, normalizer, kept.text, source=kept.key, fetch=backend.fetch_attachment
    )
    await backend.disconnect()
    assert ("capital of france" in text) is ("voice" in message)
    assert text.startswith("look") is ("photo" in message)
    assert api.asked.count(f"/file/bot{TOKEN}/voice/file%201.oga") == 1
    assert TOKEN not in text


def test_the_filter_changes_only_the_token() -> None:
    line = (
        f'HTTP Request: POST https://api.telegram.org/bot{TOKEN}/getMe "HTTP/1.1 200"'
    )
    record = logging.LogRecord("httpx", logging.INFO, "", 0, "%s", (line,), None)
    assert telegram._without_token(record)
    assert record.getMessage() == line.replace(TOKEN, "<token>")
