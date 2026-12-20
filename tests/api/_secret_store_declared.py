"""What the secret store connector declares (test data): its recorded ``secrets.*`` claims.

Read from ``secret_store_recording.json``, which ``scripts/record_connector_surface.py``
writes from the connector; never edited by hand (``tests/finance/test_venue_recording.py``
holds the digest check for every recording).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.fleet.declarations import Declarations

RECORDING: dict[str, Any] = json.loads(
    (Path(__file__).parent / "secret_store_recording.json").read_text(encoding="utf-8")
)
SERVER = "secret-store-mcp"
CAPABILITIES: list[dict[str, Any]] = RECORDING["capabilities"]
SERVED: dict[str, dict[str, list[str]]] = RECORDING["served"]


def declarations() -> Declarations:
    """The captured, admitted declaration of the secret store connector."""
    held = Declarations()
    held.remember(SERVER, {"capabilities": CAPABILITIES})
    held.remember_deployed(SERVER, DeployedPack(1, "c" * 64, {}))
    return held
