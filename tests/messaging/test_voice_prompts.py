"""ARBORA-OPS-R899.4: a chat voice note becomes the text of the turn."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.messaging.media import attachment_media_type, normalize_files
from arbora.messaging.models import MediaAttachment, MediaType
from arbora.modality import Modality, ModalityNormalizer, ModalityRefused
from arbora.modality.speech import SpeechHandler

from ..modality._fakes import FakeFleet, wav

pytestmark = pytest.mark.asyncio


def _voice(**more: Any) -> MediaAttachment:
    return MediaAttachment(
        media_type=MediaType.VOICE_NOTE, url="https://files.invalid/voice.oga", **more
    )


def _normalizer(fleet: FakeFleet) -> ModalityNormalizer:
    return ModalityNormalizer(
        {Modality.AUDIO: SpeechHandler(fleet, max_duration_s=60)}, max_bytes=1_000_000
    )


class _Fetched(list[tuple[str, int]]):
    async def __call__(self, file: MediaAttachment, limit: int) -> bytes:
        self.append((file.url, limit))
        return wav()


@pytest.mark.spec("ARBORA-OPS-R899")
@pytest.mark.spec("ARBORA-OPS-R899.4")
async def test_a_voice_note_stands_for_its_transcript() -> None:
    fetched = _Fetched()
    text = await normalize_files(
        [_voice()], _normalizer(FakeFleet()), "", source="m9", fetch=fetched
    )
    assert text.endswith("what is the capital of france")
    assert "[transcribed from an audio attachment; media:" in text
    assert fetched == [("https://files.invalid/voice.oga", 1_000_000)]


@pytest.mark.spec("ARBORA-OPS-R899.4")
async def test_without_a_transcriber_a_voice_note_is_refused() -> None:
    fetched = _Fetched()
    nobody = _normalizer(FakeFleet(items=[]))
    with pytest.raises(ModalityRefused) as refused:
        await normalize_files([_voice()], nobody, "", source="m", fetch=fetched)
    assert refused.value.code == "TRANSCRIPTION_UNAVAILABLE"
    # No normaliser bound at all: the same typed refusal, and nothing is downloaded.
    fetched.clear()
    with pytest.raises(ModalityRefused) as refused:
        await normalize_files([_voice()], None, "", source="m", fetch=fetched)
    assert refused.value.code == "TRANSCRIPTION_UNAVAILABLE" and fetched == []


@pytest.mark.spec("ARBORA-OPS-R899.4")
async def test_declared_size_over_the_limit_refuses_before_download() -> None:
    fetched, normalizer = _Fetched(), _normalizer(FakeFleet())
    large = [_voice(size_bytes=5_000_000)]
    with pytest.raises(ModalityRefused) as caught:
        await normalize_files(large, normalizer, "", source="m", fetch=fetched)
    assert caught.value.code == "MEDIA_TOO_LARGE" and fetched == []


async def test_attachment_media_types() -> None:
    assert (
        attachment_media_type(MediaAttachment(media_type=MediaType.VOICE_NOTE))
        == "audio/ogg"
    )
    assert (
        attachment_media_type(
            MediaAttachment(media_type=MediaType.FILE, filename="a.wav")
        )
        == "audio/x-wav"
        or attachment_media_type(
            MediaAttachment(media_type=MediaType.FILE, filename="a.wav")
        )
        == "audio/wav"
    )
    assert (
        attachment_media_type(
            MediaAttachment(media_type=MediaType.AUDIO, mime_type="audio/mp4")
        )
        == "audio/mp4"
    )
