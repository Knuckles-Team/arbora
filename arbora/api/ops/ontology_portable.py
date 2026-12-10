"""The portable ontology operations (ARBORA-OPS-R988.1).

``ontology.portable.import`` converts a portable JSON or YAML schema document
with the SDK interchange codec (:mod:`scion_sdk.ontology.interchange`,
SCION-CONNECTOR-CONTROL-R936.1) and admits the Turtle it produces through the
engine ``GraphSchema`` ``ImportOntology`` op; ``ontology.portable.export``
reads one schema source's stored documents through ``GraphSchemaGet`` and
converts them back. The codec is the only converter: no codec code lives here,
and while the pinned SDK lacks the module both operations refuse ``UNAVAILABLE``
naming it (:func:`arbora.pin_lag.scion_sdk.require_interchange`).

The codec's own verdicts (``ONTOLOGY_CODEC_INVALID``,
``ONTOLOGY_CODEC_UNSUPPORTED``, ``ONTOLOGY_CODEC_LOSSY``) and the engine's
codes pass through unchanged, and the codec's loss report is returned exactly
as the codec produced it.

Calling convention of the SDK codec (``scion_sdk/ontology/interchange.py``):
``from_portable(document, *, lossless=False)`` answers a ``TurtleConversion``
carrying ``turtle`` and ``loss_report``; ``to_portable(turtle, *,
lossless=False)`` answers a ``PortableConversion`` carrying ``schema`` (a
``PortableSchema`` model) and ``loss_report``. The portable form carries the
ontology only: the import admits no shapes document and the export converts
the stored ontology Turtle.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send
from arbora.api.registry import Confirm, OpSpec, Verb

#: The engine policy of ``ImportOntology`` (the ``GraphSchema`` admin write).
IMPORT_SCOPE = "security:admin"
#: The row's read scope for the export operation.
EXPORT_SCOPE = "node:read"

#: The closed codec verdicts; anything else the codec raises is not a refusal
#: arbora invents, so it stays an internal failure the pipeline records.
_CODEC_CODES = frozenset(
    {"ONTOLOGY_CODEC_INVALID", "ONTOLOGY_CODEC_LOSSY", "ONTOLOGY_CODEC_UNSUPPORTED"}
)


class PortableImportParams(Params):
    """The portable document plus the engine's import identity fields."""

    document: str = Field(min_length=1)
    connector: str = Field(min_length=1, max_length=128)
    ontology_iri: str = Field(min_length=1, max_length=512)
    version: str = Field(min_length=1, max_length=64)
    expected_prior_revision: int | None = Field(default=None, ge=0)


class PortableExportParams(Params):
    """One schema source of the request graph."""

    source_id: str = Field(min_length=1, max_length=512)


class PortableResult(Params):
    value: dict[str, Any]


def _codec_field(conversion: Any, name: str) -> Any:
    """One field of a codec conversion, attribute or mapping, never defaulted."""
    if isinstance(conversion, Mapping):
        if name in conversion:
            return conversion[name]
    else:
        value = getattr(conversion, name, None)
        if value is not None:
            return value
    raise OperationRefused(
        "UNAVAILABLE", {"reason": f"the codec answer carries no {name}"}
    )


def _codec_call(call: Any, *args: Any) -> Any:
    """One codec entry point; the codec's own verdicts pass through unchanged."""
    try:
        return call(*args)
    except Exception as exc:
        # The codec's verdicts are its own: anything the codec raises carrying a
        # codec verdict code passes through; every other exception re-raises.
        code = getattr(exc, "code", None)
        if code in _CODEC_CODES:
            raise OperationRefused(code, {"code": code}) from exc
        raise


async def handle_portable_import(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Convert with the SDK codec, then admit the Turtle through ``GraphSchema``."""
    from arbora.pin_lag.scion_sdk import PinLagUnavailable, require_interchange

    try:
        codec = require_interchange()
    except PinLagUnavailable as missing:
        raise OperationRefused("UNAVAILABLE", {"missing": missing.missing}) from missing
    request = PortableImportParams.model_validate(dict(params))
    converted = _codec_call(codec.from_portable, request.document)
    ontology_ttl = _codec_field(converted, "turtle")
    loss_report = list(_codec_field(converted, "loss_report"))
    if not isinstance(ontology_ttl, str) or not ontology_ttl:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the codec produced no ontology Turtle"}
        )
    committed = await engine_send(
        context,
        "GraphSchema",
        {
            "op": {
                "op": "import_ontology",
                "connector": request.connector,
                "content_digest": hashlib.sha256(
                    ontology_ttl.encode("utf-8")
                ).hexdigest(),
                "expected_prior_revision": request.expected_prior_revision,
                "ontology_iri": request.ontology_iri,
                "ontology_ttl": ontology_ttl,
                "shapes_ttl": None,
                "version": request.version,
            }
        },
        idempotent=True,
    )
    return {
        "value": {
            **(committed if isinstance(committed, Mapping) else {}),
            "loss_report": loss_report,
        }
    }


def _stored_turtle(documents: Any) -> str:
    """The stored ontology Turtle of a schema view; UNAVAILABLE when there is none."""
    if not isinstance(documents, Mapping):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the engine returned a malformed schema view"}
        )
    turtle = documents.get("ontology_ttl")
    if not isinstance(turtle, str) or not turtle:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "the engine holds no ontology Turtle"}
        )
    return turtle


async def handle_portable_export(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Read one source's stored documents and convert them back with the codec."""
    from arbora.pin_lag.scion_sdk import PinLagUnavailable, require_interchange

    try:
        codec = require_interchange()
    except PinLagUnavailable as missing:
        raise OperationRefused("UNAVAILABLE", {"missing": missing.missing}) from missing
    request = PortableExportParams.model_validate(dict(params))
    documents = await engine_send(
        context, "GraphSchemaGet", {"source_id": request.source_id}
    )
    conversion = _codec_call(codec.to_portable, _stored_turtle(documents))
    schema = _codec_field(conversion, "schema")
    return {
        "value": {
            "schema": schema.model_dump(mode="json"),
            "loss_report": list(_codec_field(conversion, "loss_report")),
        }
    }


#: The import replays under the engine method that holds the schema record.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"ontology.portable.import": "medulla:GraphSchema"}
)


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            verb=Verb.WRITE,
            op_id="ontology.portable.import",
            summary="Import a portable JSON or YAML ontology as an engine revision",
            examples=("import this portable ontology",),
            params=PortableImportParams,
            result=PortableResult,
            handler=f"{__name__}.handle_portable_import",
            scope=IMPORT_SCOPE,
            confirm=Confirm.PLAN,
        ),
        build_read_op(
            op_id="ontology.portable.export",
            summary="Export one schema source in the portable ontology form",
            examples=("export this schema source portably",),
            params=PortableExportParams,
            result=PortableResult,
            handler=f"{__name__}.handle_portable_export",
            scope=EXPORT_SCOPE,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "handle_portable_export",
    "handle_portable_import",
    "operations",
    "specs",
]
