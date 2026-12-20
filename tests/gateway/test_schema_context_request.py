"""Tests for the schema-context request model
(ARBORA-DATA-MARKET-R005, GDM-02; SC-01 in
``specs/data-and-market-projections/test-spec.md``).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from arbora.api.domain.gateway.schemas.schema_context import SchemaContextRequest


def _valid_payload() -> dict[str, object]:
    return {
        "source_id": "sample_app",
        "schema": "public",
        "object": "customer",
        "intent": "definition",
    }


def test_request_accepts_a_valid_payload() -> None:
    request = SchemaContextRequest.model_validate(_valid_payload())
    assert request.source_id == "sample_app"
    assert request.schema_name == "public"
    assert request.depth == 0
    assert request.limit == 20


def test_request_rejects_unknown_intent() -> None:
    payload = _valid_payload() | {"intent": "delete"}
    with pytest.raises(ValidationError):
        SchemaContextRequest.model_validate(payload)


def test_request_rejects_oversized_limit() -> None:
    payload = _valid_payload() | {"limit": 101}
    with pytest.raises(ValidationError):
        SchemaContextRequest.model_validate(payload)


def test_request_rejects_oversized_depth() -> None:
    payload = _valid_payload() | {"depth": 4}
    with pytest.raises(ValidationError):
        SchemaContextRequest.model_validate(payload)


def test_request_rejects_unknown_field() -> None:
    payload = _valid_payload() | {"unexpected": "value"}
    with pytest.raises(ValidationError):
        SchemaContextRequest.model_validate(payload)
