"""The ranked text search every retrieval joins with the exact one (ARBORA-OPS-R021.2.3).

The engine's text index ranks the rows by the words of the query, in any language, and
admits only rows the caller reads. A second read finds the rows with the query as their
complete title or name. The exact search adds the byte range of a phrase in a document.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from typing import Any

from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.ops.retrieval import RetrievalHit

#: Rows one ranked read returns.
MAX_RANKED = 20
#: Characters of a row's text that one hit carries.
PASSAGE_CHARS = 1200
#: The fields the engine's text index reads; the first one a row has is its text.
TEXT_FIELDS = (
    "text",
    "content",
    "body",
    "description",
    "summary",
    "title",
    "name",
)
#: The type of the pieces an ingest cuts a document into.
PIECE_TYPE = "KnowledgeAtom"
#: What the engine puts on every row a person writes, and never on a piece of a document.
OWNER_FIELDS = ("_owner_id", "_owner")
_FIELDS = f"RETURN {', '.join((*TEXT_FIELDS, 'piece_of', 'type', *OWNER_FIELDS))}"

Row = tuple[str, Mapping[str, Any]]


def query_words(query: str) -> list[str]:
    """The words of ``query`` without the operators of the index's query language.

    Only ASCII punctuation goes, so letters and marks of every script stay.
    """
    text = unicodedata.normalize("NFC", query).lower()
    return "".join(
        char if ord(char) > 127 or char.isalnum() else " " for char in text
    ).split()


async def _read(context: Any, request: dict[str, Any]) -> list[Row]:
    answer = await engine_send(context, "Uql", request)
    body = answer.get("Rows") if isinstance(answer, Mapping) else None
    rows = body.get("rows") if isinstance(body, Mapping) else None
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        raise unavailable("engine result malformed")
    return [(str(row["id"]), row.get("provenance") or {}) for row in rows]


async def ranked_rows(
    context: Any, query: str, *, label: str = "", limit: int = MAX_RANKED
) -> list[Row]:
    """The rows the query names, then the rows its words rank; a refusal is passed on.

    ``label`` is a constant of the caller, never request text.
    """
    source = f"MATCH (:{label})" if label else "MATCH ()"
    first = f"LIMIT {limit} |> {_FIELDS}"
    named = await _read(
        context,
        {
            "text": f"{source} WHERE title = $name OR name = $name |> {first}",
            "params": {"name": {"Str": query.strip()}},
        },
    )
    words = " ".join(query_words(query))
    if not words:
        return named
    # The words hold no quote, so the literal can not end early.
    return named + await _read(
        context, {"text": f"{source} |> TEXT '{words}' |> {first}", "params": {}}
    )


def _passage(fields: Mapping[str, Any], words: Sequence[str]) -> str:
    """The part of the row's text around the first word of the query it holds."""
    text = next((str(fields[key]) for key in TEXT_FIELDS if fields.get(key)), "")
    if len(text) <= PASSAGE_CHARS:
        return text
    lowered = text.lower()
    found = [at for at in (lowered.find(word) for word in words) if at >= 0]
    start = max(0, min(found, default=0) - PASSAGE_CHARS // 4)
    return text[start : start + PASSAGE_CHARS]


def _document(row_id: str, fields: Mapping[str, Any]) -> str:
    """The document a row stands for: of a true piece its document, else the row itself.

    A person can write ``piece_of`` on an own row; such a row must not replace the document.
    """
    owned = any(fields.get(key) is not None for key in OWNER_FIELDS)
    if owned or fields.get("type") != PIECE_TYPE:
        return row_id
    return str(fields.get("piece_of") or row_id)


def _once(
    rows: Iterable[Row], exact: Set[str]
) -> Iterator[tuple[str, str, Mapping[str, Any]]]:
    """``(row, document, fields)`` of the rows that say nothing a better row has said.

    A piece and its document are one document: the one that ranks first stays, and further
    pieces beside a piece. Of a document in ``exact`` only the first row stays.
    """
    whole: set[str] = set()
    cut: set[str] = set()
    for row_id, fields in rows:
        document = _document(row_id, fields)
        if whole & {row_id, document} or row_id in cut:
            continue
        whole.add(document if document in exact else row_id)
        cut.add(document)
        yield row_id, document, fields


def joined_hits(
    query: str,
    rows: Iterable[Row],
    spans: Sequence[Mapping[str, Any]],
) -> tuple[RetrievalHit, ...]:
    """Ranked rows and exact spans as one list in rank order, each document once.

    A document with an exact match is given by its spans: the first at the rank of the
    document, the others after all ranked rows.
    """
    words = query_words(query)
    first_spans: dict[str, Mapping[str, Any]] = {}
    for span in spans:
        first_spans.setdefault(str(span["document_id"]), span)
    hits: list[RetrievalHit] = []
    for row_id, document, fields in _once(rows, frozenset(first_spans)):
        exact = first_spans.pop(document, None)
        hits.append(
            span_hit(exact) if exact else _text_hit(row_id, _passage(fields, words))
        )
    given = {hit.ref for hit in hits}
    rest = (hit for hit in map(span_hit, spans) if hit.ref not in given)
    return (*hits, *rest)


def _text_hit(ref: str, text: str) -> RetrievalHit:
    # Budget accounting only: one token per four bytes, never a ranking input.
    return RetrievalHit(
        ref=ref, text=text, tokens=max(1, (len(text.encode()) + 3) // 4)
    )


def span_hit(span: Mapping[str, Any]) -> RetrievalHit:
    """One exact match with the byte range it has in its document."""
    return _text_hit(
        f"{span['document_id']}@{span['document_revision']}"
        f":{span['match_start']}-{span['match_end']}",
        str(span["context_text"]),
    )
