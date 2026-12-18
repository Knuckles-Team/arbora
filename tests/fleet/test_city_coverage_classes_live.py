"""Every city coverage anchor names a class the installed engine's ontology declares (ARBORA-FLEET-R131)."""

from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import Path

import pytest

MANIFEST = Path(__file__).parent / "fixtures" / "city_coverage_manifest.json"
CORE = "https://knuckles-team.github.io/ontology/core#"


def _anchors(node: object) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("classAnchors", "capabilityAnchors"):
                found.update(str(item) for item in value)
            else:
                found |= _anchors(value)
    elif isinstance(node, list):
        for item in node:
            found |= _anchors(item)
    return found


_PREFIX = re.compile(r"^@prefix\s+([\w-]*):\s*<([^>]+)>\s*\.", re.MULTILINE)
_SUBJECT = re.compile(r"^([\w-]*):([\w-]+)\s+a\s", re.MULTILINE)


def _engine_terms() -> set[str]:
    """The IRIs the engine's ontology files declare as subjects."""
    served: set[str] = set()
    for entry in resources.files("medulla.ontology").iterdir():
        if not entry.name.endswith(".ttl") or ".shapes." in entry.name:
            continue
        text = entry.read_text(encoding="utf-8")
        prefixes = dict(_PREFIX.findall(text))
        served.update(
            prefixes[prefix] + name
            for prefix, name in _SUBJECT.findall(text)
            if prefix in prefixes
        )
    return served


@pytest.mark.spec("ARBORA-FLEET-R131")
def test_every_anchor_is_a_live_class() -> None:
    anchors = _anchors(json.loads(MANIFEST.read_text(encoding="utf-8")))
    served = _engine_terms()
    assert anchors, "the manifest names no anchor"
    assert sorted(anchors - served) == []
    # The two host classes the engine retired anchor at the machine class.
    assert CORE + "Machine" in anchors
    assert not {CORE + "Host", CORE + "InfrastructureHost"} & anchors
