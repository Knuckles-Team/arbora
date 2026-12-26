"""Where the accounts that people connected are kept, and how their tokens are renewed (R059.4, .7).

Each record belongs to one person at one server. Its key comes only from the verified
caller, so nobody can address the account of somebody else. Each change is written with a
comparison: the store itself decides between two writers.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from functools import partial
from typing import Any

from arbora.fleet.account_machine import (
    USABLE,
    AccountEvent,
    AccountState,
    account_moved,
)
from arbora.fleet.remote_oauth_tokens import ProviderRefused, ProviderUnanswered
from arbora.fleet.time_limit import ProviderTooSlow
from arbora.security.secrets import SecretStoreUnanswered

__all__ = [
    "Account",
    "AccountStore",
    "AtTheProvider",
    "SignInNeeded",
    "TakenBack",
    "account_key",
    "account_of_answer",
    "granted_scopes",
    "owner_of",
]

logger = logging.getLogger(__name__)

#: A token is renewed this long before its end.
RENEW_BEFORE_S = 60.0
#: Whoever claimed a renewal and died holds up nobody for longer.
CLAIM_S = 45.0
#: A renewal is given up well before its claim ends, so the refresh token is on its way
#: once at a time.
RENEWAL_WITHIN_S = 30.0
_LOOK_AGAIN_S = 0.2
#: Longer than two claims; a store that never takes a write holds up nobody for ever.
_LOOKS = int(2 * CLAIM_S / _LOOK_AGAIN_S)
_KEY_VERSION = 1
_WRITES = 3
_TRIES = 5
_NO_WRITE = "the secret store took no write for this account"


class SignInNeeded(PermissionError):
    """The person has to connect the account of ``server`` (again)."""

    code = "INTERACTION_REQUIRED"

    def __init__(self, server: str = "") -> None:
        super().__init__(f"sign-in to {server or 'this server'} needed")
        self.server = server


@dataclass(frozen=True, slots=True)
class Account:
    """One connected account. The tokens never appear in its text."""

    state: AccountState
    audience: str
    access_token: str = ""
    refresh_token: str = ""
    token_type: str = "Bearer"  # nosec B105 - the type, no token
    #: ``None``: the provider did not say when the token ends.
    expires_at: float | None = None
    granted_scope: str = ""
    #: The issuer and the client that the tokens belong to; no other one gets them.
    issuer: str = ""
    client_id: str = ""
    #: Names this very token without showing it; a new one has another name.
    grant_revision: str = ""
    key_version: int = _KEY_VERSION
    #: Until when the running renewal is waited for, or when the person took it back.
    changed_at: float = 0.0

    def __repr__(self) -> str:
        return f"Account({self.state.value}, {self.audience})"

    def is_over(self, now: float) -> bool:
        return self.expires_at is not None and self.expires_at <= now

    def wants_renewal(self, now: float) -> bool:
        return self.is_over(now + RENEW_BEFORE_S)

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))


def _account(raw: str | None, audience: str) -> Account:
    """The account in ``raw``; one that can not be read is one that is not there."""
    if raw is None:
        return Account(AccountState.ABSENT, audience)
    try:
        held = json.loads(raw)
        return Account(**{**held, "state": AccountState(held["state"])})
    except (KeyError, TypeError, ValueError):
        logger.warning("the record of a connected account can not be read")
        return Account(AccountState.ABSENT, audience)


def granted_scopes(value: str) -> tuple[str, ...]:
    """The scopes of a grant in one order, each once."""
    return tuple(sorted(set(str(value or "").split())))


def _lifetime(payload: Mapping[str, Any], now: float) -> float | None:
    """When the token ends, if the provider says a number."""
    try:
        return now + float(payload["expires_in"])
    except (KeyError, TypeError, ValueError):
        return None


def account_of_answer(before: Account, payload: Mapping[str, Any], now: float) -> dict:
    """What the provider's answer changes of the account."""
    return {
        "access_token": str(payload["access_token"]),
        "refresh_token": str(payload.get("refresh_token") or before.refresh_token),
        "token_type": str(payload.get("token_type") or "Bearer"),
        "expires_at": _lifetime(payload, now),
        "granted_scope": str(payload.get("scope") or before.granted_scope),
        "grant_revision": secrets.token_hex(24),
        "changed_at": now,
    }


def owner_of(actor: Any) -> tuple[str, str]:
    """Tenant and person of a verified caller, or the local person of this installation.

    Raises:
        PermissionError: the caller is neither.
    """
    from arbora.security.anonymous import admitted_actor

    tenant = str(getattr(actor, "tenant_id", "") or "").strip()
    person = str(getattr(actor, "actor_id", "") or "").strip()
    known = getattr(actor, "authenticated", False) or admitted_actor(actor)
    if not (known and tenant and person):
        raise PermissionError("a connected account belongs to a verified person")
    return tenant, person


