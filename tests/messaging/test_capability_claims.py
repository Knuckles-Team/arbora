"""What a platform is said to do is what its adapter does (ARBORA-MESSAGING-R800.9)."""

from __future__ import annotations

import dataclasses
import inspect
from types import MappingProxyType

import pytest

from arbora.core.messaging_capabilities import CAPABILITY_MATRIX, MessagingCapabilities
from arbora.messaging.base import MessagingBackend
from arbora.messaging.models import MediaAttachment
from arbora.messaging.registry import MessagingRegistry

from .test_all_backends import PLATFORMS

pytestmark = pytest.mark.spec("ARBORA-MESSAGING-R800.9")

#: The method that an adapter has to bring for each claim.
_METHOD = MappingProxyType(
    {
        "send_media": "send_media",
        "threads": "create_thread",
        "reactions": "send_reaction",
        "typing_indicator": "send_typing",
        "inbound_listen": "listen",
        "user_directory": "list_members",
        "slash_commands": "register_commands",
        "edit_messages": "edit_message",
    }
)
#: What no method shows: how a text looks, how events arrive, and calls.
_DESCRIBED = frozenset(
    {
        "send_text",
        "rich_formatting",
        "voice_call",
        "webhooks",
        "mentions",
        "max_message_length",
    }
)


def _adapter(platform: str) -> type[MessagingBackend]:
    return type(MessagingRegistry().create_backend(platform))


def test_each_claim_has_a_check() -> None:
    fields = {field.name for field in dataclasses.fields(MessagingCapabilities)}
    assert fields == set(_METHOD) | _DESCRIBED | {"receive_files"}
    assert set(CAPABILITY_MATRIX) == set(PLATFORMS)


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_platform_claims_what_its_adapter_does(platform: str) -> None:
    adapter, claims = _adapter(platform), CAPABILITY_MATRIX[platform]
    brings = {
        claim: getattr(adapter, method) is not getattr(MessagingBackend, method)
        for claim, method in _METHOD.items()
    }
    assert {claim: getattr(claims, claim) for claim in _METHOD} == brings
    source = inspect.getsource(inspect.getmodule(adapter))  # type: ignore[arg-type]
    assert claims.receive_files is (MediaAttachment.__name__ + "(" in source)
