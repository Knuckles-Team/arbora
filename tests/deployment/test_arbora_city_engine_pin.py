"""The arbora-city engine is the version the package pins (ARBORA-DEPLOY-R019.2)."""

from __future__ import annotations

import pytest

from arbora.deployment.arbora_city import resolve_engine
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal


@pytest.mark.spec("ARBORA-DEPLOY-R019.2")
def test_arbora_city_refuses_an_engine_that_differs_from_the_lock() -> None:
    assert resolve_engine(pinned="3.3.5", installed="3.3.5") == "3.3.5"
    with pytest.raises(ArboraCityPrincipalRefusal) as refused:
        resolve_engine(pinned="3.3.5", installed="3.3.3")
    assert refused.value.code == "ARBORA_CITY_ENGINE_VERSION_MISMATCH"
    assert "3.3.3" in str(refused.value) and "3.3.5" in str(refused.value)
    # No pin at all is a refusal too: a different engine never starts silently.
    with pytest.raises(ArboraCityPrincipalRefusal):
        resolve_engine(pinned="", installed="3.3.5")