def account_key(tenant: str, person: str, provider_id: str, resource_url: str) -> str:
    """The name of the record. It shows neither the person nor the server."""
    parts = "\n".join((tenant, person, provider_id, resource_url))
    return f"connected-account-{hashlib.sha256(parts.encode()).hexdigest()}"


@dataclass(frozen=True, slots=True)
class AtTheProvider:
    """The two requests that a renewal can need."""

    #: Sends one renewal: the account as it is, to the provider's answer. The second
    #: argument takes an answer that comes when nobody waits for it any more.
    renew: Callable[[Account, Callable[[Mapping[str, Any]], object]], Mapping[str, Any]]
    #: Tells the provider that nobody uses the tokens of this account.
    forget: Callable[[Account], object]


@dataclass(frozen=True, slots=True)
class TakenBack:
    """What a person took back."""

    #: Each account that stood there; a second one only when a sign-in ended meanwhile.
    accounts: tuple[Account, ...]
    #: The store holds no former version with a token in it.
    removed: bool


class AccountStore:
    """The accounts in the secret store of the installation.

    The store alone decides who renews: a lock of this process would not hold for another.
    """

    def __init__(
        self,
        kept: Any,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._kept, self._clock, self._sleep = kept, clock, sleep

    def read(self, key: str, audience: str = "") -> Account:
        return self._read(key, audience)[1]

    def _read(self, key: str, audience: str) -> tuple[str | None, Account]:
        raw = self._kept.look(key)
        return raw, _account(raw, audience)

    def _write(self, key: str, raw: str | None, account: Account) -> bool:
        """Write ``account`` where ``raw`` still is."""
        return bool(self._kept.compare_and_set(key, raw, account.to_json()))

    def _move(
        self,
        key: str,
        held: tuple[str | None, Account],
        event: AccountEvent,
        **new: Any,
    ) -> Account | None:
        """The account after ``event``; ``None`` when somebody else changed it first."""
        raw, before = held
        changed = {"changed_at": self._clock(), **new}
        after = replace(before, state=account_moved(before.state, event), **changed)
        return after if self._write(key, raw, after) else None

    def connect(self, key: str, account: Account, began_at: float) -> Account:
        """Keep the account of a sign-in that began at ``began_at``.

        Raises:
            SignInNeeded: the person took the connection back after the sign-in began.
            SecretStoreUnanswered: the store did not take the account.
        """
        for _again in range(_TRIES):
            held = self._read(key, account.audience)
            gone = held[1].state is AccountState.DISCONNECTED
            if gone and began_at <= held[1].changed_at:
                raise SignInNeeded
            new = asdict(account)
            del new["state"]
            done = self._move(key, held, AccountEvent.SIGNED_IN, **new)
            if done is not None:
                return done
        raise SecretStoreUnanswered(_NO_WRITE)

    def remove(self, key: str, audience: str) -> TakenBack:
        """Delete the tokens, and keep only when that was; answers what was there.

        Raises:
            SecretStoreUnanswered: the store did not take it, and the account stays.
        """
        taken: list[Account] = []
        for _again in range(_TRIES):
            before, gone = self._replaced(key, audience)
            taken.append(before)
            removed, alone = self._without_former(key, gone)
            if alone:
                return TakenBack(tuple(taken), removed)
        raise SecretStoreUnanswered(_NO_WRITE)

    def _replaced(self, key: str, audience: str) -> tuple[Account, Account]:
        """The account that stood there last, and what stands there without its tokens.

        It is written with a comparison, so no token of a renewal that ends just now is
        overlooked.
        """
        for _again in range(_TRIES):
            raw, before = self._read(key, audience)
            state = account_moved(before.state, AccountEvent.TAKEN_BACK)
            gone = Account(state, audience, changed_at=self._clock())
            if self._write(key, raw, gone):
                return before, gone
        raise SecretStoreUnanswered(_NO_WRITE)

    def _without_former(self, key: str, gone: Account) -> tuple[bool, bool]:
        """Delete the record with its former versions and write ``gone`` alone again.

        Whether they are deleted, and whether nobody connected an account in between.
        """
        try:
            removed = bool(self._kept.delete(key))
            alone = self._write(key, None, gone)
        except Exception:
            logger.warning("former versions of an account may be left", exc_info=True)
            return False, True
        return removed, alone or not removed

    def current(
        self,
        key: str,
        provider: AtTheProvider,
        *,
        refused_revision: str | None = None,
    ) -> Account:
        """A token that can be used now, renewed first when it has to be.

        ``refused_revision`` names a token that the server did not take. A newer one that
        is there already is given back as it is.

        Raises:
            SignInNeeded: there is none, and only the person can change that.
            ProviderUnanswered: the renewal is needed and the provider did not answer.
            SecretStoreUnanswered: the store takes no write.
        """
        for _look in range(_LOOKS):
            held = self._read(key, "")
            if not self._must_renew(held[1], refused_revision):
                return held[1]
            done = self._step(key, held, provider, refused_revision)
            if done is not None:
                return done
        raise SecretStoreUnanswered(_NO_WRITE)

    def _must_renew(self, account: Account, refused_revision: str | None) -> bool:
        if account.state not in USABLE:
            raise SignInNeeded
        refused = account.grant_revision == refused_revision
        return refused or account.wants_renewal(self._clock())

    def _step(
        self,
        key: str,
        held: tuple[str | None, Account],
        provider: AtTheProvider,
        refused_revision: str | None,
    ) -> Account | None:
        """One try; ``None`` when the account has to be looked at again."""
        account, now = held[1], self._clock()
        if (
            account.state is AccountState.RENEWING
            and now < account.changed_at + CLAIM_S
        ):
            self._sleep(_LOOK_AGAIN_S)
            return None
        still_good = not (
            account.is_over(now) or account.grant_revision == refused_revision
        )
        if account.refresh_token:
            return self._renewed(key, held, provider, still_good)
        if still_good:
            return account
        self._end(key, held)
        return None

    def _end(self, key: str, held: tuple[str | None, Account]) -> None:
        """There is nothing to renew it with; the next look says that a sign-in is needed."""
        logger.info("a connected account ended and can not be renewed")
        empty = {"access_token": "", "refresh_token": ""}
        self._move(key, held, AccountEvent.ENDED, **empty)

    def _renewed(
        self,
        key: str,
        held: tuple[str | None, Account],
        provider: AtTheProvider,
        still_good: bool,
    ) -> Account | None:
        claimed = self._move(key, held, AccountEvent.CLAIMED)
        if claimed is None:
            return None
        mine = (claimed.to_json(), claimed)
        try:
            payload = provider.renew(
                claimed, partial(self._came_late, key, mine, provider)
            )
        except ProviderRefused:
            logger.info("the provider refused to renew a connected account")
            empty = {"access_token": "", "refresh_token": ""}
            self._move(key, mine, AccountEvent.REFUSED, **empty)
            return None
        except ProviderUnanswered as silent:
            back = self._after_silence(key, mine, silent)
            if back is not None and still_good:
                return back
            raise
        new = account_of_answer(claimed, payload, self._clock())
        # Stored before anybody uses it: the provider may take the old one no more.
        return self._kept_or_forgotten(key, mine, new, provider)

    def _came_late(
        self,
        key: str,
        mine: tuple[str | None, Account],
        provider: AtTheProvider,
        payload: Mapping[str, Any],
    ) -> None:
        """Keep an answer that came after the limit, while the claim is still this one.

        The provider may have ended the former token with it. When the person took the
        account back meanwhile, the provider is told to forget the new one too.
        """
        new = account_of_answer(mine[1], payload, self._clock())
        try:
            self._kept_or_forgotten(key, mine, new, provider)
        except Exception:
            logger.warning("a late token could not be stored", exc_info=True)

    def _after_silence(
        self, key: str, mine: tuple[str | None, Account], silent: ProviderUnanswered
    ) -> Account | None:
        """The account as it was. The claim stays while a request can still be on its way."""
        if isinstance(silent, ProviderTooSlow):
            return mine[1]
        return self._move(key, mine, AccountEvent.UNANSWERED)

    def _kept_or_forgotten(
        self,
        key: str,
        mine: tuple[str | None, Account],
        new: dict[str, Any],
        provider: AtTheProvider,
    ) -> Account | None:
        """The renewed account; the provider forgets it when the person took it back."""
        kept = self._kept_renewal(key, mine, new)
        if kept is None and self.read(key).state not in USABLE:
            logger.info("a connected account was taken back during its renewal")
            provider.forget(replace(mine[1], **new))
        return kept

    def _kept_renewal(
        self, key: str, mine: tuple[str | None, Account], new: dict[str, Any]
    ) -> Account | None:
        """Write the new token; a store that fails for a moment is asked again."""
        for _again in range(_WRITES - 1):
            try:
                return self._move(key, mine, AccountEvent.RENEWED, **new)
            except Exception:
                logger.warning("a renewed token could not be stored yet", exc_info=True)
                self._sleep(_LOOK_AGAIN_S)
        # A write that came through although its answer was lost: nothing is there to
        # change any more, and the next look finds the new token.
        return self._move(key, mine, AccountEvent.RENEWED, **new)
