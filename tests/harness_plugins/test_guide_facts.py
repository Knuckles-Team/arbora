"""The guide pages and the usage skills say the same thing (ARBORA-HARNESS-PLUGINS-R026)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from arbora.api.ops.registry_factory import get_registry

ROOT = Path(__file__).resolve().parents[2] / "arbora"
FACTS = tomllib.loads((ROOT / "harness_plugins" / "guide_facts.toml").read_text())[
    "fact"
]


def _skill(name: str) -> str:
    return (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R026")
def test_every_shared_fact_is_in_the_skill_and_is_a_served_shape() -> None:
    registry = get_registry()
    ids = [fact["id"] for fact in FACTS]
    assert len(ids) == len(set(ids))
    for fact in FACTS:
        assert fact["text"] in _skill(fact["skill"]), fact["id"]
        if fact.get("served"):
            match = re.match(r"(\w+)\((op|intent)=\"([\w. ]+)\"", fact["text"])
            assert match, fact["id"]
            tool, key, value = match.groups()
            if key == "op":
                assert registry.get(value) is not None, value
                op = registry.get(value)
                assert tool == "find" or op is not None
