"""Code explanation reads (ARBORA-OPS-R986).

``code.explanations.get`` and ``code.explanations.notes`` forward the engine
reads ``CodeExplanationRead`` and ``CodeExplanationNotes`` as the verified
caller. The engine owns the stored explanation, removes any source span the
caller may not read (the step then reads ``denied``) and orders the notes.
Notes are execution notes persisted in the graph, never model reasoning.
Arbora fetches no external URL and generates nothing.

PIN-LAG (MEDULLA-MEDIA-VOCAB-R001.103): the pinned engine lacks both reads, so
each refuses ``UNAVAILABLE`` until the re-pin.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field, ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import OpSpec

SCOPE = "kg:read"
READ_METHOD = "CodeExplanationRead"
NOTES_METHOD = "CodeExplanationNotes"

_REF = Field(min_length=1, max_length=256)


class ExplanationGetParams(Params):
    query_digest: str = _REF
    repository_revision: str = _REF


class ExplanationNotesParams(Params):
    query_digest: str = _REF
    after_sequence: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=200)


class SourceSpan(Params):
    file_ref: str
    start_line: int = Field(ge=0)
    end_line: int = Field(ge=0)
    source_revision: str


class Step(Params):
    step_index: int = Field(ge=0)
    title: str
    source_span: SourceSpan | Literal["denied"]


class ExplanationArtifact(Params):
    artifact_ref: str
    digest: str
    manifest: dict[str, Any]


class NoteSequence(Params):
    first: int = Field(ge=0)
    last: int = Field(ge=0)


class Explanation(Params):
    query_digest: str
    repository_revision: str
    steps: list[Step]
    artifact: ExplanationArtifact
    note_sequence: NoteSequence


class Note(Params):
    sequence: int = Field(ge=0)
    correction_of: int | None = Field(ge=0)
    text: str
    provenance_ref: str


class NotesPage(Params):
    notes: list[Note]
    next_sequence: int | None = Field(ge=0)


class ExplanationResult(Params):
    value: dict[str, Any]


def _checked(model: type[Params], answer: Any) -> Params:
    try:
        return model.model_validate(answer)
    except ValidationError:
        raise unavailable("engine code explanation malformed") from None


async def handle_code_explanations_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The stored explanation; a digest or revision that does not match is stale."""
    answer = await engine_send(
        context,
        READ_METHOD,
        {
            "request": {
                "query_digest": params["query_digest"],
                "repository_revision": params["repository_revision"],
            }
        },
    )
    explanation = _checked(Explanation, answer)
    assert isinstance(explanation, Explanation)
    if (
        explanation.query_digest != params["query_digest"]
        or explanation.repository_revision != params["repository_revision"]
    ):
        raise OperationRefused("STALE_REVISION", {"field": "repository_revision"})
    return {"value": explanation.model_dump(mode="json")}


async def handle_code_explanations_notes(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Execution notes after a sequence, in ascending order, one page at a time."""
    answer = await engine_send(
        context,
        NOTES_METHOD,
        {
            "request": {
                "query_digest": params["query_digest"],
                "after_sequence": params["after_sequence"],
                "limit": params["limit"],
            }
        },
    )
    page = _checked(NotesPage, answer)
    assert isinstance(page, NotesPage)
    sequences = [note.sequence for note in page.notes]
    if (
        sequences != sorted(set(sequences))
        or any(n <= params["after_sequence"] for n in sequences)
        or len(sequences) > params["limit"]
    ):
        raise unavailable("engine notes out of order")
    return {"value": page.model_dump(mode="json")}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.code_explanations"
    return (
        build_read_op(
            op_id="code.explanations.get",
            summary="Read the stored explanation of a code query",
            examples=("show the explanation of this code query",),
            params=ExplanationGetParams,
            result=ExplanationResult,
            handler=f"{module}.handle_code_explanations_get",
            scope=SCOPE,
        ),
        build_read_op(
            op_id="code.explanations.notes",
            summary="Read the execution notes of a code explanation",
            examples=("show the notes of this code explanation",),
            params=ExplanationNotesParams,
            result=ExplanationResult,
            handler=f"{module}.handle_code_explanations_notes",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "ExplanationGetParams",
    "ExplanationNotesParams",
    "handle_code_explanations_get",
    "handle_code_explanations_notes",
    "operations",
    "specs",
]
