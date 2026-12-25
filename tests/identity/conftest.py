"""Fixtures for the arbora-city principals."""

from __future__ import annotations

import pytest

from arbora.identity.arbora_city_principal import (
    ArboraCityPrincipal,
    mint_arbora_city_principals,
)
from tests.identity._federated_fixture import (  # noqa: F401
    fed_readerless,
    fed_world,
)


@pytest.fixture
def two_arbora_city_tenants() -> tuple[ArboraCityPrincipal, ArboraCityPrincipal]:
    """An operator in ``arbora-city-a`` and a viewer in ``arbora-city-b``.

    The pair is the cross-tenant probe: each principal resolves to its own
    tenant only, and a client built from one never names the other's tenant.
    """
    first, second = mint_arbora_city_principals(
        [("operator", "arbora-city-a"), ("viewer", "arbora-city-b")],
        profile="arbora-city",
        bind_host="127.0.0.1",
    )
    return first, second
