"""What a loaded conversation says about its model and its ended turns."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.model_choice import MODEL_KEY
from arbora.acp.folder_sessions import FolderSessions, PastTurn, Stored
from arbora.acp.stored_sessions import _shown_again
from tests.a2a._model_registry import registry, session_of


def _stored(*models: str) -> Stored:
    items = [{"metadata": {MODEL_KEY: name} if name else {}} for name in models]
    return Stored("s", "/work", items)


@pytest.mark.spec("ARBORA-ACP-R001.11.19")
def test_a_conversation_keeps_its_model_or_says_that_it_is_gone(monkeypatch) -> None:
    authority: Any = SimpleNamespace(_config=registry(monkeypatch))
    sessions, bob = FolderSessions(authority), session_of("usr:bob")
    assert sessions.model(bob, _stored("dear", "plain")) == {"model": "plain"}
    # The last turn went without a choice, so arbora chooses again.
    assert sessions.model(bob, _stored("plain", "")) == {}
    for gone in ("for-ann", "no-such-model"):
        told = {"modelGone": gone, "allowed": ["dear", "plain"]}
        assert sessions.model(bob, _stored(gone)) == told


@pytest.mark.spec("ARBORA-ACP-R001.11.15")
@pytest.mark.parametrize(
    ("ended", "title"),
    [
        ("succeeded", None),
        ("cancelled", "Stopped"),
        ("failed", "This turn failed"),
        ("dead_letter", "This turn failed"),
    ],
)
def test_a_turn_without_its_end_says_what_became_of_it(ended, title) -> None:
    asked, *cards = _shown_again(PastTurn("do it", "", ended=ended), 3)
    assert asked.content.text == "do it"
    assert [card.title for card in cards] == ([title] if title else [])
    if title == "Stopped":
        assert cards[0].field_meta == {"arbora": {"history": True, "state": "stopped"}}
