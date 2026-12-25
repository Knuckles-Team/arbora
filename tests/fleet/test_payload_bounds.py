"""The quick look at a value never accepts what the step by step one refuses."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest

import arbora.fleet.child_payload_bounds as bounds

pytestmark = pytest.mark.spec("ARBORA-FLEET-R069.1")

SMALL = {
    "_MAX_DELEGATED_VALUE_BYTES": 600,
    "_MAX_DELEGATED_DEPTH": 5,
    "_MAX_JSON_COLLECTION": 9,
    "_MAX_JSON_KEY_BYTES": 20,
}


class _Text(str):
    pass


class _Table(dict[str, Any]):
    pass


ODD = (float("nan"), float("inf"), (1, 2), b"x", _Text("q"), {1}, "\ud800", object())
PLAIN = (None, True, False, 1, -5, 2.5, "a", "", "é" * 30, "x" * 90)
KEYS = (3, "ü" * 10, "ü" * 11, "x" * 20, "x" * 21, _Text("s"))


def _leaf(rng: random.Random) -> Any:
    return rng.choice(PLAIN if rng.random() < 0.97 else ODD)


def _mapping(rng: random.Random, size: int, depth: int) -> dict[Any, Any]:
    keys = [f"k{n}" if rng.random() < 0.97 else rng.choice(KEYS) for n in range(size)]
    made = {key: _value(rng, depth) for key in keys}
    return _Table(made) if rng.random() < 0.02 else made


def _value(rng: random.Random, depth: int = 0) -> Any:
    if depth > 6 or rng.random() > 0.45:
        return _leaf(rng)
    size = rng.randint(0, 3) if rng.random() < 0.7 else rng.choice((4, 9, 10))
    if rng.random() < 0.5:
        return [_value(rng, depth + 1) for _ in range(size)]
    return _mapping(rng, size, depth + 1)


def _said(check: Callable[..., None], value: Any, nodes: int) -> str:
    try:
        check(value, max_nodes=nodes)
    except (bounds._fastmcp_exceptions.ToolError, UnicodeEncodeError) as refusal:
        return str(refusal)
    return "fits"


def test_both_checks_say_the_same_about_random_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, bound in SMALL.items():
        monkeypatch.setattr(bounds, name, bound)
    rng = random.Random(52)
    said: Counter[str] = Counter()
    for _ in range(20_000):
        value, nodes = _value(rng), rng.choice((5, 20, 60))
        exact = _said(bounds._judge_json_value, value, nodes)
        assert _said(bounds._assert_bounded_json_value, value, nodes) == exact, value
        said[exact] += 1
    assert len(said) == 8, said  # each refusal was met, and values that fit


@pytest.mark.parametrize(
    ("fits", "too_much"),
    [
        ([1] * 4_096, [1] * 4_097),
        ({"k" * 1_024: 1}, {"k" * 1_025: 1}),
        ({"k": "é" * (2 * 1024 * 1024 - 1)}, {"k": "é" * (2 * 1024 * 1024)}),
        ([[0] * 4_095] * 4, [[0] * 4_095] * 4 + [0]),
    ],
    ids=["members", "key", "bytes", "nodes"],
)
def test_each_bound_holds_to_the_last_step(fits: Any, too_much: Any) -> None:
    nodes = 4 * 4_096 + 1
    bounds._assert_bounded_json_value(fits, max_nodes=nodes)
    with pytest.raises(bounds._fastmcp_exceptions.ToolError):
        bounds._assert_bounded_json_value(too_much, max_nodes=nodes)


def test_the_depth_ends_at_its_bound() -> None:
    def nested(depth: int) -> Any:
        return [nested(depth - 1)] if depth else 1

    bounds._assert_bounded_json_value(nested(32), max_nodes=100)
    with pytest.raises(bounds._fastmcp_exceptions.ToolError):
        bounds._assert_bounded_json_value(nested(33), max_nodes=100)


@pytest.mark.parametrize("name", ["", "a\x1fb", "\x00", "é" * 129, 5, None])
def test_a_name_out_of_its_bounds_is_no_name(name: Any) -> None:
    assert not bounds._bounded_catalog_name(name)


@pytest.mark.parametrize("name", ["a b", "\x7f", "é" * 128])
def test_a_name_within_its_bounds_is_taken(name: str) -> None:
    assert bounds._bounded_catalog_name(name)
