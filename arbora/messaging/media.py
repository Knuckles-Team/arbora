"""Chat attachments enter the modality seam (ARBORA-OPS-R899.4).

A voice note, audio file, photo or document on an inbound chat message is
downloaded once (bounded by the normaliser's byte limit, with the backend's
own per-attachment auth header) and handed to the bound prompt normaliser.
The text the turn runs on is the normalised prompt text: the typed caption,
the transcript of each audio part with its source digest, and a note for any
attachment no handler reads. The bot credential in a download URL or header is
never logged and never becomes the attachment's recorded source.
"""

from __future__ import annotations

import mimetypes
from collections.abc import Awaitable, Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from arbora.messaging.models import MediaAttachment, MediaType
from arbora.modality.models import MediaPart, ModalityRefused

__all__ = ["attachment_media_type", "download", "fetch_attachment", "normalize_files"]

#: How long one step of a download may take.
FILE_TIMEOUT_S = 60.0
Fetch = Callable[[MediaAttachment, int], Awaitable[bytes]]

_DEFAULT_TYPE = MappingProxyType(
    {
        MediaType.VOICE_NOTE: "audio/ogg",
        MediaType.AUDIO: "audio/mpeg",
        MediaType.IMAGE: "image/jpeg",
        MediaType.VIDEO: "video/mp4",
    }
)


def attachment_media_type(attachment: MediaAttachment) -> str:
    """The MIME type of a chat attachment, from the platform or its kind/name."""
    if attachment.mime_type:
        return attachment.mime_type
    default = _DEFAULT_TYPE.get(attachment.media_type)
    if default:
        return default
    guessed, _ = mimetypes.guess_type(attachment.filename or "")
    return guessed or "application/octet-stream"


async def fetch_attachment(attachment: MediaAttachment, max_bytes: int) -> bytes:
    """Download one attachment, refusing past ``max_bytes`` without reading on."""
    if not attachment.url.startswith(("https://", "http://")):
        raise ModalityRefused("MEDIA_UNREADABLE", "the attachment has no download URL")
    return await download(
        attachment.url,
        max_bytes,
        headers=attachment.auth_header,
        named=attachment.of_the_operator,
        follow_redirects=True,
    )


async def download(
    url: str,
    max_bytes: int,
    *,
    headers: Mapping[str, str] = MappingProxyType({}),
    named: bool = False,
    follow_redirects: bool = False,
) -> bytes:
    """The bytes at ``url``. A refusal holds no part of the address, also not as its cause.

    ``named`` says that the operator configured the host, so it may be a private one.
    """
    import httpx

    from arbora.core.transport import create_async_http_client, host_of

    try:
        async with create_async_http_client(
            timeout=FILE_TIMEOUT_S,
            follow_redirects=follow_redirects,
            pin_egress=True,
            allowed_private_hosts=[host_of(url)] * named,
        ) as client:
            async with client.stream("GET", url, headers=dict(headers)) as response:
                return await _bounded(response, max_bytes)
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as failed:
        kind = type(failed).__name__
    # Raised out here, because an error keeps the one it was raised beside, with its URL.
    raise ModalityRefused("MEDIA_UNREADABLE", f"download failed: {kind}")


async def _bounded(response: Any, max_bytes: int) -> bytes:
    if response.status_code != 200:
        raise ModalityRefused(
            "MEDIA_UNREADABLE", f"the platform answered HTTP {response.status_code}"
        )
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise ModalityRefused(
                "MEDIA_TOO_LARGE",
                f"attachment exceeds {max_bytes} bytes",
                limit_bytes=max_bytes,
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def normalize_files(
    files: Sequence[MediaAttachment],
    normalizer: Any,
    content: str,
    *,
    source: str,
    fetch: Fetch = fetch_attachment,
) -> str:
    """The text that one message with ``files`` stands for; ``source`` names the message.

    Raises:
        ModalityRefused: an attachment is too large, unreadable, or audio
            arrived with no transcription capability bound or reachable.
    """
    if not files:
        return content
    if normalizer is None:
        raise ModalityRefused(
            "TRANSCRIPTION_UNAVAILABLE", "no prompt normaliser is bound"
        )
    parts: list[MediaPart] = []
    for index, attachment in enumerate(files):
        if attachment.size_bytes:
            normalizer.check_size(attachment.size_bytes)
        data = await fetch(attachment, normalizer.max_bytes)
        parts.append(
            MediaPart(
                media_type=attachment_media_type(attachment),
                data=data,
                filename=attachment.filename,
                source=f"{source}#{index}",
            )
        )
    prompt = await normalizer.normalize(content, parts)
    return str(prompt.text)
