"""The checks that a sign-in at the provider was made for one confirmation (ARBORA-OPS-R918.12.1).

A person confirms what arbora's own page shows by signing in again. The proof says that
the account signed in again for exactly this confirmation. It says nothing about a second
factor. Nothing here reads or writes anywhere: the caller verifies the signature, issuer
and audience of the token, and seals and consumes the entries.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

__all__ = [
    "FRESH_MS",
    "TOLERANCE_MS",
    "FreshBinding",
    "FreshSignIn",
    "FreshSignInRefused",
    "RequiredMethods",
    "check_fresh",
    "fresh_from_claims",
    "proves_second_factor",
]

#: How old a sign-in may be when the confirmation takes effect.
FRESH_MS = 300_000
#: For two clocks that differ, and for ``auth_time``, which has whole seconds only.
TOLERANCE_MS = 5_000
_PURPOSES = frozenset({"approve", "call"})
_FORM = b"arbora/fresh-sign-in/v1\0"
#: The longest text a provider may name its method with.
_MAX_METHOD = 128
_MAX_METHODS = 16


class FreshSignInRefused(PermissionError):
    """The sign-in proves nothing for this confirmation; ``reason`` is a closed code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class RequiredMethods:
    """What the operator demands of a sign-in; empty demands nothing.

    One value of ``acr`` must match, and every value of ``amr`` must be named.
    """

    acr: tuple[str, ...] = ()
    amr: tuple[str, ...] = ()

    @property
    def demands(self) -> bool:
        return bool(self.acr or self.amr)


@dataclass(frozen=True, slots=True)
class FreshBinding:
    """The one confirmation a sign-in is for, by who, what and when it was started."""

    purpose: str
    tenant: str
    #: The item and its revision, or the id of the pending call.
    reference: str
    #: The digest of exactly what the page shows, the decision included.
    shown_digest: str
    #: The person of the directory, and the account the provider knows them by.
    person: str
    provider: str
    subject: str
    cookie_sha256: str
    #: From arbora's sealed entry, never from the browser.
    started_at_ms: int

    def __post_init__(self) -> None:
        texts = [
            value for name, value in asdict(self).items() if name != "started_at_ms"
        ]
        if self.purpose not in _PURPOSES:
            raise ValueError("a fresh sign-in has a known purpose")
        if not all(isinstance(text, str) and text for text in texts):
            raise ValueError("a fresh sign-in names every part of its confirmation")
        if type(self.started_at_ms) is not int or self.started_at_ms <= 0:
            raise ValueError("a fresh sign-in has a start")

    def digest(self) -> str:
        body = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(_FORM + body.encode()).hexdigest()


def _proof_text(content: Mapping[str, Any], name: str) -> str:
    text = content.get(name)
    if not isinstance(text, str):
        raise FreshSignInRefused("changed")
    return text


@dataclass(frozen=True, slots=True)
class FreshSignIn:
    """What one checked sign-in proves, to be sealed and used once."""

    binding_digest: str
    purpose: str
    provider: str
    subject: str
    auth_time_ms: int
    #: How the person signed in, as far as the provider says; ``None`` and empty mean
    #: that it did not say.
    acr: str | None = None
    amr: tuple[str, ...] = ()

    @classmethod
    def unsealed(cls, content: Mapping[str, Any]) -> FreshSignIn:
        """The proof of a consumed entry, which holds its fields as JSON."""
        at = content.get("auth_time_ms")
        if type(at) is not int:
            raise FreshSignInRefused("changed")
        return cls(
            binding_digest=_proof_text(content, "binding_digest"),
            purpose=_proof_text(content, "purpose"),
            provider=_proof_text(content, "provider"),
            subject=_proof_text(content, "subject"),
            auth_time_ms=at,
            acr=_method(content.get("acr")),
            amr=_methods(content.get("amr")),
        )


