"""Whether a person can read what a payment costs and who gets it (ARBORA-OPS-R918.12.4).

Asked once, where a decision about a payment counts. A masked value could be the amount or
the recipient, also when the caller hid it by giving the same text as a password. So one
mask, one cut text or one argument left out keeps the payment closed. The only exception is
a credential: the connector declares the argument secret, and its name says so too.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from arbora.access.approval_refusal import ApprovalRefusal
from arbora.access.masked_rows import (
    IN_EVERY_MASK,
    LONGEST_READ,
    MASK,
    in_plain_signs,
)
from arbora.access.payment_words import says_what_is_paid, words_of
from arbora.access.shown_arguments import LEFT_OUT, is_cut
from arbora.core.answer_json import answer_default

__all__ = ["require_readable_payment"]

_REASON = "payment_not_shown"
#: One text or number that a mask covers; a group or a list could hold a recipient.
_ONE_VALUE = frozenset({f"{MASK} text", f"{MASK} number", f"{MASK} empty"})
_ARGUMENTS = "arguments."
_INDEX = re.compile(r"\[\d+\]")
#: The last words of an argument that is a credential. ``token`` alone is none: in a
#: payment it also names the coin that is paid with.
_CREDENTIAL = re.compile(
    r"(?:^|_)(?:password|passwd|passphrase|passcode|secret|api_?key|secret_key"
    r"|private_key|signing_key|access_key|credentials?|authorization|otp|totp|pin|cvv|cvc"
    r"|mnemonic|(?:access|auth|bearer|refresh|session|api|login|security)_?token)$"
)
_LONGEST = 80
_UNREAD = "{what}, so nobody can see everything that this payment does. Nothing can approve it. "
_ASK_AGAIN = (
    "Ask for it again with values that can be read, and without a secret in their place"
)
#: The connector declares a secret below an argument that came as a text, and arbora
#: could not say for certain where in the text it stands.
_AS_OBJECT = "Ask for it again and send this argument as an object, not as a text"
_FREE_BODY = "params_json"
#: The person can not change this one: only a release of the connector does.
_UPDATE = (
    "The connector {server} does not say which values of this tool are secret, so arbora "
    "hides them. Update the connector to a release that says it, then ask again"
)
_LEFT = "the request has more than an approval can show ({})"
#: How much is missing at the end of a text that was cut.
_MISSING = re.compile(r" \[(\d+) more characters not shown\]$")
_LONG = f"too long ({{}} characters are missing, {LONGEST_READ} can be shown)"
_NOTHING = "the request does not say what is paid"


def _is_credential(path: str) -> bool:
    last = words_of(path.rpartition(".")[2])
    return not says_what_is_paid(path) and _CREDENTIAL.search(last) is not None


def _declared(grant: Mapping[str, Any]) -> frozenset[str]:
    """The arguments that the connector declares secret, as the plan recorded them."""
    return frozenset(_read(grant, "declared_secrets") or ())


def _is_closed(name: str, value: Any, declared: frozenset[str]) -> bool:
    """Whether a row leaves open what is paid."""
    if is_cut(name) or is_cut(value):
        return True
    text = f"{name} {json.dumps(value, default=answer_default)}"
    if IN_EVERY_MASK not in text:
        return False
    path = _path(name)
    credential = path in declared and _is_credential(path)
    return not (credential and value in _ONE_VALUE)


def _read(grant: Mapping[str, Any], name: str) -> Any:
    """What the plan recorded under ``name``, or ``None`` when it can not be read."""
    try:
        return json.loads(str(grant.get(name) or "null"))
    except ValueError:
        return None


def _rows(grant: Mapping[str, Any]) -> dict[str, Any] | None:
    """What the plan shows of the request, or ``None`` when it shows nothing."""
    rows = _read(grant, "arguments")
    return rows if isinstance(rows, dict) else None


def _hidden(grant: Mapping[str, Any]) -> str | None:
    """What a person can not read of the payment, or ``None`` when all can be read."""
    rows, declared = _rows(grant), _declared(grant)
    if rows is None:
        return _NOTHING
    if LEFT_OUT in rows:
        return _LEFT.format(rows[LEFT_OUT])
    closed = (_said_of(n, v) for n, v in rows.items() if _is_closed(n, v, declared))
    return next(closed, None)


def _said_of(name: str, value: Any) -> str:
    """What is wrong with the row that keeps a payment closed."""
    missing = _MISSING.search(str(value))
    fault = _LONG.format(missing[1]) if missing else "hidden"
    return f"{in_plain_signs(name)[:_LONGEST]} is {fault}"


def _path(name: str) -> str:
    """The argument of a row, as a connector declares it, also inside a free body."""
    path = _INDEX.sub("", name.removeprefix(_ARGUMENTS))
    return path.removeprefix(f"{_FREE_BODY}.")


def _holds_a_secret_as_text(name: str, declared: frozenset[str]) -> bool:
    path = _path(name)
    below = any(one.startswith(f"{path}.") for one in declared)
    return below or (path == _FREE_BODY and bool(declared))


def _is_unread_text(grant: Mapping[str, Any]) -> bool:
    """Whether the first closed argument is a text with a declared secret in it."""
    rows, declared = _rows(grant) or {}, _declared(grant)
    if LEFT_OUT in rows:
        return False
    closed = (item for item in rows.items() if _is_closed(*item, declared))
    name, value = next(closed, ("", ""))
    return not is_cut(value) and _holds_a_secret_as_text(name, declared)


def _next_step(grant: Mapping[str, Any]) -> str:
    """What helps: another request, or first a release of the connector."""
    rows = _rows(grant) or {}
    if not {"server", "tool"} <= rows.keys() or grant.get("declared_secrets"):
        return _ASK_AGAIN
    return _UPDATE.format(server=in_plain_signs(str(rows.get("server")))[:_LONGEST])


def _what_helps(grant: Mapping[str, Any]) -> str:
    """The same, and first what the caller alone can change."""
    return _AS_OBJECT if _is_unread_text(grant) else _next_step(grant)


def require_readable_payment(grant: Mapping[str, Any]) -> None:
    """Refuse a payment of which a person can not read everything.

    Raises:
        ApprovalRefusal: with the first argument that is hidden.
    """
    what = _hidden(grant)
    if what is not None:
        said = _UNREAD.format(what=what) + _what_helps(grant)
        raise ApprovalRefusal("APPROVAL_REQUIRED", _REASON, said)
