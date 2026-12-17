"""The always-on declaration, its budget and its single usage skill (R022, R023, R024)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from arbora.core import always_on
from arbora.harness_plugins.compose import installed_skill_roots

ROOT = Path(__file__).resolve().parents[2]
VALID = """
[[skill]]
group = "{g}"
name = "a-skill"
repository = "arbora"
why = "A reason."
"""
ALL_GROUPS = "".join(
    VALID.format(g=g).replace("a-skill", f"{g}-skill") for g in always_on.GROUPS
)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R022.1")
def test_declaration_has_four_groups_and_every_skill_resolves() -> None:
    entries = always_on.load()
    assert {e.group for e in entries} == {"use", "build", "research", "develop"}
    assert all(e.repository and e.why for e in entries)
    # Every declared skill is held by an installed content package.
    cost = always_on.total_cost(entries, installed_skill_roots())
    assert set(cost) == {e.name for e in entries}
    assert always_on.names(("research",)) == tuple(
        e.name for e in entries if e.group != "research"
    )
    assert always_on.names(extra=("x-skill", entries[0].name))[-1] == "x-skill"


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R022.1")
@pytest.mark.parametrize(
    "text",
    [
        ALL_GROUPS.replace('"use"', '"misc"'),
        ALL_GROUPS.replace("use-skill", "Bad_Name"),
        ALL_GROUPS + VALID.format(g="use").replace("a-skill", "use-skill"),
        ALL_GROUPS.replace('why = "A reason."', 'why = ""', 1),
        ALL_GROUPS.replace('repository = "arbora"', 'repository = ""', 1),
        ALL_GROUPS.replace('why = "A reason."', 'why = "x"\nextra = 1', 1),
        VALID.format(g="use"),
    ],
)
def test_malformed_declarations_are_refused(text: str) -> None:
    with pytest.raises(always_on.AlwaysOnRefused):
        always_on.parse(text)
    assert len(always_on.parse(ALL_GROUPS)) == 4
    with pytest.raises(always_on.AlwaysOnRefused):
        always_on.names(("nonsense",))


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R023")
def test_set_cost_stays_in_budget_and_each_description_says_when_not_to_load() -> None:
    entries = always_on.load()
    roots = installed_skill_roots()
    cost = always_on.total_cost(entries, roots)
    assert sum(cost.values()) <= always_on.BUDGET_TOKENS, cost
    from arbora.harness_plugins.compose import find_skills

    for ref in find_skills([e.name for e in entries], roots):
        description = always_on.description_of(
            (ref.source / "SKILL.md").read_text(encoding="utf-8")
        ).lower()
        assert re.search(r"\bnot for\b|\bdo not use\b|\bnot to\b", description), (
            f"{ref.name}: the description must say when not to load it"
        )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R024")
def test_no_text_teaches_the_old_call_shape() -> None:
    old = re.compile(r"\b(?:find|ask|why|write|act|manage)\(\s*action=|action=\"<tool>")
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "arbora" / "skills").rglob("*.md")
        if old.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []
    assert not (ROOT / "arbora" / "skills" / "canopy").exists()
