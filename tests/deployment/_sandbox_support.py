"""Shared stack probes for the sandbox tests: the process edges answer, nothing else is stubbed."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from arbora.deployment.sandbox import StackProbes

MANIFEST_PATH = (
    Path(__file__).resolve().parents[1]
    / "fleet"
    / "fixtures"
    / "city_coverage_manifest.json"
)


#: The teardown proof of a stack whose launcher started no real process.
#:
#: A test that launches through a fake launcher owns no real process or port, so
#: the host's own listeners (another sandbox, a concurrent suite) never decide it.
NOTHING_REMAINS = (lambda pid: False, lambda port: False)


def city_manifest() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return document


def healthy_probes(**overrides: Any) -> StackProbes:
    """Probes of a stack whose every listener, connector and route answers correctly."""
    manifest = city_manifest()
    fields: dict[str, Any] = {
        "listening": lambda port: True,
        "fetch": lambda url: (200, '<div id="root"></div>'),
        "browse": lambda url, origin, body: (200, ""),
        "run": lambda command, environment: 0,
        "manifest": lambda: manifest,
        "catalog_tools": lambda url: {
            f"fixture-{role['key']}": 1 for role in manifest["roles"]
        },
        "fixture_mode": lambda entry: True,
        "covered": lambda manifest, profile: None,
        "timeout_s": 0.0,
        "pause_s": 0.0,
    }
    return StackProbes(**{**fields, **overrides})
