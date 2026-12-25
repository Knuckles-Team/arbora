"""What the name of a connector tool lets one expect (ARBORA-OPS-R918.29).

A net under the declarations: a tool that buys and says so nowhere is still known by its
words. It asks once too often rather than once too little, and it takes nothing back that a
table or a declaration says.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any
from urllib.parse import unquote

__all__ = [
    "changes_by_arguments",
    "carries_spending",
    "choices_in",
    "has_other_sense",
    "is_open_batch",
    "may_name_spending",
    "named_as_batch",
    "named_as_general",
    "named_as_spending",
    "only_looks",
    "passes_on",
    "reads_and_spends",
]


def _set(text: str) -> frozenset[str]:
    return frozenset(text.split())


#: One of these is enough. The last line is German.
_SPENDING = _set(
    "buy bought rebuy repurchase purchase purchases purchasing order orders reorder checkout pay pays "
    "paying payment payments payout payouts charge charges credit credits topup recharge "
    "reload prepaid billing bill invoice invoices renew renews renewal renewals autorenew "
    "subscribe subscription subscriptions transfer transfers withdraw withdrawal "
    "withdrawals deposit deposits swap swaps stake staking refund refunds bid bids donate "
    "donation donations disburse disbursement disbursements remit remittance settle "
    "settlement settlements lend borrow spend spending seat seats sell sells selling autopay payroll "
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
    (_set("bridge"), _set("token tokens")),
    (_set("accept"), _set("quote quotes offer offers")),
    (_set("sign"), _set("contract contracts")),
    (_set("open close increase reduce"), _set("position positions")),
    (_set("open close"), _set("long short")),
    (_set("confirm capture finalize authorize create"), _set("intent intents")),
    (
        _set("convert"),
        _set("fund funds money currency currencies coin coins crypto"),
    ),
    (_set("send give"), _set("tip tips")),
    (_set("redeem"), _set("gift card cards voucher vouchers coupon coupons")),
    (_set("boost"), _set("post posts ad ads campaign campaigns")),
    (_set("create resize"), _set("droplet droplets")),
    (_set("resize"), _set("instance instances")),
    (_set("approve"), _set("allowance allowances")),
    (_set("reserve"), _set("instance instances")),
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
#: In this order: a currency exchange rate is a number.
_EXCHANGES = re.compile(
    r"\bexchange (?:funds?|money|coins?|crypto|currency|currencies)\b"
)
#: What a name does. A tool that calls itself a read and is named after spending is
#: believed only when it looks at something.
_LOOKS = _set(
    "list lists get gets read search find show describe fetch count view check query "
    "lookup export preview estimate quote history status report reports stats statistics "
    "summary validate details info download inspect retrieve browse compare analyze "
    "calculate simulate backtest overview metrics forecast track monitor insight total signal signals"
)
_ACTS = _set(
    "create make add set update change edit modify send submit buy rebuy repurchase sell "
    "pay withdraw donate subscribe execute place confirm capture authorize "
    "finalize convert disburse remit settle lend borrow redeem claim open close raise "
    "increase upgrade mint bridge extend renew cancel delete remove issue approve accept "
    "sign start launch resize boost apply run process trigger fund load topup recharge"
)
#: As often the thing as the act, so they count only where nothing is looked at.
_ACT_OR_THING = _set(
    "purchase order charge transfer refund checkout swap stake bid deposit"
)
#: What a name ends in that only shows something: ``upgrade_status``, ``order_book``.
_SHOWN = _set("status history details info report reports stats statistics summary")
_SHOWN_THING = _set("mode limit limits feature features book") | _SHOWN
#: The looks that a name begins with, and the words that decide what a name begins with.
_SHOWS = _set("list get read search find show describe fetch count view lookup status")
_TELLING = _SHOWS | _ACTS | _ACT_OR_THING | _SPENDING
#: ``get_or_create`` does both.
_JOINS = _set("and or then")
#: A tool whose arguments decide what it does.
_GENERAL = _set(
    "raw graphql shell bash powershell terminal ssh exec execute eval command commands cmd "
    "script sql cypher gql browser click navigate multicall proxy passthrough "
    "rpc kubectl"
)
#: In this order: to cancel a run of a workflow is no call to run one.
_GENERAL_PHRASE = re.compile(
    r"\b(?:(?:call|invoke|run|use) (?:\w+ )?"
    r"(?:tools?|method|function|operation|api|service|query|code|python|workflow|playbook)"
    r"|(?:query|sql) (?:\w+ )?(?:db|database)"
    r"|(?:api|https?|rest) (?:request|call|send)|https? (?:get|post|put|patch|delete)"
    r"|send (?:\w+ )?request|terraform (?:apply|destroy)|playbook (?:apply|run)"
    r"|(?:run|trigger) (?:\w+ )?(?:jobs?|pipelines?)|start pipelines?"
    r"|helm (?:install|upgrade)|docker run|lambda invoke|sparql update"
    r"|fetch (?:\w+ )?urls?(?! metadata)|type text|graph ql"
    r"|send (?:json|raw|body|payload|http))\b"
)
#: A tool of such a name sends what its arguments hold when they name an address too.
_SENDS = _set(
    "send post put patch request call submit forward relay dispatch http rest"
)
_ADDRESS = _set("path url uri endpoint route")
_CONTENT = _set("method json data body payload params query headers")
#: What says which kind of thing a call for anything is about.
_TELLS = (
    _ADDRESS
    | _set("doctype documenttype method fieldname sourcename action operation")
    | _set(
        "sql query statement statements mutation document command script code cypher"
    )
)
#: Documents and fields that book money and do not say so by a word of spending.
_BOOKINGS = (
    (
        _set("journal ledger payment bank"),
        _set("entry entries transaction transactions"),
    ),
    (_set("salary"), _set("slip slips structure structures component")),
    (_set("expense"), _set("claim claims")),
)
_METHOD = _set("method verb httpmethod requestmethod")
_CHANGING = _set("post put patch delete")
_VERBS = _CHANGING | _set("get head options")
#: One call for many things. It is general only when those are other calls.
_BATCH = _set("batch bulk composite")
#: What such a name says of other calls; any other word names the kind of thing.
_ANY_CALL = _set(
    "graph api rest http json sql run execute send post submit do call calls request "
    "requests operation operations command commands query queries job"
)
#: Arguments that carry other calls.
_CARRIES = _set(
    "requests subrequests restrequests batchrequests compositerequest operations methods "
    "urls url uri path paths endpoint endpoints tools toolnames calls commands queries steps "
    "actions statements mutations"
)
#: Arguments with which one tool chooses among several operations.
_CHOOSES = _set(
    "op operation action command cmd tool method function verb type mode operationname "
    "actionname actiontype operationtype commandname toolname methodname functionname"
)
#: Deeper than this nobody reads the arguments, so they count as spending.
_DEPTH = 5
_TOO_DEEP = "pay: too deep to read"
#: Arguments that may hold the real ones as one text.
_HOLDS_JSON = ("json", "params", "arguments", "args", "payload", "input", "body")
#: Reviewed tools of our own connectors that move no money and have such a word for
#: something else: an order of rows, a subscription to events, a limit of a rate, a transfer
#: of data, and the bookkeeping of money that has moved.
_OTHER_SENSE = frozenset(
    {
        "audiobookshelf_order_libraries",
        "chaptarr_put_delayprofile_reorder_id",
        "ciso_assistant_api_pmbok_responsibility_matrices_reorder_activities_create",
        "ciso_assistant_api_pmbok_responsibility_matrices_reorder_actors_create",
        "ciso_assistant_api_privacy_data_transfers_batch_action_create",
        "ciso_assistant_api_privacy_data_transfers_create",
        "ciso_assistant_api_privacy_data_transfers_delete",
        "ciso_assistant_api_privacy_data_transfers_partial_update",
        "ciso_assistant_api_privacy_data_transfers_update",
        "craft_suite_enqueue_video_style_transfer_handler",
        "craft_suite_enqueue_video_style_transfer_workflow_handler",
        "dlp_cloud_reorder",
        "edge_update_rate_limit_rule",
        "firefly_iii_delete_bill",
        "firefly_iii_insight_expense_bill",
        "firefly_iii_insight_expense_no_bill",
        "firefly_iii_insight_transfer_category",
        "firefly_iii_insight_transfer_no_category",
        "firefly_iii_insight_transfer_no_tag",
        "firefly_iii_insight_transfer_tag",
        "firefly_iii_insight_transfer_total",
        "firefly_iii_insight_transfers",
        "firefly_iii_store_bill",
        "firefly_iii_update_bill",
        "firefly_iii_update_budget",
        "firefly_iii_update_budget_limit",
        "freshrss_ingest_subscriptions",
        "freshrss_subscribe",
        "home_assistant_subscribe_events",
        "home_assistant_subscribe_trigger",
        "jira_reorder_custom_field_options",
        "jira_reorder_issue_types_in_issue_type_scheme",
        "kafka_subscribe_consumer",
        "lidarr_put_delayprofile_reorder_id",
        "mattermost_reload_config",
        "mattermost_update_channel_bookmark_sort_order",
        "mattermost_update_channel_view_sort_order",
        "mattermost_update_sidebar_category_order_for_team_for_user",
        "microsoft_create_subscription",
        "microsoft_delete_subscription",
        "microsoft_update_subscription",
        "onetrust_request_bulk_add_domain_using_post",
        "onetrust_withdraw_preferences_api_using_delete",
        "onetrust_withdraw_transaction_behalf_of_datasubject_using_put",
        "onetrust_withdraw_transaction_by_purpose_and_identifier_using_get",
        "openbao_auth_token_renew",
        "plane_transfer_cycle_work_items",
        "qbittorrent_torrents_set_download_limit",
        "qbittorrent_torrents_set_share_limits",
        "qbittorrent_torrents_set_upload_limit",
        "qbittorrent_transfer_ban_peers",
        "qbittorrent_transfer_set_download_limit",
        "qbittorrent_transfer_set_speed_limits_mode",
        "qbittorrent_transfer_set_upload_limit",
        "qbittorrent_transfer_toggle_speed_limits_mode",
        "radarr_put_delayprofile_reorder_id",
        "rm_merge_queue_withdraw",
        "seerr_delete_user_id_push_subscription_endpoint",
        "seerr_post_user_register_push_subscription",
        "sonarr_put_delayprofile_reorder_id",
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
    words = _words(text) - _said_of_the_thing(text)
    return any((words & _SPENDING, _pairs(words, _PAIRS), _exchanges(text)))


def _exchanges(text: str) -> bool:
    return _EXCHANGES.search(_spaced(text)) is not None


def only_looks(tool: str) -> bool:
    """Whether the name says that the tool only shows something: ``list_payments``.

    The first word that says anything has to be a look, and no word may be an act.
    """
    said_of_it = _said_of_the_thing(tool)
    words = [word for word in _spaced(tool).split() if word not in said_of_it]
    first = [word for word in words if word in _TELLING][:1]
    return not _SHOWS.isdisjoint(first) and (_ACTS | _JOINS).isdisjoint(words)


def _said_of_the_thing(text: str) -> frozenset[str]:
    """``open`` behind a look says how the thing is: ``list_open_positions``."""
    before = _spaced(text).partition("open")[0]
    return {True: frozenset(), False: _set("open")}[_LOOKS.isdisjoint(before.split())]


def _acts(text: str, looks: bool) -> bool:
    """Whether the name is that of an act; ``looks`` when a word near it only looks."""
    words = _spaced(text).split()
    if not _SHOWN.isdisjoint(words[-1:]) and _JOINS.isdisjoint(words):
        return False
    alone = (
        not looks
        and not _ACT_OR_THING.isdisjoint(words)
        and _SHOWN_THING.isdisjoint(words[-1:])
    )
    return alone or any(_begins_an_act(words, at) for at in range(len(words)))


def _begins_an_act(words: Sequence[str], at: int) -> bool:
    before = words[:at]
    looked_at = not _LOOKS.isdisjoint(before) and _JOINS.isdisjoint(before[-1:])
    return words[at] in _ACTS and not looked_at


def reads_and_spends(tool: str, arguments: Any) -> bool:
    """Whether a tool that calls itself a read is named after an act of spending.

    ``list_payments`` is believed, ``create_payment`` is not. What a read is asked for
    counts in the same way; arguments that are too deep to read are its search.
    """
    looks = not _LOOKS.isdisjoint(_words(tool))
    chosen = set(_chosen(arguments, _DEPTH, False)) - {_TOO_DEEP}
    return any(
        _spends(text) and _acts(text, looks or not _LOOKS.isdisjoint(_words(text)))
        for text in (tool, *chosen)
    )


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
    name = {True: "", False: tool}[only_looks(tool)]
    return any(map(_spends, (name, *_chosen(arguments, _DEPTH, False))))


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


def passes_on(tool: str, arguments: Any) -> bool:
    """Whether the call sends what its arguments say to the address that they name."""
    if named_as_general(tool):
        return True
    keys = {_plain(key) for key, _item in _parts(arguments)}
    sends = not _SENDS.isdisjoint(_words(tool))
    return sends and not (keys.isdisjoint(_ADDRESS) or keys.isdisjoint(_CONTENT))


def _plain(key: str) -> str:
    return re.sub(r"[^a-z]", "", key.lower())


def _texts(value: Any, depth: int, key: str = "") -> Iterator[tuple[str, str]]:
    """Each text of the arguments with the name that it stands under."""
    given = _opened(value)
    if isinstance(given, str):
        yield _plain(key), given
    for name, item in _parts(given) if depth else ():
        yield from _texts(item, depth - 1, name or key)


def _opened(value: Any) -> Any:
    """What stands in a JSON text, whatever the argument is called."""
    if not isinstance(value, str) or not value.lstrip().startswith(("{", "[")):
        return value
    return _read("json", value)


def _is_mutation(text: str) -> bool:
    return re.search(r"\bmutation\b", text) is not None


def changes_by_arguments(tool: str, arguments: Any) -> bool:
    """Whether a call that passes something on changes something, whatever it declares."""
    return passes_on(tool, arguments) and any(
        (key in _METHOD and text.strip().lower() in _CHANGING) or _is_mutation(text)
        for key, text in _texts(arguments, _DEPTH)
    )


def carries_spending(tool: str, arguments: Any) -> bool:
    """Whether the address or the mutation that the call passes on is about spending."""
    return passes_on(tool, arguments) and any(
        (key in _ADDRESS or _is_mutation(text)) and _spends(text)
        for key, text in _texts(arguments, _DEPTH)
    )


def may_name_spending(tool: str, arguments: Any) -> bool:
    """Whether a call that can do anything names a payment, or does not say what it does.

    The kind of the document, the method, the address and the statement tell it. Where
    none of them can be read the call may be a payment.
    """
    said = (text for key, text in _texts(arguments, _DEPTH) if key in _TELLS)
    told = [text for text in said if text.strip().lower() not in _VERBS]
    hidden = not told or _TOO_DEEP in _chosen(arguments, _DEPTH, False)
    return hidden or any(_books(unquote(text)) for text in told)


def _books(text: str) -> bool:
    return _spends(text) or _pairs(_words(text), _BOOKINGS)


def named_as_batch(tool: str) -> bool:
    return bool(_words(tool) & _BATCH)


def is_open_batch(tool: str, connector: str, arguments: Any) -> bool:
    """Whether one call for many things may hold any other call.

    ``batch_request`` says no kind of thing, ``delete_users_bulk`` does. One word alone may
    also be the name of the product, so it counts as none.
    """
    left = _words(tool) - _BATCH - _ANY_CALL
    things = left - _words(connector)
    alone = things == left and len(left) == 1
    return not things or alone or _holds_calls(arguments, False)


def _holds_calls(value: Any, listed: bool) -> bool:
    """Whether an argument holds requests, operations, addresses or names of tools.

    Inside a list each entry that chooses an operation is a call of its own.
    """
    within = any((listed, isinstance(value, (list, tuple))))
    return any(
        _is_call(key, within) or _holds_calls(_read(key, item), within)
        for key, item in _parts(value)
    )


def _is_call(key: str, listed: bool) -> bool:
    name = re.sub(r"[^a-z]", "", key.lower())
    return any((name in _CARRIES, all((listed, _is_choice(key)))))
