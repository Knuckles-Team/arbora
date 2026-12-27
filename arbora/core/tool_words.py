"""What the name of a connector tool lets one expect (ARBORA-OPS-R918.29).

A net under the declarations: a tool that buys and says so nowhere is still known by its
words. It asks once too often rather than once too little, and it takes nothing back that a
table or a declaration says.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from arbora.core.call_texts import (
    HOLDS_JSON,
    UNREADABLE,
    Told,
    decoded,
    is_broken,
    is_choice,
    normal,
    opened,
    parts_of,
    plain,
    told_by,
)

__all__ = [
    "changes_by_arguments",
    "DOCUMENT_KIND",
    "carries_spending",
    "choices_in",
    "chooses_to_destroy",
    "chosen_words",
    "has_other_sense",
    "is_open_batch",
    "may_name_spending",
    "named_as_batch",
    "named_as_general",
    "named_as_spending",
    "only_looks",
    "passes_on",
    "reads_and_spends",
    "runs_anything",
    "runs_code",
    "statements_of",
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
    "cashout trade "
    "kaufen kauf bestellen bezahlen zahlen abo abonnement verlaengern ueberweisen aufladen"
)
#: What an argument chooses when the call destroys something.
_DESTROYS = _set(
    "delete deletes destroy destroys drop purge remove removes wipe erase truncate prune "
    "uninstall revoke terminate kill discard unlink trash rm rmdir del"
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
    (_set("give"), _set("money fund funds cash")),
    (_set("cash"), _set("out")),
    (_set("debit"), _set("account accounts card customer wallet balance")),
    (_set("collect"), _set("dues fees money payment rent debt debts")),
    (_set("create"), _set("mandate mandates")),
    # Alone these three are as often a package, a network or a data structure.
    (
        _set("upgrade mint bridge"),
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
#: In this order: a currency exchange rate is a number, a process instance costs nothing.
_PHRASES = re.compile(
    r"\b(?:exchange (?:funds?|money|coins?|crypto|currency|currencies)"
    r"|create (?:servers?|instances?))\b"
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
    "purchase order charge transfer refund checkout swap stake bid deposit trade"
)
#: What a name ends in that only shows something: ``upgrade_status``, ``order_book``.
_SHOWN = _set("status history details info report reports stats statistics summary")
_SHOWN_THING = _set("mode limit limits feature features book") | _SHOWN
#: The looks that a name begins with, and the words that decide what a name begins with.
_SHOWS = _set("list get read search find show describe fetch count view lookup status")
_TELLING = _SHOWS | _ACTS | _ACT_OR_THING | _SPENDING
#: ``get_or_create`` does both.
_JOINS = _set("and or then")
#: More than one of a thing is no act.
_MANY = frozenset(word for word in _SPENDING if word.endswith("s"))
#: A tool whose arguments decide what it does.
_GENERAL = _set(
    "raw graphql shell bash powershell terminal ssh exec execute eval command commands cmd "
    "script sql cypher gql browser click navigate multicall proxy passthrough "
    "rpc kubectl"
)
#: What runs anything on a machine or in a browser.
_RUNS = _set(
    "shell bash powershell terminal ssh exec eval cmd kubectl browser click navigate"
)
_RUNS_PHRASE = re.compile(
    r"\b(?:(?:run|execute|eval) (?:\w+ )?(?:code|python|javascript|script|commands?)"
    r"|type text|docker run|lambda invoke|terraform (?:apply|destroy))\b"
)
_SQL = _set("sql cypher")
#: Arguments that hold a statement, and those that hold one in a tool that runs it.
_STATEMENT = _set("sql statement statements cypher")
_ANY_STATEMENT = _set("query queries q script text command document mutation code")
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
_ADDRESS = _set("path url uri endpoint route href request")
_CONTENT = _set("method json data body payload params query headers")
#: What says of which kind a document is.
DOCUMENT_KIND = _set("doctype documenttype vouchertype dt")
#: What says which kind of thing a call for anything is about.
_TELLS = (
    _ADDRESS
    | DOCUMENT_KIND
    | _set("method fieldname sourcename action operation q")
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
#: Arguments that say what a thing is, and not what is done.
_KINDS = _set("type types mode modes")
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
        "firefly_iii_insight_expense_bill",
        "firefly_iii_insight_expense_no_bill",
        "firefly_iii_insight_transfer_category",
        "firefly_iii_insight_transfer_no_category",
        "firefly_iii_insight_transfer_no_tag",
        "firefly_iii_insight_transfer_tag",
        "firefly_iii_insight_transfer_total",
        "firefly_iii_insight_transfers",
        "freshrss_ingest_subscriptions",
        "freshrss_subscribe",
        "home_assistant_subscribe_events",
        "home_assistant_subscribe_trigger",
        "jira_reorder_custom_field_options",
        "jira_reorder_issue_types_in_issue_type_scheme",
        "k8s_update_resource_quota",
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
    parted = re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", normal(text)
    )
    return re.sub(r"[^a-z]+", " ", re.sub(r"top[^a-z]*up", "topup", parted.lower()))


def _words(text: str) -> frozenset[str]:
    return _set(_spaced(text))


def _pairs(
    words: frozenset[str], pairs: tuple[tuple[frozenset[str], frozenset[str]], ...]
) -> bool:
    return any(words & first and words & second for first, second in pairs)


def _spends(text: str) -> bool:
    words = _words(text) - _said_of_the_thing(text)
    return any((words & _SPENDING, _pairs(words, _PAIRS), _says(text)))


def _says(text: str) -> bool:
    return _PHRASES.search(_spaced(text)) is not None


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
    return alone or any(_is_act(words, at) for at in range(len(words)))


def _is_act(words: Sequence[str], at: int) -> bool:
    return _begins_an_act(words, at) or _is_joined(words, at)


def _is_joined(words: Sequence[str], at: int) -> bool:
    """``pay`` in ``get_and_pay`` is an act; several payments are a thing."""
    joined = not _JOINS.isdisjoint(words[at - 1 : at]) if at else False
    act = words[at] in _ACT_OR_THING or words[at] in _SPENDING - _MANY
    return joined and act


def _begins_an_act(words: Sequence[str], at: int) -> bool:
    before = words[:at]
    looked_at = not _LOOKS.isdisjoint(before) and _JOINS.isdisjoint(before[-1:])
    return words[at] in _ACTS and not looked_at


def reads_and_spends(tool: str, arguments: Any) -> bool:
    """Whether a tool that calls itself a read is named after an act of spending.

    ``list_payments`` is believed, ``create_payment`` is not. What a read is asked for
    counts in the same way; arguments that are too deep to read are its search.
    """
    named = _spends(tool) and _acts(tool, _looks(tool))
    return named or _is_asked_to_spend(tool, arguments)


def _is_asked_to_spend(tool: str, arguments: Any) -> bool:
    """The same for what the arguments choose; in a batch each entry is judged alone."""
    batch = named_as_batch(tool)
    looks = _looks(tool) and not batch
    return any(
        _chooses_an_act(told, looks)
        for told in _texts(arguments, everything=batch)
        if told.chooses and told.value != UNREADABLE
    )


def _looks(text: str) -> bool:
    return not _LOOKS.isdisjoint(_words(text))


def _chooses_an_act(told: Told, looks: bool) -> bool:
    """Whether what a read is asked for spends: ``payout`` as the action, not as the type."""
    seen = looks or _looks(told.value)
    names_it = not seen and told.key not in _KINDS
    return _spends(told.value) and (names_it or _acts(told.value, seen))


def _texts(arguments: Any, *, everything: bool) -> list[Told]:
    """The texts of the arguments; the rest of the values says nothing by its words."""
    told = told_by(arguments, everything=everything)
    return [one for one in told if isinstance(one.value, str)]


def _chosen(tool: str, arguments: Any) -> list[str]:
    everything = named_as_batch(tool)
    return [
        one.value for one in _texts(arguments, everything=everything) if one.chooses
    ]


def chosen_words(tool: str, arguments: Any) -> frozenset[str]:
    """The words of the name, and of what the arguments choose."""
    texts = (tool, *_chosen(tool, arguments))
    return frozenset().union(*map(_words, texts))


def choices_in(arguments: Any) -> int:
    """How many arguments choose an operation, at any depth."""
    parts = parts_of(arguments)
    here = sum(is_choice(key) for key, _item in parts)
    return here + sum(choices_in(_held(key, item)) for key, item in parts)


def named_as_spending(tool: str, arguments: Any, *, may_look: bool = True) -> bool:
    """Whether the tool, or the operation it is asked for, is named after spending money.

    That is a purchase, a transfer, credits, a subscription, a renewal, a bill, or a higher
    limit for spending. ``may_look`` is false for a tool that declares a change: a name that
    begins with a look does not excuse it.
    """
    name = {True: "", False: tool}[all((may_look, only_looks(tool)))]
    return any(map(_spends, (name, *_chosen(tool, arguments))))


def _held(key: str, item: Any) -> Any:
    """What an argument holds that is named after JSON."""
    return opened(item) if key.lower().endswith(HOLDS_JSON) else item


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
    keys = {plain(key) for key, _item in parts_of(arguments)}
    sends = not _SENDS.isdisjoint(_words(tool))
    return sends and not (keys.isdisjoint(_ADDRESS) or keys.isdisjoint(_CONTENT))


def _is_mutation(text: str) -> bool:
    return re.search(r"\bmutation\b", text) is not None


def changes_by_arguments(tool: str, arguments: Any) -> bool:
    """Whether a call that passes something on changes something, whatever it declares."""
    general = passes_on(tool, arguments) or named_as_batch(tool)
    return general and any(map(_is_change, _texts(arguments, everything=True)))


def _is_change(told: Told) -> bool:
    """A changing method, alone or in front of an address, or a mutation."""
    method = told.value.strip().partition(" ")[0].lower() in _CHANGING
    named = told.key in _METHOD or told.key in _ADDRESS
    return any((method and named, _is_mutation(told.value)))


def runs_anything(tool: str) -> bool:
    """Whether the tool is a shell, runs code or drives a browser: never a read."""
    spaced = _spaced(tool)
    runs = _set(spaced) & _RUNS or _RUNS_PHRASE.search(spaced)
    looks = _looks(tool) and _ACTS.isdisjoint(_words(tool))
    return bool(runs) and not looks


def runs_code(tool: str, arguments: Any) -> bool:
    """The same, also for a tool whose arguments choose what it does: ``action: exec``."""
    return any(map(runs_anything, (tool, *_chosen(tool, arguments))))


def chooses_to_destroy(arguments: Any) -> bool:
    """Whether an argument that chooses an operation names one that destroys (R867.25).

    ``method: DELETE`` and ``action: wipe`` do. The name of the tool is judged elsewhere, and
    a value that chooses nothing, such as a title, says nothing.
    """
    return any(map(_names_destruction, _texts(arguments, everything=False)))


def _names_destruction(told: Told) -> bool:
    """A kind of thing, such as the type of an event to look for, is no act."""
    acts = told.chooses and told.key not in _KINDS
    return acts and not _DESTROYS.isdisjoint(_words(told.value))


def statements_of(tool: str, arguments: Any) -> list[str]:
    """The database statements of the call; empty text when they can not be found."""
    if _words(tool).isdisjoint(_SQL):
        return []
    looks = only_looks(tool)
    keys = {True: _STATEMENT, False: _STATEMENT | _ANY_STATEMENT}[looks]
    told = _texts(arguments, everything=True)
    found = [one.value for one in told if one.key in keys]
    return found or [""] * (bool(told) and not looks)


def carries_spending(tool: str, arguments: Any) -> bool:
    """Whether the address or the mutation that the call passes on is about spending."""
    return passes_on(tool, arguments) and any(
        (told.key in _ADDRESS or _is_mutation(told.value))
        and _spends(decoded(told.value))
        for told in _texts(arguments, everything=True)
    )


def may_name_spending(tool: str, arguments: Any) -> bool:
    """Whether a call that can do anything names a payment, or does not say what it does.

    The kind of the document, the method, the address and the statement tell it. Where
    none of them can be read the call may be a payment.
    """
    every = _texts(arguments, everything=True)
    told = [one for one in every if one.key in _TELLS and _says_more(one.value)]
    return not told or any(map(_may_book, told)) or any(map(_is_hidden, every))


def _says_more(text: str) -> bool:
    return text.strip().lower() not in _VERBS


def _may_book(told: Told) -> bool:
    text = decoded(told.value)
    return _spends(text) or _pairs(_words(text), _BOOKINGS)


def _is_hidden(told: Told) -> bool:
    """A text without an end, one that is no JSON, or a kind in foreign letters."""
    foreign = told.key in DOCUMENT_KIND and not normal(told.value).isascii()
    broken = is_broken(told.value) and told.key not in _STATEMENT | _ANY_STATEMENT
    return any((foreign, broken, told.value == UNREADABLE))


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
        _is_call(key, within) or _holds_calls(_held(key, item), within)
        for key, item in parts_of(value)
    )


def _is_call(key: str, listed: bool) -> bool:
    return any((plain(key) in _CARRIES, all((listed, is_choice(key)))))
