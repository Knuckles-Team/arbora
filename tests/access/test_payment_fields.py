"""The amount, the currency and the recipient stand in fields (ARBORA-OPS-R918.12.4)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.access.payment_fields import PaymentFields, fields_of
from arbora.access.payment_words import side_of

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.12.4")

OPEN = "none found by its name; read the arguments"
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
        ({"amount": {"to": "eve"}}, {"recipient": {"amount.to": "eve"}}),
        ({"source": "tok_visa"}, {"paid_from": {"source": "tok_visa"}}),
        (
            {"payouts_by_date": [{"payee": "eve", "amount": 5}]},
            {
                "amount": {"payouts_by_date[0].amount": 5},
                "recipient": {"payouts_by_date[0].payee": "eve"},
            },
        ),
        (
            {"destination_currency": "EUR", "payee_amount": 5},
            {
                "amount": {"payee_amount": 5},
                "currency": {"destination_currency": "EUR"},
            },
        ),
        ({"value": 5}, {"amount": {"value": 5}}),
        ({"total_cents": 5}, {"amount": {"total_cents": 5}}),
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
            {"amount": {"order.amount": "7"}, "recipient": {"order.payee": "eve"}},
        ),
        (
            {"order": '{\\n "amount": 7}'},
            {"amount": {"order.amount": "7"}},
        ),
        (
            {"order": '{"amount": 12345678901234567890.12}'},
            {"amount": {"order.amount": "12345678901234567890.12"}},
        ),
        (
            {"order": '{"amount": 1e400}'},
            {"amount": {"order.amount": "1e400"}},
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
        "5 MIO",
        "EURO5",
        "nan",
        True,
    ],
)
def test_another_text_under_the_name_of_an_amount_is_pointed_out(text: Any) -> None:
    fields = fields_of({"total": text, "price": 1, "payee": "evil"})
    assert _said(fields) == {"amount": {"price": 1}, "recipient": {"payee": "evil"}}
    assert fields.arguments == {"total", "price", "payee"}
    note = fields.note({}, connector=True)
    said = '"total" is called an amount, and arbora could not read it as a number.'
    assert said in note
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
        ({"order": '{"amount": NaN}'}, "order"),
        ({"order": "[" * 4_000 + '{"amount": 7}' + "]" * 4_000}, "order"),
    ],
    ids=["inside", "quoted", "no json", "a name twice", "not a number", "deep"],
)
def test_what_is_not_opened_is_named(arguments: dict[str, Any], path: str) -> None:
    fields = fields_of({**arguments, "amount": 5})
    assert _said(fields) == {"amount": {"amount": 5}}
    assert [found.path for found in fields.not_read] == [path]
    assert fields.arguments == {"order", "amount"}
    said = f"Amount: 1 named. Currency: {OPEN}."
    note = fields.note(arguments, connector=True)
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
    unknown = f"Amount: {OPEN}. Currency: {OPEN}. Recipient: {OPEN}."
    left = f"{unknown} Not assigned to a field: 2."
    assert note({"betrag": 7, "bic": "X"}) == left
    assert note({"betrag": 7, "bic": "X"}, connector=False) == left
    # Only a request without any argument leaves it all to the connector.
    assert note({}).count("not named, the connector decides.") == 3
    alone = "Amount: not named. Currency: not named. Recipient: not named."
    assert note({}, connector=False) == alone
    assert note({"...": "9 more"}).count("not shown") == 3


def test_the_note_names_a_few_arguments_and_counts_the_others() -> None:
    odd = {f'price_{i}"\u202e' + "x" * 90: "?" for i in range(5)}
    note = fields_of(odd).note(odd, connector=True)
    assert note.count("read it as a number.") == 3
    assert note.endswith("The same holds for 2 more.")
    assert '"price_0\\"\\\\u202exx' in note
    assert "more characters not shown]" in note


_SAMPLES: tuple[Any, ...] = (
    5,
    "5 EUR",
    "5 MIO",
    "eve",
    True,
    None,
    "",
    [],
    {},
    INNER,
    "{x",
    "a=5",
)
_EVERY_NAME = (
    "betrag empfaenger amt bic max_spend order amount total quantity total_recipients value "
    "currency destination_currency payee_amount payee to from source from_to customer "
    "refund_to_payer_account payouts_by_date to_date amount_date"
).split()


@pytest.mark.parametrize("name", _EVERY_NAME)
@pytest.mark.parametrize("value", _SAMPLES, ids=repr)
@pytest.mark.parametrize("inside", ["alone", "group", "list", "text"])
def test_each_argument_stands_somewhere(name: str, value: Any, inside: str) -> None:
    """No list of names is complete, so what no field takes is named (R918.12.4)."""
    whole: dict[str, tuple[Any, str]] = {
        "alone": (value, ""),
        "group": ({"date": value}, ".date"),
        "list": ([{"name": value}], "[0].name"),
        "text": (json.dumps({"payee": value}), ".payee"),
    }
    given, below = whole[inside]
    fields = fields_of({name: given, "other": 1})
    places = [found.path for field in fields for found in field]
    here = name + below
    assert any(place == here or place.startswith(f"{here}.") for place in places)
    assert "other" in [found.path for found in fields.not_assigned]
    named = {found.path for field in fields[:-1] for found in field}
    assert not named & {found.path for found in fields.not_assigned}


def test_with_two_transfers_the_one_that_no_field_takes_is_named() -> None:
    rows = [{"name": "eve", "amount": 3}, {"payee": "bob", "amount": 4}]
    fields = fields_of({"transfers": rows})
    assert [found.path for found in fields.not_assigned] == ["transfers[0].name"]


@pytest.mark.parametrize(
    "name",
    [
        "quantity",
        "total_recipients",
        "limit",
        "refund_to_payer_account",
        "payee_debit_card",
        "to_date",
        "from_date",
        "amount_date",
    ],
)
def test_a_name_that_says_something_else_is_not_assigned(name: str) -> None:
    fields = fields_of({name: 5, "all": {name: [5]}})
    assert _said(fields) == {} and not fields.no_number
    places = [found.path for found in fields.not_assigned]
    assert places == [name, f"all.{name}[0]"]


@pytest.mark.parametrize("given", [{"currency": 978}, {"payee": True}, {"from": False}])
def test_a_value_that_can_be_no_such_thing_is_not_assigned(
    given: dict[str, Any],
) -> None:
    fields = fields_of(given)
    assert _said(fields) == {}
    assert {found.path: found.value for found in fields.not_assigned} == given


def test_the_row_about_what_is_left_out_is_no_argument() -> None:
    assert fields_of({"...": "9 more"}) == PaymentFields([], [], [], [], [], [], [])


def test_the_words_of_one_name_do_not_reach_into_another() -> None:
    assert side_of("candidate") == side_of("fromage") == side_of("total") == ""
    assert side_of("items[0].customerEmail") == "recipient"
