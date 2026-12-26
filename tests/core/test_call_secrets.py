"""What a call keeps secret is hidden in every later text of it (ARBORA-A2A-R022.5)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from arbora.core.call_secrets import (
    MASK,
    CallSecrets,
    call_secrets,
    current_secrets,
    hidden,
    with_call_secrets,
)

pytestmark = pytest.mark.spec("ARBORA-A2A-R022.5")

SECRET = 'blue "garden" wäll'


def _knows(*texts: str) -> CallSecrets:
    secrets = CallSecrets()
    secrets.learn(texts)
    return secrets


@pytest.mark.parametrize(
    "said",
    [
        f"it is {SECRET}.",
        json.dumps({"it is": SECRET}),
        json.dumps({"it is": SECRET}, ensure_ascii=False),
        {"deep": [{"inside": (SECRET, 1)}]},
        {SECRET: 1},
        ValueError(SECRET),
    ],
)
def test_a_secret_is_found_in_every_form(said: Any) -> None:
    shown = json.dumps(_knows(SECRET).hidden(said))
    assert "garden" not in shown and MASK in shown


def test_what_holds_no_secret_keeps_its_type() -> None:
    said = {"count": 3, "on": True, "none": None, "list": ["a"], "part": 1.5}
    assert _knows(SECRET).hidden(said) == said
    assert _knows("1234567").hidden({"pin": 1234567}) == {"pin": MASK}


def test_secrets_that_overlap_leave_no_rest() -> None:
    shown = _knows("abcdefghij", "ghijklmnop", "defghijk").hidden(
        "x abcdefghijklmnop y"
    )
    assert shown == f"x {MASK} y"


def test_a_text_of_three_characters_is_not_looked_for() -> None:
    assert _knows("the").hidden("the other") == "the other"


def test_a_short_secret_is_hidden_as_a_whole_word_only() -> None:
    shown = _knows("admin").hidden("admin/x, administrator, (admin) and badmin")
    assert shown == f"{MASK}/x, administrator, ({MASK}) and badmin"


def test_with_too_many_secrets_no_text_is_shown() -> None:
    secrets = _knows(*(f"secret-{number}" for number in range(9_000)))
    assert secrets.hidden({"a": "a harmless text"}) == {MASK: MASK}


@pytest.mark.parametrize("cut", range(1, 40))
def test_a_growing_text_never_shows_a_part_of_a_secret(cut: int) -> None:
    text = "The code is blue garden wall, so go on. "
    secrets = _knows("blue garden wall")
    first, shown = text[:cut], ""
    ready = secrets.ready(first)
    shown += secrets.hidden(first[:ready])
    rest = first[ready:] + text[cut:]
    ready = secrets.ready(rest)
    shown += secrets.hidden(rest[:ready])
    assert shown == f"The code is {MASK}, so go on. "


def test_a_call_inside_a_run_adds_to_the_secrets_of_the_run() -> None:
    @with_call_secrets
    async def call() -> None:
        current_secrets().learn([SECRET])

    async def in_a_task() -> str:
        with call_secrets():
            await asyncio.create_task(call())
            return str(hidden(SECRET))

    assert asyncio.run(in_a_task()) == MASK


def test_two_calls_outside_a_run_share_nothing() -> None:
    @with_call_secrets
    async def call(secret: str) -> str:
        current_secrets().learn([secret])
        await asyncio.sleep(0)
        return str(hidden("first second"))

    async def both() -> list[str]:
        return list(await asyncio.gather(call("first"), call("second")))

    assert asyncio.run(both()) == [f"{MASK} second", f"first {MASK}"]
    assert hidden("first second") == "first second"
