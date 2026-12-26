"""Request identity names tenant graphs and refuses unverified actors."""

from __future__ import annotations

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.security.actor_context import ActorContext, SessionUse
from arbora.security.request_identity import (
    ensure_correlation_id,
    tenant_graph_name,
    validate_carrier_claims,
)


@pytest.mark.parametrize(
    ("tenant", "graph"),
    [
        (None, "__commons__"),
        ("", "__commons__"),
        ("acme", "tenant__acme____commons__"),
        # Each other sign is written out, so no two tenants share a graph.
        ("Acme Corp", "tenant__Acme-20Corp____commons__"),
        ("acme_corp", "tenant__acme-5fcorp____commons__"),
        ("!!", "tenant__-21-21____commons__"),
    ],
)
def test_tenant_graph_name(tenant: str | None, graph: str) -> None:
    assert tenant_graph_name(tenant) == graph


def test_correlation_id_is_stable_within_a_context() -> None:
    assert ensure_correlation_id() == ensure_correlation_id()


def test_carrier_claims_missing_fields_refuse() -> None:
    with pytest.raises((PermissionError, ValueError)):
        validate_carrier_claims({"sub": "x"})


def test_unauthenticated_actor_cannot_mint_a_session() -> None:
    from arbora.security.request_identity import mint_graph_session

    with pytest.raises(PermissionError):
        mint_graph_session(
            ActorContext(actor_id="x", authenticated=False, used_by=SessionUse.REQUEST),
            RuntimeConfig(),
        )


@pytest.mark.spec("ARBORA-HOST-R045")
def test_nothing_in_arbora_spells_the_name_of_a_tenant_graph_itself() -> None:
    """The engine's client makes these names, for arbora without a sign-in too."""
    from pathlib import Path

    import arbora
    from arbora.security import anonymous

    sources = Path(arbora.__file__).parent.rglob("*.py")
    assert [str(p) for p in sources if "tenant__" in p.read_text("utf-8")] == []
    assert anonymous.TENANT == "local"
