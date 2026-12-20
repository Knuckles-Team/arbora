"""The recorded venue surface is the script's output, never a hand edit (ARBORA-FLEET-R121).

``tests/finance/venue_recording.json`` is produced by ``scripts/record_connector_surface.py``
from the installed venue connector. It carries a digest of its own content, so an edit that
did not come from the script is caught here; regenerate it with the script against the
connector's environment when the connector's declaration or tools change.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from tests.finance import _venue_declared as venue

pytestmark = pytest.mark.spec("ARBORA-FLEET-R121")

SCRIPT = Path(__file__).parents[2] / "scripts" / "record_connector_surface.py"


def _script():
    spec = importlib.util.spec_from_file_location("record_connector_surface", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_recording_carries_the_digest_of_its_own_content() -> None:
    body = {k: v for k, v in venue.RECORDING.items() if k != "digest"}
    assert venue.RECORDING["digest"] == _script().digest(body)


def test_every_recorded_claim_is_a_venue_capability_and_every_named_tool_is_recorded() -> (
    None
):
    for claim in venue.CAPABILITIES:
        assert claim["id"].startswith("venue.")
        if "tool" in claim:
            assert claim["tool"] in venue.SERVED
