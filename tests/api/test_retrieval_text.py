"""Every search asks the ranked text index and joins it with the exact search (ARBORA-OPS-R021.2.3)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.registry_factory import get_registry
from arbora.api.ops.retrieval import handle_retrieval_search
from arbora.api.ops.retrieval_space import EngineRetriever
from arbora.api.ops.retrieval_text import PASSAGE_CHARS, joined_hits, query_words
from tests.api._question_support import served
from tests.api._retrieval_space_support import serve_context_search, span

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.2.3")


def _row(row_id: str, **fields: str) -> dict[str, Any]:
    return {"id": row_id, "score": 1.0, "channels": [], "provenance": fields}


def _served(
    monkeypatch: pytest.MonkeyPatch, *, spans: list[Any], named: Any, ranked: Any
) -> tuple[Any, Any]:
    ctx, engine = served(
        monkeypatch, decide={}, services={"retriever": EngineRetriever()}
    )
    serve_context_search(monkeypatch)
    engine.answers["RetrievalContextSearch"] = {"spans": spans}

    def uql(params: dict[str, Any]) -> Any:
        answer = named if " WHERE " in params["text"] else ranked
        if isinstance(answer, BaseException):
            raise answer
        return answer

    engine.answers["Uql"] = uql
    return ctx, engine


def _rows(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"Rows": {"rows": list(rows)}}


async def _search(ctx: Any, query: str, budget: int = 4096) -> list[dict[str, Any]]:
    params = {"query": query, "context_budget": budget}
    op = get_registry()["retrieval.search"]
    answer = await handle_retrieval_search(ctx, params, op)
    hits: list[dict[str, Any]] = answer["value"]["hits"]
    return hits


async def test_a_row_the_exact_search_misses_is_found_by_its_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, engine = _served(
        monkeypatch,
        spans=[],
        named=_rows(_row("page:1", title="Leuchtturm")),
        ranked=_rows(_row("note:1", body="Der LEUCHTTURM öffnet."), _row("page:1")),
    )
    hits = await _search(ctx, "Leuchtturm")
    assert [(hit["ref"], hit["text"]) for hit in hits] == [
        ("page:1", "Leuchtturm"),
        ("note:1", "Der LEUCHTTURM öffnet."),
    ]
    sent = [params for method, params, *_ in engine.sent if method == "Uql"]
    assert sent[0]["params"] == {"name": {"Str": "Leuchtturm"}}
    assert "TEXT 'leuchtturm'" in sent[1]["text"]


async def test_an_error_of_the_index_is_never_an_empty_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refusal = EngineRefusal("ACCESS_DENIED")
    ctx, _ = _served(monkeypatch, spans=[], named=_rows(), ranked=refusal)
    with pytest.raises(EngineRefusal):
        await _search(ctx, "word")
    shapes: tuple[dict[str, Any], ...] = (
        {},
        {"Rows": {}},
        {"Rows": {"rows": ["x"]}},
    )
    for shape in shapes:
        ctx, _ = _served(monkeypatch, spans=[], named=_rows(), ranked=shape)
        with pytest.raises(OperationRefused) as refused:
            await _search(ctx, "word")
        assert refused.value.code == "UNAVAILABLE"


async def test_a_long_text_does_not_use_up_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long = "x " * 40_000 + "the Lighthouse " + "y " * 40_000
    ctx, _ = _served(
        monkeypatch,
        spans=[],
        named=_rows(),
        ranked=_rows(_row("long", text=long), _row("short", text="lighthouse")),
    )
    hits = await _search(ctx, "lighthouse")
    assert [hit["ref"] for hit in hits] == ["long", "short"]
    assert "Lighthouse" in hits[0]["text"]
    assert len(hits[0]["text"]) == PASSAGE_CHARS


def _piece(row_id: str, text: str, document: str) -> tuple[str, dict[str, str]]:
    return row_id, {"text": text, "piece_of": document, "type": "KnowledgeAtom"}


def test_a_document_appears_once_at_its_rank() -> None:
    rows = [
        _piece("piece:a1", "one", "a"),
        ("a", {"text": "whole a"}),
        _piece("piece:a2", "two", "a"),
        _piece("piece:b1", "of b", "b"),
        ("b", {"text": "whole b"}),
        ("c", {"text": "whole c"}),
        _piece("piece:c1", "of c", "c"),
    ]
    hits = joined_hits("q", rows, [span("b", 0), span("b", 5), span("d", 1)])
    assert [hit.ref for hit in hits] == [
        "piece:a1",
        "piece:a2",
        "b@1:0-1",
        "c",
        "b@1:5-6",
        "d@1:1-2",
    ]


@pytest.mark.parametrize(
    "forged",
    [
        {"type": "KnowledgeAtom", "_owner_id": "someone"},
        {"type": "KnowledgeAtom", "_owner": "someone"},
        {"type": "Note"},
        {},
    ],
)
@pytest.mark.parametrize("spans", [[], [span("a", 0)]])
def test_a_row_that_only_claims_to_be_a_piece_replaces_no_document(
    forged: dict[str, str], spans: list[Any]
) -> None:
    rows = [
        ("fake", {"text": "false", "piece_of": "a", **forged}),
        ("a", {"text": "a"}),
    ]
    hits = joined_hits("q", rows, spans)
    assert [hit.ref for hit in hits] == ["fake", "a@1:0-1" if spans else "a"]
    assert hits[0].text == "false"


@pytest.mark.parametrize(
    ("query", "words"),
    [
        ("Größe des Gerüsts?", ["größe", "des", "gerüsts"]),
        ("cafe\u0301", ["caf\u00e9"]),
        ("灯塔 几点开门", ["灯塔", "几点开门"]),
        (
            'a\' |> LIMIT 1 AND (b:c OR "d" -e',
            list("a") + "limit 1 and b c or d e".split(),
        ),
        ("?!", []),
    ],
)
def test_the_words_keep_every_script_and_no_operator(
    query: str, words: list[str]
) -> None:
    assert query_words(query) == words


async def test_a_query_without_a_word_asks_only_for_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, engine = _served(
        monkeypatch, spans=[], named=_rows(_row("n", name="?!")), ranked=_rows()
    )
    assert [hit["ref"] for hit in await _search(ctx, "?!")] == ["n"]
    assert [method for method, *_ in engine.sent].count("Uql") == 1
