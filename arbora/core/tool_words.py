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

__all__ = [
    "choices_in",
    "has_other_sense",
    "is_open_batch",
    "named_as_batch",
    "named_as_general",
    "named_as_spending",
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
    (_set("bridge"), _set("token tokens")),
    (_set("accept"), _set("quote quotes offer offers")),
    (_set("sign"), _set("contract contracts")),
    (_set("open"), _set("position positions")),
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
    r"|fetch (?:\w+ )?urls?|type text)\b"
)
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
_TOO_DEEP = "pay"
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
        "firefly_iii_get_bill",
        "firefly_iii_get_subscriptions_ac",
        "firefly_iii_insight_expense_bill",
        "firefly_iii_insight_expense_no_bill",
        "firefly_iii_insight_transfer_category",
        "firefly_iii_insight_transfer_no_category",
        "firefly_iii_insight_transfer_no_tag",
        "firefly_iii_insight_transfer_tag",
        "firefly_iii_insight_transfer_total",
        "firefly_iii_insight_transfers",
        "firefly_iii_list_attachment_by_bill",
        "firefly_iii_list_bill",
        "firefly_iii_list_bill_by_currency",
        "firefly_iii_list_bill_by_object_group",
        "firefly_iii_list_rule_by_bill",
        "firefly_iii_list_transaction_by_bill",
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
        "microsoft_get_subscription",
        "microsoft_list_subscriptions",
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
        "seerr_get_user_id_push_subscription_endpoint",
        "seerr_get_user_id_push_subscriptions",
        "seerr_post_user_register_push_subscription",
        "servicenow_get_activity_subscriptions",
        "sonarr_put_delayprofile_reorder_id",
        "vaultwarden_get_billing_metadata",
        "vaultwarden_get_billing_warnings",
        "vaultwarden_get_self_host_billing_metadata",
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
