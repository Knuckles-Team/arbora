"""One helper names the contract of every ingest binding (main repair, no spec row)."""

from __future__ import annotations

import pytest
from scion_sdk.ingest import IngestBinding

from arbora.core.ingest_contract import binding_contract


def test_the_contract_digest_is_never_empty_and_follows_the_declaration() -> None:
    iri, held = binding_contract("web-mcp", {"schema_mappings": {"Document": {}}})
    _, other = binding_contract("web-mcp", {"schema_mappings": {}})
    _, absent = binding_contract("web-mcp", None)
    assert iri == "contract:web-mcp"
    assert len({held, other, absent}) == 3 and all(
        len(d) == 64 for d in (held, other, absent)
    )
    IngestBinding(
        connector="web-mcp", stream="pages", contract_iri=iri, contract_digest=held
    )
    with pytest.raises(ValueError):
        IngestBinding(
            connector="web-mcp", stream="pages", contract_iri=iri, contract_digest=""
        )
