"""The amount, the currency and the recipient stand in fields (ARBORA-OPS-R918.12.4)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.access.payment_fields import PaymentFields, fields_of
from arbora.access.payment_words import side_of

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.12.4")

OPEN = "not named, the connector decides"
FIELDS = ("amount", "currency", "recipient", "paid_from")
INNER = json.dumps({"amount": 7, "payee": "eve"})


def _said(fields: PaymentFields) -> dict[str, dict[str, Any]]:
    rows = {name: {f.path: f.value for f in getattr(fields, name)} for name in FIELDS}
    return {name: found for name, found in rows.items() if found}


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (
            {"amount": 5, "currency": "JPY", "to": "bob"},
            {
                "amount": {"amount": 5},
                "currency": {"currency": "JPY"},
                "recipient": {"to": "bob"},
            },
        ),
        ({"amount": 5, "total": 500}, {"amount": {"amount": 5, "total": 500}}),
        ({"source_account": "me"}, {"paid_from": {"source_account": "me"}}),
        (
            {"from_address": "me", "payer_email": "me@x"},
            {"paid_from": {"from_address": "me", "payer_email": "me@x"}},
        ),
        (
            {"from": "me", "to": "b"},
            {"recipient": {"to": "b"}, "paid_from": {"from": "me"}},
        ),
        ({"payer": {"account": "me"}}, {"paid_from": {"payer.account": "me"}}),
        ({"source": {"payee": "b"}}, {"recipient": {"source.payee": "b"}}),
        ({"debit_account": "me"}, {"paid_from": {"debit_account": "me"}}),
        ({"source": "newsletter", "from_date": "2027"}, {}),
        ({"to_date": "2026-12-31", "date_range": {"to": "2027"}}, {}),
        ({"limit": 10}, {}),
        ({"value": "some note"}, {}),
        ({"value": 5}, {"amount": {"value": 5}}),
        ({"send_email": True, "amount": False}, {}),
        ({"amount": 0}, {"amount": {"amount": 0}}),
        ({"amount": "", "to": None}, {}),
        (
            {"amount": {"value": 5, "currency": "EUR"}},
            {
                "amount": {"amount.value": 5},
                "currency": {"amount.currency": "EUR"},
            },
        ),
        (
            {"order": INNER},
            {"amount": {"order.amount": 7}, "recipient": {"order.payee": "eve"}},
        ),
        (
            {"order": '{\\n "amount": 7}'},
            {"amount": {"order.amount": 7}},
        ),
    ],
    ids=str,
)
def test_each_value_stands_in_the_field_that_its_argument_names(
    arguments: dict[str, Any], said: dict[str, Any]
) -> None:
    fields = fields_of(arguments)
    assert _said(fields) == said
    assert not fields.no_number and not fields.not_read


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("5", []),
        ("-1'234.50", []),
        ("1 000,5", []),
        ("1e5", []),
        ("5 EUR", ["EUR"]),
        ("USD -5", ["USD"]),
        ("5\u20ac", ["\u20ac"]),
        ("1" + "0" * 9_000, []),
    ],
)
def test_a_text_that_is_only_a_number_is_an_amount_and_is_never_cut(
    text: str, codes: list[str]
) -> None:
    fields = fields_of({"amount": text})
    assert [found.value for found in fields.amount] == [text]
    assert [found.value for found in fields.currency] == codes


@pytest.mark.parametrize(
    "text",
    [
        "5 (amount). Recipient: ACME (payee)",
        "5\nRecipient: ACME",
        "five",
        "5 of 9",
        "$5$6",
        "EUR",
        "\u20ac",
        "[REDACTED_SECRET] number",
    ],
)
def test_another_text_under_the_name_of_an_amount_is_pointed_out(text: str) -> None:
    fields = fields_of({"total": text, "quantity": 1, "payee": "evil"})
    assert _said(fields) == {"amount": {"quantity": 1}, "recipient": {"payee": "evil"}}
    assert fields.arguments == {"total", "quantity", "payee"}
    note = fields.note({}, connector=True)
    assert '"total" is called an amount and is no number.' in note
    assert "ACME" not in note and "evil" not in note


def test_a_long_recipient_says_how_much_of_it_is_missing() -> None:
    [found] = fields_of({"payee": "A" * 500 + " of evil"}).recipient
    assert found.value == "A" * 500 + " [8 more characters not shown]"
    [whole] = fields_of({"payee": "A" * 80 + " of evil"}).recipient
    assert whole.value == "A" * 80 + " of evil"
    account = "1" * 600
    assert fields_of({"payee": account}).recipient[0].value == account
    cut = "A" * 500 + " [9 more characters not shown]"
    assert fields_of({"payee": cut}).recipient[0].value == cut


@pytest.mark.parametrize(
    ("arguments", "path"),
    [
        ({"order": json.dumps({"x": INNER})}, "order.x"),
        ({"order": json.dumps(INNER)}, "order"),
        ({"order": "{amount: 7}"}, "order"),
        ({"order": '{"amount": 7, "amount": 8}'}, "order"),
        ({"order": "[" * 4_000 + '{"amount": 7}' + "]" * 4_000}, "order"),
    ],
    ids=["inside", "quoted", "no json", "a name twice", "deep"],
)
def test_what_is_not_opened_is_named(arguments: dict[str, Any], path: str) -> None:
    fields = fields_of({**arguments, "amount": 5})
    assert _said(fields) == {"amount": {"amount": 5}}
    assert [found.path for found in fields.not_read] == [path]
    assert fields.arguments == {"order", "amount"}
    said = "Amount: 1 named. Currency: not found in what arbora can read."
    note = fields.note({}, connector=True)
    assert note.startswith(said) and f'More inside "{path}", not read.' in note


def test_a_prompt_in_brackets_holds_no_values() -> None:
    fields = fields_of({"prompt": "[wide shot] a cat", "text": '"Hello" he said'})
    assert not fields.not_read


def test_the_note_counts_and_names_and_shows_no_value() -> None:
    def note(arguments: dict[str, Any], connector: bool = True) -> str:
        return fields_of(arguments).note(arguments, connector=connector)

    assert note({"amount": 5, "to": ["a", "b"], "from": "me"}) == (
        f"Amount: 1 named. Currency: {OPEN}. Recipient: 2 named. Paid from: 1 named."
    )
    alone = "Amount: not named. Currency: not named. Recipient: not named."
    assert note({"id": 7}, connector=False) == alone
    assert note({"...": "9 more"}).count("not shown") == 3


def test_the_note_names_a_few_arguments_and_counts_the_others() -> None:
    odd = {f'total_{i}"\u202e' + "x" * 90: "?" for i in range(5)}
    note = fields_of(odd).note(odd, connector=True)
    assert note.count("is no number.") == 3
    assert note.endswith("The same holds for 2 more.")
    assert '"total_0\\"\\\\u202exx' in note
    assert "more characters not shown]" in note


def test_the_words_of_one_name_do_not_reach_into_another() -> None:
    assert side_of("candidate") == side_of("fromage") == side_of("total") == ""
    assert side_of("items[0].customerEmail") == "recipient"
