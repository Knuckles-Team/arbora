"""Code explanation reads (ARBORA-OPS-R986).

The engine holds each explanation: its steps with their source spans, the artifact and the
execution notes, which are persisted facts and never model reasoning. Arbora forwards the engine
reads ``CodeExplanationRead`` and ``CodeExplanationNotes`` as the verified caller, fetches no
external URL and generates nothing. A query digest or repository revision that does not match the
stored explanation refuses ``STALE_REVISION``; a source span the caller may not read is removed by
the engine and the step reads ``denied``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field, ValidationError

from arbora.api.errors import EngineRefusal
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import OpSpec

SCOPE = "kg:read"
READ_METHOD = "CodeExplanationRead"
NOTES_METHOD = "CodeExplanationNotes"
_DIGEST = Field(min_length=1, max_length=256)


class ExplanationGetParams(Params):
    query_digest: str = _DIGEST
    repository_revision: str = _DIGEST


class ExplanationNotesParams(Params):
    query_digest: str = _DIGEST
    after_sequence: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=200)


class SourceSpan(Params):
    file_ref: str = Field(min_length=1)
    start_line: int = Field(ge=0)
    end_line: int = Field(ge=0)
    source_revision: str = Field(min_length=1)


class ExplanationStep(Params):
    step_index: int = Field(ge=0)
    title: str
    #: ``denied`` when the engine removed a span the caller may not read.
    source_span: SourceSpan | Literal["denied"]


class ExplanationArtifact(Params):
    artifact_ref: str = Field(min_length=1)
    digest: str = Field(min_length=1)
    manifest: dict[str, Any]


class NoteSequence(Params):
    first: int = Field(ge=0)
    last: int = Field(ge=0)


class CodeExplanation(Params):
    query_digest: str
    repository_revision: str
    steps: list[ExplanationStep]
    artifact: ExplanationArtifact
    note_sequence: NoteSequence


class ExplanationNote(Params):
    sequence: int = Field(ge=0)
    correction_of: int | None = Field(default=None, ge=0)
    text: str
    provenance_ref: str = Field(min_length=1)


class ExplanationNotesPage(Params):
    notes: list[ExplanationNote]
    next_sequence: int | None = Field(default=None, ge=0)


class ExplanationResult(Params):
    value: CodeExplanation


class ExplanationNotesResult(Params):
    value: ExplanationNotesPage


def _checked(model: type[Params], answer: Any, what: str) -> dict[str, Any]:
    if not isinstance(answer, Mapping):
        raise unavailable(f"the engine {what} is missing")
    try:
        return model.model_validate(dict(answer)).model_dump(mode="json")
    except ValidationError:
        raise unavailable(f"the engine {what} is missing a field") from None


async def handle_code_explanations_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    answer = await engine_send(
        context,
        READ_METHOD,
        {
            "request": {
                "tenant": str(context.caller.tenant),
                "query_digest": params["query_digest"],
                "repository_revision": params["repository_revision"],
            }
        },
    )
    explanation = _checked(CodeExplanation, answer, "explanation")
    if (
        explanation["query_digest"] != params["query_digest"]
        or explanation["repository_revision"] != params["repository_revision"]
    ):
        raise EngineRefusal("STALE_REVISION")
    return {"value": explanation}


async def handle_code_explanations_notes(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    answer = await engine_send(
        context,
        NOTES_METHOD,
        {
            "request": {
                "tenant": str(context.caller.tenant),
                "query_digest": params["query_digest"],
                "after_sequence": params.get("after_sequence", 0),
                "limit": params.get("limit", 100),
            }
        },
    )
    page = _checked(ExplanationNotesPage, answer, "notes page")
    page["notes"] = sorted(page["notes"], key=lambda note: note["sequence"])
    return {"value": page}


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.code_explanations"
    return (
        build_read_op(
            op_id="code.explanations.get",
            summary="Read the stored explanation of one code question",
            examples=("show the explanation of this code question",),
            params=ExplanationGetParams,
            result=ExplanationResult,
            handler=f"{module}.handle_code_explanations_get",
            scope=SCOPE,
        ),
        build_read_op(
            op_id="code.explanations.notes",
            summary="Read the execution notes of one code explanation",
            examples=("show the notes of this code explanation",),
            params=ExplanationNotesParams,
            result=ExplanationNotesResult,
            handler=f"{module}.handle_code_explanations_notes",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "handle_code_explanations_get",
    "handle_code_explanations_notes",
    "operations",
    "specs",
]
