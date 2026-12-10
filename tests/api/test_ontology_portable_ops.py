"""The portable ontology operations over the SDK codec and the engine (ARBORA-OPS-R988.1).

The import converts the portable document with the SDK codec and admits the
Turtle through ``GraphSchema`` ``ImportOntology``; the export reads one source's
documents and converts them back. Both honour the codec's own verdicts and its
loss report unchanged, and while the pinned SDK lacks the interchange module the
operations refuse ``UNAVAILABLE`` naming it -- no local stand-in.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import ontology_portable as portable
from arbora.api.registry import Confirm, Effect, Idempotency, Verb
from arbora.pin_lag import scion_sdk as pin

DOCUMENT = "schema: kinship\nclasses: [Person]\n"
TTL = "@prefix owl: <http://www.w3.org/2002/07/owl#> ."
SHAPES = "@prefix sh: <http://www.w3.org/ns/shacl#> ."
#: The codec reports loss as a tuple of plain sentences.
LOSS = ("triple <urn:a> <urn:p> is outside the lossless subset",)


class Schema(BaseModel):
    """Stands in for the codec's frozen ``PortableSchema`` model."""

    classes: tuple[str, ...] = ()


COMMITTED = {
    "schema_version": 3,
    "graph": "g1",
    "composed_digest": "c" * 64,
    "graph_version": 9,
    "changed": True,
}
IMPORT_PARAMS = {
    "document": DOCUMENT,
    "connector": "pack:kinship",
    "ontology_iri": "https://example.org/kinship",
    "version": "1",
}
EXPORT_PARAMS = {"source_id": "admin:kinship"}

_IMPORT = next(
    op for op in portable.operations() if op.id == "ontology.portable.import"
)
_EXPORT = next(
    op for op in portable.operations() if op.id == "ontology.portable.export"
)


class CodecVerdict(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def codec_stub(
    *,
    import_verdict: str | None = None,
    export_verdict: str | None = None,
) -> Any:
    """The SDK interchange shapes arbora calls (SCION-CONNECTOR-CONTROL-R936.1)."""

    # The signatures and answer shapes of scion_sdk/ontology/interchange.py:
    # ``from_portable(document, *, lossless=False) -> TurtleConversion`` and
    # ``to_portable(turtle, *, lossless=False) -> PortableConversion``.
    def from_portable(document: str, *, lossless: bool = False) -> Any:
        assert (document, lossless) == (DOCUMENT, False)
        if import_verdict is not None:
            raise CodecVerdict(import_verdict)
        return SimpleNamespace(turtle=TTL, loss_report=LOSS)

    def to_portable(turtle: str, *, lossless: bool = False) -> Any:
        if export_verdict is not None:
            raise CodecVerdict(export_verdict)
        assert turtle == TTL and lossless is False
        return SimpleNamespace(schema=Schema(classes=("Person",)), loss_report=LOSS)

    return SimpleNamespace(from_portable=from_portable, to_portable=to_portable)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R988.1")
async def test_import_converts_then_admits_and_export_returns_the_loss_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The two operations are the row's: a plan-gated write under the engine
    # import policy's scope, and a read under the row's scope.
    assert _IMPORT.verb is Verb.WRITE and _IMPORT.effect is Effect.WRITE
    assert _IMPORT.scopes == frozenset({"security:admin"})
    assert _IMPORT.confirm is Confirm.PLAN
    assert _IMPORT.idempotency is Idempotency.KEY_REQUIRED
    assert (
        portable.NATIVE_IDEMPOTENCY["ontology.portable.import"] == "medulla:GraphSchema"
    )
    assert _EXPORT.verb is Verb.ASK and _EXPORT.effect is Effect.READ
    assert _EXPORT.scopes == frozenset({"node:read"})

    sent: list[tuple[str, dict[str, Any]]] = []

    async def engine(_c: Any, method: str, body: dict[str, Any], **_k: Any) -> Any:
        sent.append((method, body))
        if method == "GraphSchema":
            return COMMITTED
        assert method == "GraphSchemaGet" and body == {"source_id": "admin:kinship"}
        return {"ontology_ttl": TTL, "shapes_ttl": SHAPES, "graph": "g1"}

    monkeypatch.setattr(pin, "require_interchange", lambda: codec_stub())
    monkeypatch.setattr(portable, "engine_send", engine)
    context = SimpleNamespace(caller=SimpleNamespace(tenant="tenant:one"))

    imported = (await portable.handle_portable_import(context, IMPORT_PARAMS, _IMPORT))[
        "value"
    ]
    # The engine got the codec's Turtle with its digest and the caller's identity
    # fields, and the answer carries the engine's commit and the loss report as-is.
    assert sent[0][0] == "GraphSchema"
    op = sent[0][1]["op"]
    assert op["op"] == "import_ontology"
    # The portable form carries the ontology only: no shapes document.
    assert op["ontology_ttl"] == TTL and op["shapes_ttl"] is None
    assert op["content_digest"] == hashlib.sha256(TTL.encode("utf-8")).hexdigest()
    assert op["connector"] == "pack:kinship"
    assert op["ontology_iri"] == "https://example.org/kinship"
    assert op["version"] == "1"
    assert imported["composed_digest"] == COMMITTED["composed_digest"]
    assert imported["loss_report"] == list(LOSS)

    exported = (await portable.handle_portable_export(context, EXPORT_PARAMS, _EXPORT))[
        "value"
    ]
    assert exported == {"schema": {"classes": ["Person"]}, "loss_report": list(LOSS)}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R988.1")
@pytest.mark.parametrize(
    "verdict",
    ["ONTOLOGY_CODEC_INVALID", "ONTOLOGY_CODEC_UNSUPPORTED", "ONTOLOGY_CODEC_LOSSY"],
)
async def test_codec_verdicts_pass_through_unchanged(
    monkeypatch: pytest.MonkeyPatch, verdict: str
) -> None:
    async def engine(_c: Any, _m: str, _b: dict[str, Any], **_k: Any) -> Any:
        raise AssertionError("the codec verdict must refuse before the engine call")

    monkeypatch.setattr(
        pin, "require_interchange", lambda: codec_stub(import_verdict=verdict)
    )
    monkeypatch.setattr(portable, "engine_send", engine)
    context = SimpleNamespace(caller=SimpleNamespace(tenant="tenant:one"))
    with pytest.raises(OperationRefused) as refused:
        await portable.handle_portable_import(context, IMPORT_PARAMS, _IMPORT)
    assert refused.value.code == verdict


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R988.1")
async def test_the_pinned_sdk_refuses_naming_the_missing_codec() -> None:
    # PIN-LAG: remove after the re-pin that carries scion_sdk.ontology.interchange.
    context = SimpleNamespace(caller=SimpleNamespace(tenant="tenant:one"))
    with pytest.raises(OperationRefused) as refused:
        await portable.handle_portable_import(context, IMPORT_PARAMS, _IMPORT)
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details["missing"] == pin.INTERCHANGE_SYMBOL
    with pytest.raises(OperationRefused) as refused:
        await portable.handle_portable_export(context, EXPORT_PARAMS, _EXPORT)
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details["missing"] == pin.INTERCHANGE_SYMBOL
