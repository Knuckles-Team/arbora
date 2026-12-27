"""A run that goes on with a conversation knows what was said (ARBORA-A2A-R040)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from meristem.harness.conversation_history import decode_completed_history

from arbora.a2a import run_history
from arbora.a2a.run_history import MAX_TEXT, MAX_TOTAL, MAX_TURNS, RunHistory
from arbora.a2a.run_questions import QUESTIONS_KEY
from arbora.api.invoke.asked_questions import QuestionState
from arbora.core.settings import RuntimeConfig

pytestmark = pytest.mark.spec("ARBORA-A2A-R040")
_PREFIX = "workitem:orchestrator:"
_QUESTION = {
    "approval_id": "action_approval:q",
    "op": "fleet.call",
    "server": "mail",
    "tool": "send",
}


def _item(name: str, at: int, **changes: Any) -> dict[str, Any]:
    metadata = {"a2a_route": {"agentName": "writer"}, "description": f"asked {name}"}
    metadata |= changes.pop("metadata", {})
    return {
        "work_item_id": _PREFIX + name,
        "status": "succeeded",
        # The engine tells no begin with the run: only its last change, here its end.
        "updated_at_ms": changes.pop("ended", at),
        "metadata": metadata,
        **changes,
    }


class _Engine:
    """The engine's history of each run, whose first entry is its begin."""

    def __init__(self) -> None:
        self.work_items = self
        self.began = {"now": 50, "second": 20, "first": 10, "later": 60}

    def list_transitions(self, *, work_item_id: str, **_page: Any) -> dict[str, Any]:
        at = self.began[work_item_id.removeprefix(_PREFIX)]
        return {"entries": [{"state": "queued", "at_ms": at, "revision": 1}]}


def _owner(agent: str = "writer") -> Any:
    actor = SimpleNamespace(
        actor_id="usr:1", authenticated=True, actor_type="human", delegated=False
    )
    return SimpleNamespace(
        definition=SimpleNamespace(name=agent),
        context_id="a2a-context-1",
        work_item_id=_PREFIX + "now",
        session=SimpleNamespace(actor=actor, tenant="tenant:one"),
    )


def _history(
    items: list[dict[str, Any]],
    state: QuestionState | None = None,
    reply: str = "",
) -> RunHistory:
    class Port:
        async def state(self, *_which: str) -> QuestionState | None:
            return state

    def answer(run: str, *, item: Any) -> Any:
        parts = [SimpleNamespace(text=reply or f"answer {run}")]
        return [SimpleNamespace(parts=parts)]

    return RunHistory(
        list_page=lambda *_a, **_k: {"items": items, "next_cursor": None},
        reply=answer,
        engine=lambda: None,
        runs=_Engine,
        questions=lambda: Port(),
        config=RuntimeConfig(),
    )


async def _texts(history: RunHistory, owner: Any = None) -> list[str]:
    said = await history.of(owner or _owner())
    assert said is not None
    # The harness takes it as it is.
    assert decode_completed_history(said, run_id="now")
    return [message["text"] for message in json.loads(said)["messages"]]


async def test_only_ended_runs_before_this_one_are_told() -> None:
    items = [
        _item("now", 70, status="running"),
        _item("second", 20, ended=30),
        _item("first", 10, ended=40),
        _item("running", 15, status="running"),
        _item("later", 60, ended=65),
    ]
    texts = await _texts(_history(items))
    assert texts[0].endswith("asked first") and "no instruction" in texts[0]
    assert texts[1:] == ["answer first", "asked second", "answer second"]
    assert await _history([items[0]]).of(_owner()) is None


async def test_who_chooses_another_agent_goes_on_with_the_conversation() -> None:
    """What was said is known, and a yes stays with the agent that asked for it."""
    other = {"a2a_route": {"agentName": "reader"}, QUESTIONS_KEY: [_QUESTION]}
    history = _history([_item("first", 10, metadata=other)], QuestionState.APPROVED)
    asked, said = await _texts(history)
    assert asked.endswith("asked first") and said.startswith("answer first")
    assert "approved for another agent" in said and "plan_ref" not in said
    own = _item("first", 10, metadata={QUESTIONS_KEY: [_QUESTION]})
    _asked, said = await _texts(_history([own], QuestionState.APPROVED))
    assert "plan_ref" in said


