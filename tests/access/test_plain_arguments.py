"""A connector says that an argument is an identifier and no secret (ARBORA-OPS-R918.18.1)."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.shown_arguments import (
    declared_plain_arguments,
    declared_secret_arguments,
    shown_arguments,
    shown_plan_arguments,
)
from arbora.fleet.catalog_items import CatalogItem, _with_engine_tool_contract
from arbora.fleet.gateway_ops import AdmittedTool, _what_changed

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.18.1")

MASK = "[REDACTED_SECRET]"
WALLET = "wallet-77"


def _row(
    arguments: dict[str, Any], name: str = "wallet_token", *secret: str, plain: str = ""
) -> Any:
    params = {"server": "s", "tool": "t", "arguments": arguments}
    text = shown_plan_arguments(
        "fleet.call", params, set(secret), plain={plain or name}, pays=True
    )
    return json.loads(text)[f"arguments.{name}"]


def test_a_declared_identifier_is_shown_in_the_item_and_nowhere_else() -> None:
    given = {"wallet_token": WALLET, "amount": 5}
    assert _row(given) == WALLET
    assert (
        _row({"to": [given]}, "to[0].wallet_token", plain="to.wallet_token") == WALLET
    )
    assert shown_arguments(given)["wallet_token"] == MASK
    assert _row(given, plain="other_token") == f"{MASK} text"


@pytest.mark.parametrize(
    ("beside", "secret"),
    [
        ({"pin_text": WALLET}, ("pin_text",)),
        ({"pin_text": f"x{WALLET}x"}, ("pin_text",)),
        ({"pin_text": "t-77"}, ("pin_text",)),
        ({"api_key": WALLET}, ()),
        ({"auth": {"password": [1, {"a": WALLET}]}}, ()),
        ({"text": f'password="{WALLET} and more"'}, ()),
        ({"items": [{"api_key": WALLET}]}, ()),
    ],
)
def test_a_value_that_is_hidden_elsewhere_stays_hidden(
    beside: dict[str, Any], secret: tuple[str, ...]
) -> None:
    shown = _row({"wallet_token": WALLET, **beside}, "wallet_token", *secret)
    assert shown.startswith(MASK) or MASK in shown
    assert WALLET not in shown


@pytest.mark.parametrize(
    "arguments",
    [
        {"wallet_token": {"to": "bob"}},
        {"wallet_token": ["bob"]},
        {"wallet_token": "Bearer abcdefghijklmnop0123456789"},
        {"wallet_token": "w", **{f"a{i}": i for i in range(1_100)}},
    ],
    ids=["group", "list", "key", "long call"],
)
def test_only_one_readable_value_of_a_short_call_is_shown(
    arguments: dict[str, Any],
) -> None:
    rows = json.loads(
        shown_plan_arguments(
            "fleet.call",
            {"server": "s", "tool": "t", "arguments": arguments},
            frozenset(),
            plain={"wallet_token"},
            pays=False,
        )
    )
    assert "bob" not in json.dumps(rows) and "abcdefghij" not in json.dumps(rows)
    assert rows.get("arguments.wallet_token") != "w"


def test_one_hidden_entry_closes_the_identifier_for_the_whole_list() -> None:
    entries = [{"wallet_token": "bob"}, {"wallet_token": WALLET}]
    given = {"to": entries, "api_key": WALLET}
    assert _row({"to": entries}, "to[0].wallet_token", plain="to.wallet_token") == "bob"
    shown = _row(given, "to[0].wallet_token", plain="to.wallet_token")
    assert shown == f"{MASK} text"


def test_in_a_very_long_call_no_declaration_counts() -> None:
    more = {f"z{i}": i for i in range(1_100)}
    assert _row({"wallet_token": WALLET, "z": 1}) == WALLET
    assert _row({"wallet_token": WALLET, **more}) == f"{MASK} text"


def test_a_name_beside_a_value_still_says_that_it_is_a_secret() -> None:
    headers = {"headers": [{"name": "api_key", "value": "k-1"}]}
    shown = _row(headers, "headers[0].value", plain="headers.value")
    assert shown == f"{MASK} text"


@pytest.mark.parametrize(
    ("body", "plain", "secret"),
    [
        ({"plain_arguments": ["a", "b.c"]}, {"a", "b.c"}, frozenset()),
        ({"plain_arguments": ["a", "b"], "secret_arguments": ["b"]}, {"a"}, {"b"}),
        ({"plain_arguments": ["a"], "scion/upstream": "x"}, set(), None),
        ({"plain_arguments": ["a"], "secret_arguments": "b"}, set(), None),
        ({"plain_arguments": ["a", 1]}, set(), None),
        ({"plain_arguments": "a", "secret_arguments": []}, set(), frozenset()),
        ({}, set(), None),
        (None, set(), None),
    ],
)
def test_the_pack_says_which_arguments_are_no_secret(
    body: Any, plain: set[str], secret: Any
) -> None:
    assert declared_plain_arguments(body) == plain
    assert declared_secret_arguments(body, body=True) == secret


def test_the_list_of_the_pack_reaches_the_catalog_and_a_change_is_named() -> None:
    body = json.dumps({"plain_arguments": ["wallet_token"]}).encode()
    provided = SimpleNamespace(
        content=SimpleNamespace(body=body), entry=SimpleNamespace(entry_revision=1)
    )
    server = SimpleNamespace(component=SimpleNamespace(entry_revision=1))
    item = CatalogItem(id="fleet:tool:s/t", kind="tool", name="t", server="s")
    held = _with_engine_tool_contract(item, provided, server)
    assert held.plain_arguments == {"wallet_token"}
    admitted = AdmittedTool({}, None, frozenset(), "delegated")
    now = replace(admitted, plain_arguments=held.plain_arguments)
    assert _what_changed(admitted, now) == "the arguments that it calls no secret"


def test_a_live_tool_with_the_list_has_no_secret_that_it_does_not_name() -> None:
    meta = {"scion/plainArguments": ["wallet_token"]}
    assert declared_secret_arguments(meta, body=False) == frozenset()
