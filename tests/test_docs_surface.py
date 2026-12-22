"""Public Arbora documentation and Pages contracts."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_readme_uses_the_public_title_and_exact_section_order() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    headings = [line for line in readme.splitlines() if line.startswith("## ")]

    # Title-case section headings are the standardized public front door;
    # the shared `public-surface` pre-commit gate accepts this README as is.
    assert readme.startswith("# Arbora\n")
    assert headings == [
        "## Overview",
        "## Key Capabilities",
        "## Documentation",
        "## Architecture",
        "## Quick Start",
        "## Contributing",
        "## License",
    ]
    assert "docs/assets/runtime-architecture.svg" in readme
    assert "runtime-architecture.mmd" not in readme


def test_architecture_names_each_supported_ecosystem_entrypoint() -> None:
    architecture = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")

    for entrypoint in (
        "Overstory",
        "Tuig",
        "Axil",
        "Meristem",
        "Medulla",
        "Messaging channels",
        "MCP",
        "REST",
        "A2A",
    ):
        assert entrypoint in architecture
    assert "conversational ACP chat remains an explicit contract gap" in architecture
    assert "Meristem holds no adapters or router" in architecture


@pytest.mark.spec("ARBORA-OPS-R030")
def test_pages_calls_the_shared_workflow_with_its_one_input() -> None:
    pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")

    # Knuckles-Team/pipelines is the one sanctioned exception to this repo's
    # immutable-pin policy: every consumer references it at `main`, never a
    # commit SHA or tag, so pipeline fixes land automatically.
    assert re.search(
        r"Knuckles-Team/pipelines/\.github/workflows/pages_pipeline\.yml@main\b",
        pages,
    )
    # The shared workflow declares one input and refuses any other.
    assert pages.split("    with:\n", 1)[1].split() == ["content_source:", "docs"]


@pytest.mark.spec("ARBORA-OPS-R030")
def test_documentation_build_stands_alone() -> None:
    mkdocs = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")

    # The build reads nothing that is checked out from another repository.
    assert "\ntheme:\n  name: material\n" in mkdocs
    assert "\nstrict: true\n" in mkdocs
    assert "INHERIT:" not in mkdocs
    assert ".pipeline-theme" not in mkdocs
    # The front site renders the pages and loads no project stylesheet.
    assert not list((ROOT / "docs").rglob("*.css"))