async def test_a_run_without_an_answer_says_why() -> None:
    failed = _item("bad", 1, status="failed", metadata={"a2a_failure": "RUN_CANCELLED"})
    texts = await _texts(_history([failed]))
    assert "ended without an answer" in texts[1] and "cancelled" in texts[1]


async def test_the_talk_is_bounded_and_says_what_is_left_out() -> None:
    many = [_item(str(at), at) for at in range(1, MAX_TURNS + 4)]
    texts = await _texts(_history(many))
    assert len(texts) == 2 * MAX_TURNS and " 3 earlier turns are left out." in texts[0]
    texts = await _texts(_history(many, reply="x" * (MAX_TEXT + 5)))
    assert "[5 characters are left out]" in texts[1]
    assert sum(map(len, texts)) < MAX_TOTAL + 1_000


def _paged(history: RunHistory, *pages: list[dict[str, Any]]) -> None:
    """Let the engine answer with these pages, one after the other."""

    def page(*_a: Any, cursor: str | None, limit: int) -> dict[str, Any]:
        at = int(cursor or 0)
        more = str(at + 1) if at + 1 < len(pages) else None
        return {"items": pages[at], "next_cursor": more}

    history._list_page = page


async def test_the_runs_are_found_behind_empty_pages() -> None:
    """The engine counts every kind of row, so a page without a run is no end."""
    history = _history([])
    _paged(history, *([] for _ in range(6)), [_item("b", 2)], [], [_item("a", 1)])
    texts = await _texts(history)
    assert texts[1:] == ["answer a", "asked b", "answer b"]
    assert "can be missing" not in texts[0]


async def test_a_run_knows_when_not_everything_was_looked_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_history, "_MAX_PAGES", 2)
    history = _history([])
    _paged(history, [_item("a", 1)], [], [_item("b", 2)])
    texts = await _texts(history)
    assert "can be missing" in texts[0] and texts[1] == "answer a"
    _paged(history, [], [], [_item("b", 2)])
    texts = await _texts(history)
    assert "can be missing" in texts[0] and "No earlier talk was found" in texts[0]


async def test_secrets_are_masked_like_in_a_transcript(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        run_history, "redact_result", lambda text, _s: (text.replace("key", "***"), 1)
    )
    texts = await _texts(_history([_item("a", 1)], reply="the key"))
    assert texts[1] == "the ***"


@pytest.mark.parametrize(
    ("state", "words"),
    [
        (QuestionState.OPEN, "waits for the person"),
        (QuestionState.DENIED, "the person said no"),
        (QuestionState.EXPIRED, "needs a new question"),
        (QuestionState.SENT, "ended: ok. Do not send it again"),
        (QuestionState.APPROVED, '"plan_ref": "arbora_plan:q"'),
    ],
)
async def test_each_question_stands_as_it_is_now(
    state: QuestionState, words: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = [{"answers": _QUESTION["approval_id"], "outcome": "ok"}]
    monkeypatch.setattr(run_history, "calls_of", lambda *_a: calls)
    asked = _item("a", 1, metadata={QUESTIONS_KEY: [_QUESTION]})
    texts = await _texts(_history([asked], state))
    assert "mail/send" in texts[1] and words in texts[1]
    # Only an approved call that was not sent is offered for sending.
    assert ("plan_ref" in texts[1]) is (state is QuestionState.APPROVED)


async def test_a_record_that_can_not_be_read_stops_no_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unread(*_given: Any) -> Any:
        raise RuntimeError("the engine has no answer about the calls of a run")

    monkeypatch.setattr(run_history, "calls_of", unread)
    asked = _item("a", 1, metadata={QUESTIONS_KEY: [_QUESTION]})
    texts = await _texts(_history([asked], QuestionState.SENT))
    assert "ended: unknown. Do not send it again" in texts[1]
