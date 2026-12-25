"""What the name of a connector tool lets one expect (ARBORA-OPS-R918.29).

A net under the declarations: a tool that buys and says so nowhere is still known by its
words. It asks once too often rather than once too little, and it takes nothing back that a
table or a declaration says.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from typing import Any

__all__ = ["choices_in", "has_other_sense", "named_as_general", "named_as_spending"]


def _set(text: str) -> frozenset[str]:
    return frozenset(text.split())


#: One of these is enough. The last line is German.
_SPENDING = _set(
    "buy bought rebuy repurchase purchase purchases purchasing order orders reorder checkout pay pays "
    "paying payment payments payout payouts charge charges credit credits topup recharge "
    "reload prepaid billing bill invoice invoices renew renews renewal renewals autorenew "
    "subscribe subscription subscriptions transfer transfers withdraw withdrawal "
    "withdrawals deposit deposits swap swaps stake staking refund refunds bid bids donate "
    "donation donations spend spending seat seats sell sells selling autopay payroll "
    "kaufen kauf bestellen bezahlen zahlen abo abonnement verlaengern ueberweisen aufladen"
)
#: One of the first with one of the second.
_PAIRS = (
    (
        _set("send wire move"),
        _set(
            "money funds fund eth btc xrp sol usdc usdt usd eur chf gbp dollars euros "
            "coin coins token tokens crypto transaction transactions"
        ),
    ),
    (
        _set("raise increase set update change extend add lift upgrade bump"),
        _set("limit limits quota quotas budget budgets allowance"),
    ),
    (_set("sign send submit"), _set("tx txs")),
    (_set("fund"), _set("wallet wallets account accounts balance balances")),
    (_set("add load"), _set("fund funds money balance")),
    (_set("trade"), _set("execute place submit open close account")),
    # Alone these four are as often a package, a network or a data structure.
    (
        _set("upgrade mint bridge trade"),
        _set(
            "fund funds money asset assets coin coins wallet wallets nft nfts eth btc usdc "
            "usdt crypto subscription subscriptions license licenses licence licences"
        ),
    ),
    (_set("upgrade"), _set("account accounts plan plans tier status membership")),
    (
        _set(
            "upgrade change switch extend add acquire register book reserve rent lease"
        ),
        _set(
            "plan plans tier licence license licences licenses domain domains flight hotel "
            "ticket tickets"
        ),
    ),
)
#: A tool whose arguments decide what it does.
_GENERAL = _set(
    "raw graphql shell bash powershell terminal ssh exec execute eval command commands cmd "
    "script sql cypher gql browser click navigate batch bulk multicall proxy passthrough "
    "rpc kubectl"
)
#: In this order: to cancel a run of a workflow is no call to run one.
_GENERAL_PHRASE = re.compile(
    r"\b(?:(?:call|invoke|run|use) (?:\w+ )?"
    r"(?:tools?|method|function|operation|api|service|query|code|python|workflow|playbook)"
    r"|(?:query|sql) (?:\w+ )?(?:db|database)"
    r"|(?:api|https?|rest) (?:request|call|send)|https? (?:get|post|put|patch|delete)"
    r"|send (?:\w+ )?request|terraform apply|playbook (?:apply|run))\b"
)
#: Arguments with which one tool chooses among several operations.
_CHOOSES = _set(
    "op operation action command cmd tool method function verb type mode operationname "
    "actionname actiontype operationtype commandname toolname methodname functionname"
)
#: Deeper than this nobody reads the arguments, so they count as spending.
_DEPTH = 5
_TOO_DEEP = "pay"
#: Arguments that may hold the real ones as one text.
_HOLDS_JSON = ("json", "params", "arguments", "args", "payload", "input", "body")
#: Tools of our own connectors that have such a word for something else.
_OTHER_SENSE = frozenset(
    {
        "craft_suite_enqueue_video_style_transfer_handler",
        "craft_suite_enqueue_video_style_transfer_workflow_handler",
        "edge_update_rate_limit_rule",
        # A brake must work at once.
        "emerald_orders_halt",
        "emerald_payments_halt",
    }
)


def _spaced(text: str) -> str:
    """The parts of a name in camelCase, snake_case, kebab-case or capitals."""
    parted = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return re.sub(r"[^a-z]+", " ", re.sub(r"top[^a-z]*up", "topup", parted.lower()))


def _words(text: str) -> frozenset[str]:
    return _set(_spaced(text))


def _pairs(
    words: frozenset[str], pairs: tuple[tuple[frozenset[str], frozenset[str]], ...]
) -> bool:
    return any(words & first and words & second for first, second in pairs)


def _spends(text: str) -> bool:
    words = _words(text)
    return bool(words & _SPENDING) or _pairs(words, _PAIRS)


def _parts(value: Any) -> list[tuple[str, Any]]:
    if isinstance(value, Mapping):
        return [(str(key), item) for key, item in value.items()]
    return [("", item) for item in value] if isinstance(value, (list, tuple)) else []


def _chosen(value: Any, depth: int, chooses: bool) -> Iterator[str]:
    """Each text that chooses an operation, also below another argument."""
    if chooses and isinstance(value, str):
        yield value
    parts = _parts(value)
    if parts and not depth:
        yield _TOO_DEEP
        return
    for key, item in parts:
        given = _read(key, item)
        yield from _chosen(given, depth - 1, chooses or _is_choice(key))


def _is_choice(key: str) -> bool:
    name = re.sub(r"[^a-z]", "", key.lower())
    return name in _CHOOSES or name.removesuffix("s") in _CHOOSES


def _read(key: str, item: Any) -> Any:
    """The value, or what stands in it when the argument is a JSON text."""
    if not isinstance(item, str) or not key.lower().endswith(_HOLDS_JSON):
        return item
    try:
        return json.loads(item)
    except ValueError:
        return item


def choices_in(arguments: Any) -> int:
    """How many arguments choose an operation, at any depth."""
    parts = _parts(arguments)
    here = sum(_is_choice(key) for key, _item in parts)
    return here + sum(choices_in(_read(key, item)) for key, item in parts)


def named_as_spending(tool: str, arguments: Any) -> bool:
    """Whether the tool, or the operation it is asked for, is named after spending money.

    That is a purchase, a transfer, credits, a subscription, a renewal, a bill, or a higher
    limit for spending.
    """
    return _spends(tool) or any(map(_spends, _chosen(arguments, _DEPTH, False)))


def has_other_sense(tool: str) -> bool:
    """Whether a tool of our own connectors has such a word for something else.

    It makes a call milder, so it holds for the exact name, and only its caller knows
    whether the server really is that connector.
    """
    return tool.lower().replace("-", "_") in _OTHER_SENSE


def named_as_general(tool: str) -> bool:
    """Whether the tool passes on what its arguments say: a raw request, a command, SQL."""
    spaced = _spaced(tool)
    return bool(_set(spaced) & _GENERAL or _GENERAL_PHRASE.search(spaced))
