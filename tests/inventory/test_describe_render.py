"""The machine description is a pure function of graph facts (ARBORA-OPS-R959.9)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from arbora.inventory.describe import (
    NONE_RECORDED,
    MachineFacts,
    facts_from_rows,
    render_machine_markdown,
)
from tests.fixtures.inventory.alpha_rows import alpha_rows

GOLDEN = Path(__file__).parents[1] / "fixtures/inventory/golden/describe-alpha.md"


@pytest.mark.spec("ARBORA-OPS-R959.9")
def test_render_matches_the_golden_file() -> None:
    text = render_machine_markdown(facts_from_rows(alpha_rows()))
    assert text == GOLDEN.read_text(encoding="utf-8")
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert "\r" not in text and all(line == line.rstrip() for line in text.split("\n"))


@pytest.mark.spec("ARBORA-OPS-R959.9")
def test_render_is_a_pure_function_of_the_facts() -> None:
    rows = alpha_rows()
    shuffled = list(rows)
    random.Random(7).shuffle(shuffled)
    assert render_machine_markdown(
        facts_from_rows(shuffled)
    ) == render_machine_markdown(facts_from_rows(rows))
    facts = facts_from_rows(rows)
    assert render_machine_markdown(facts) == render_machine_markdown(facts)
    # Sizes print by integer arithmetic: 17179869184 bytes is exactly 16.0 GiB.
    assert "| DIMM_A1 | 16.0 GiB |" in render_machine_markdown(facts)


@pytest.mark.spec("ARBORA-OPS-R959.9")
def test_empty_sections_say_none_recorded() -> None:
    facts = MachineFacts(
        iri="urn:machine:host:" + "0" * 32,
        machine={"machineName": "bare", "identityTier": "host"},
    )
    text = render_machine_markdown(facts)
    sections = [line for line in text.split("\n") if line.startswith("## ")]
    assert sections == [
        "## Processors",
        "## Memory modules",
        "## Storage devices",
        "## Network interfaces",
        "## Network bonds",
        "## Accelerators",
        "## Management controller",
        "## Observed by",
        "## Lifecycle history",
    ]
    assert text.count(NONE_RECORDED) == 9