def fresh_from_claims(
    claims: Mapping[str, Any],
    binding: FreshBinding,
    *,
    nonce: str,
    now_ms: int,
    required: RequiredMethods | None = None,
) -> FreshSignIn:
    """The proof of a verified ID token, or :class:`FreshSignInRefused`.

    ``nonce`` is the one of the sealed entry, ``<random>.<binding digest>``. The token
    must carry the same.
    """
    _require_same_text(claims.get("nonce"), nonce, "changed")
    _require_same_text(nonce.rpartition(".")[2], binding.digest(), "changed")
    _require_same_text(claims.get("sub"), binding.subject, "other_person")
    auth_time_ms = _auth_time_ms(claims.get("auth_time"))
    _require_fresh(auth_time_ms, binding, now_ms)
    proof = FreshSignIn(
        binding_digest=binding.digest(),
        purpose=binding.purpose,
        provider=binding.provider,
        subject=binding.subject,
        auth_time_ms=auth_time_ms,
        acr=_method(claims.get("acr")),
        amr=_methods(claims.get("amr")),
    )
    _require_methods(proof, required or RequiredMethods())
    return proof


def check_fresh(proof: FreshSignIn, binding: FreshBinding, *, now_ms: int) -> None:
    """Judge a consumed proof again, at the moment the confirmation takes effect.

    ``binding`` is computed again from what is stored now, so a change of anything that
    the page showed refuses here.
    """
    if proof.purpose != binding.purpose:
        raise FreshSignInRefused("wrong_purpose")
    _require_same_text(proof.provider, binding.provider, "other_person")
    _require_same_text(proof.subject, binding.subject, "other_person")
    _require_same_text(proof.binding_digest, binding.digest(), "changed")
    _require_fresh(proof.auth_time_ms, binding, now_ms)


def _require_same_text(found: Any, expected: str, reason: str) -> None:
    if not isinstance(found, str) or not hmac.compare_digest(
        _bytes(found), _bytes(expected)
    ):
        raise FreshSignInRefused(reason)


def _bytes(text: str) -> bytes:
    """JSON may carry half a character; it compares as different and raises nothing."""
    return text.encode("utf-8", "surrogatepass")


def _auth_time_ms(auth_time: Any) -> int:
    """``auth_time`` in milliseconds. A provider leaves it out unless it is set up to say."""
    if type(auth_time) is not int:
        raise FreshSignInRefused("auth_time_missing")
    return auth_time * 1000


def _require_fresh(auth_time_ms: int, binding: FreshBinding, now_ms: int) -> None:
    """The person signed in after the start, not in the future and not long ago.

    The start matters: a provider may answer from a session it already had, and then
    nobody signed in for this confirmation.
    """
    if auth_time_ms > now_ms + TOLERANCE_MS:
        raise FreshSignInRefused("auth_time_future")
    if auth_time_ms < binding.started_at_ms - TOLERANCE_MS:
        raise FreshSignInRefused("auth_time_before_start")
    if now_ms - auth_time_ms > FRESH_MS:
        raise FreshSignInRefused("auth_time_old")


def _meets(proof: FreshSignIn, required: RequiredMethods) -> bool:
    level = not required.acr or proof.acr in required.acr
    return level and set(required.amr) <= set(proof.amr)


def _require_methods(proof: FreshSignIn, required: RequiredMethods) -> None:
    if not _meets(proof, required):
        raise FreshSignInRefused("strength_missing")


def proves_second_factor(proof: FreshSignIn, required: RequiredMethods) -> bool:
    """Whether the provider named what the installation demands; no demand proves nothing."""
    return required.demands and _meets(proof, required)


def _method(value: Any) -> str | None:
    named = isinstance(value, str) and 0 < len(value) <= _MAX_METHOD
    return value if named else None


def _methods(values: Any) -> tuple[str, ...]:
    listed: Iterable[Any] = values if isinstance(values, (list, tuple)) else ()
    return tuple(value for value in listed if _method(value))[:_MAX_METHODS]
