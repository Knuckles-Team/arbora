"""No way of writing it turns a removal into an ordinary write (ARBORA-OPS-R867.13)."""

from __future__ import annotations

import random

import pyoxigraph
import pytest

from arbora.api.registry.closed_forms import inserts_only

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.13")

_ADD = "INSERT DATA { <a:s> <a:p> <a:o> }"
_REMOVALS = (
    "CLEAR ALL",
    "CLEAR DEFAULT",
    "DROP ALL",
    "DROP GRAPH <a:g>",
    "DELETE WHERE { ?s ?p ?o }",
    "DELETE DATA { <a:s> <a:p> <a:o> }",
    "MOVE <a:g> TO DEFAULT",
    "COPY <a:g> TO DEFAULT",
    "DELETE { ?s ?p ?o } INSERT { ?s ?p 1 } WHERE { ?s ?p ?o }",
)
#: What may stand between two tokens, and strings that try to look like something else.
_BETWEEN = ("", "", "", " ", "\n", "\t\r\n", "# }\n", "#'\r", "# <a:\n", '#"""\n')
_STRINGS = ("'}'", '"#"', '"""}"" ;"""', "''''a'}'''", r'"\"}"', r"'\\'", r'"\u0022"')


def _written(text: str, dice: random.Random) -> str:
    """The same update with another spacing, other comments, letters and strings."""
    parts = []
    for token in text.split(" "):
        word = "".join(dice.choice((c.upper(), c.lower())) for c in token)
        parts.append(token if token[0] in "<?" else word)
        parts.append(dice.choice(_BETWEEN))
    written = "".join(parts)
    string = dice.choice(_STRINGS)
    if dice.random() < 0.2:
        written = written.replace("e", r"\u0065", 1)
    return written.replace("<a:o>", string) if dice.random() < 0.5 else written


def _is_update(text: str) -> bool:
    try:
        pyoxigraph.Store().update(text)
    except (SyntaxError, ValueError):
        return False
    except RuntimeError:  # it was read, and only the graph is missing
        return True
    return True


def test_no_spacing_comment_case_or_escape_hides_a_removal() -> None:
    dice = random.Random(867_13)  # the same texts on every run
    understood = 0
    for _ in range(6000):
        order = [_ADD, dice.choice(_REMOVALS)]
        dice.shuffle(order)
        written = _written(" ; ".join(order), dice)
        assert not inserts_only(written), written
        understood += _is_update(written)
    assert (
        understood > 1500
    )  # the engine's grammar takes them, so the check meant something


def test_one_insert_is_known_however_it_is_written() -> None:
    dice = random.Random(13_867)
    known = 0
    for _ in range(2000):
        written = _written(_ADD, dice)
        accepted = inserts_only(written)
        assert not accepted or _is_update(written), written
        known += accepted
    assert known > 1200


def test_a_long_text_is_read_in_a_moment() -> None:
    row = "<a:s> <a:p> \"a 'b' {\" . # c\n"
    assert inserts_only("INSERT DATA {" + row * 40_000 + "}")
    assert not inserts_only("INSERT DATA {" + row * 40_000)
