"""The Markdown description is a pure function of the facts (ARBORA-OPS-R959.9)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from arbora.inventory.describe import (
    NONE_RECORDED,
    facts_from_rows,
    render_machine_markdown,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R959.9")

FIXTURES = Path(__file__).parent.parent / "fixtures" / "inventory"


def _rows() -> list[dict[str, object]]:
    return json.loads((FIXTURES / "describe-alpha-rows.json").read_text("utf-8"))


def test_render_matches_the_golden_file() -> None:
    text = render_machine_markdown(facts_from_rows(_rows()))
    golden = (FIXTURES / "golden" / "describe-alpha.md").read_text("utf-8")
    assert text == golden
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert "\r" not in text and not any(
        line != line.rstrip() for line in text.split("\n")
    )
    # A byte value prints in GiB with one decimal by integer arithmetic.
    assert "| Memory | 128.0 GiB |" in text and "465.7 GiB" in text


def test_render_is_a_pure_function_of_the_facts() -> None:
    rows = _rows()
    first = render_machine_markdown(facts_from_rows(rows))
    # Row order never changes the text; neither does a second render.
    assert render_machine_markdown(facts_from_rows(list(reversed(rows)))) == first
    assert render_machine_markdown(facts_from_rows(rows)) == first
    # Triples fold the same as mappings.
    triples = [(row["s"], row["p"], row["o"]) for row in rows]
    assert render_machine_markdown(facts_from_rows(triples)) == first
    # The sections follow their fixed order.
    headings = [line for line in first.split("\n") if line.startswith("## ")]
    assert headings == [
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


def test_empty_sections_say_none_recorded() -> None:
    facts = facts_from_rows(_rows())
    bare = render_machine_markdown(replace(facts, processors=(), observers=()))
    assert bare.count(NONE_RECORDED) == 3
    assert "## Processors\n\nNone recorded.\n" in bare
    with pytest.raises(ValueError):
        facts_from_rows([])
