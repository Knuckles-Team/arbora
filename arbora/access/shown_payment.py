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
from arbora.access.masked_rows import MASK, in_plain_signs
from arbora.access.shown_arguments import LEFT_OUT, is_cut

__all__ = ["require_readable_payment"]

_REASON = "payment_not_shown"
#: Every mask that arbora and the connector SDK write has this word.
_MASKED = "REDACTED"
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
#: What a payment is about; no argument named after it is a credential.
_OF_THE_PAYMENT = re.compile(
    r"(?:^|_)(?:to|payee|recipient|receiver|beneficiary|creditor|destination|dest|iban"
    r"|amount|price|total|sum|quantity|currency|coin|asset)(?:_|$)"
)
_LONGEST = 80
_UNREAD = "{what}, so nobody can see everything that this payment does. Nothing can approve it. "
_ASK_AGAIN = (
    "Ask for it again with values that can be read, and without a secret in their place"
)
#: The person can not change this one: only a release of the connector does.
_UPDATE = (
    "The connector {server} does not say which values of this tool are secret, so arbora "
    "hides them. Update the connector to a release that says it, then ask again"
)
_LEFT = "the request has more arguments than are shown"
_NOTHING = "the request does not say what is paid"


def _words(name: str) -> str:
    """``payeeToken`` as ``payee_token``."""
    apart = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return re.sub(r"[^a-z0-9]+", "_", apart.lower()).strip("_")


def _is_credential(path: str) -> bool:
    parts = [_words(part) for part in path.split(".")]
    paid = any(map(_OF_THE_PAYMENT.search, parts))
    return not paid and _CREDENTIAL.search(parts[-1]) is not None


def _declared(grant: Mapping[str, Any]) -> frozenset[str]:
    """The arguments that the connector declares secret, as the plan recorded them."""
    return frozenset(_read(grant, "declared_secrets") or ())


def _is_closed(name: str, value: Any, declared: frozenset[str]) -> bool:
    """Whether a row leaves open what is paid."""
    if is_cut(name) or is_cut(value):
        return True
    text = f"{name} {json.dumps(value, default=str)}"
    if _MASKED not in text:
        return False
    path = _INDEX.sub("", name.removeprefix(_ARGUMENTS))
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
        return _LEFT
    closed = [name for name, value in rows.items() if _is_closed(name, value, declared)]
    return f"{in_plain_signs(closed[0])[:_LONGEST]} is hidden" if closed else None


def _next_step(grant: Mapping[str, Any]) -> str:
    """What helps: another request, or first a release of the connector."""
    rows = _rows(grant) or {}
    if not {"server", "tool"} <= rows.keys() or grant.get("declared_secrets"):
        return _ASK_AGAIN
    return _UPDATE.format(server=in_plain_signs(str(rows.get("server")))[:_LONGEST])


def require_readable_payment(grant: Mapping[str, Any]) -> None:
    """Refuse a payment of which a person can not read everything.

    Raises:
        ApprovalRefusal: with the first argument that is hidden.
    """
    what = _hidden(grant)
    if what is not None:
        said = _UNREAD.format(what=what) + _next_step(grant)
        raise ApprovalRefusal("APPROVAL_REQUIRED", _REASON, said)
