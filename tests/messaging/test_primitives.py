"""Public behaviour of the messaging command registry and Telegram rendering."""

from __future__ import annotations

import re

import pytest

from arbora.messaging import chat_runs
from arbora.messaging.commands import (
    COMMANDS,
    HELP,
    command_specs,
    describe,
)
from arbora.messaging.render import markdown_to_telegram_html as render

pytestmark = pytest.mark.spec("ARBORA-MESSAGING-R800")


@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        ("**b** and *i* and `c`", "<b>b</b> and <i>i</i> and <code>c</code>"),
        ("a < b & c > d", "a &lt; b &amp; c &gt; d"),
        ("see [r](https://e.com/x?a=1)", 'see <a href="https://e.com/x?a=1">r</a>'),
        ("", ""),
    ],
)
def test_render_inline_forms(markdown, expected):
    assert render(markdown) == expected


@pytest.mark.spec("ARBORA-MESSAGING-R800.5")
def test_render_structure_leaks_no_markdown_markers():
    out = render("## Stacks\n- `arbora` - up\n- *db*\n```python\n1 < 2\n```")
    assert "<b>Stacks</b>" in out
    assert "\u2022 <code>arbora</code> - up" in out
    assert "<pre>" in out and "1 &lt; 2" in out
    assert not any(m in out for m in ("##", "\n- ", "```"))


# spec: ARBORA-MESSAGING-R800.4
def test_command_specs_match_registry_and_filter_by_surface():
    assert {s["command"] for s in command_specs()} == {c.name for c in COMMANDS}
    messaging = {s["command"] for s in command_specs("messaging")}
    assert "model" in {s["command"] for s in command_specs("terminal")}
    assert "model" not in messaging
    asked = {"help", "status", "stop", "link", "tools"}
    assert messaging & asked == asked - {"tools"}
    assert describe("/goal") == describe("goal") and describe("nope") is None


# spec: ARBORA-MESSAGING-R800.2
def test_the_help_of_a_chat_names_exactly_the_commands_that_a_chat_does():
    told = set(re.findall(r"^/(\w+) ", HELP, re.M))
    assert told == {s["command"] for s in command_specs("messaging")}
    done = set(chat_runs._COMMANDS) | {"link", "agent", "usecase", "bypass"}
    assert told == done
