"""One name for a person at every door (ARBORA-IDENTITY-R009.3).

A provider calls a person by its own subject. The engine calls the same person
``usr:<id>``, and grants, ownership, approvals and audit entries use that id. Every door
that verified a provider's token passes the caller through :class:`DirectoryPeople` once,
so nothing behind the doors sees the provider's subject as a name.

The engine creates the person at the first sign-in (``external_login``) and keeps the
roles that its mapping rules give. Arbora keeps no registry of people: it remembers which
id a token leads to, and asks the engine for the rights of that id at each request.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import logging
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Mapping
from types import MappingProxyType
from typing import Any, Protocol
from weakref import WeakValueDictionary

from arbora.core.settings import RuntimeConfig

from .actor_context import ActorContext, ActorType
from .own_process import NO_REQUEST
from .person_reading import (
    PersonReading,
    PresentRights,
    at_one_moment,
    held_by,
    keep_for_request,
    take_for_request,
)
from .proposer import acts_for_another, is_service
from .provider_claims import (
    EDITOR_CLAIM,
    SIGN_IN_CLIENTS,
    is_admitted,
    missing_claim,
    rule_claims,
    states_roles,
    unmapped_writer,
)
from .run_authority import CALLER_REVOCATIONS
from .tenant_rules import TenantRefused, tenant_claim, tenant_for
from .token_age import Cutoff, signed_in_at

__all__ = [
    "SENTENCES",
    "Arrival",
    "Directory",
    "DirectoryPeople",
    "PeopleSlot",
    "PersonRefused",
    "check_admitted",
    "client_of",
    "directory_people",
    "is_reserved_name",
    "states_a_person",
]

logger = logging.getLogger(__name__)
#: The audit note of a session whose token says nothing about rights beside its pages.
PAGES_ONLY = "stored rights: the token names only pages"

STORE_PREFIX = "usr:"
_RESERVED = frozenset(
    {"anonymous", "system", "health-probe", "bound-by-engine", "arbora:local-process"}
)
#: Claims that a provider writes only into the token of a person.
_PERSON_CLAIMS = (
    "email", "given_name", "family_name", "name", "upn",
    "sid", "nonce", "auth_time", "uid",
)  # fmt: skip
_SERVICE_ACCOUNT = "service-account-"
_MAX_HELD = 4096
#: How an engine call fails: refused, unreachable, too late, or outside its contract.
_FAULTS = (RuntimeError, OSError, ValueError, TypeError)

#: What the person is told. Each sentence names a next step and no detail of the account.
SENTENCES = MappingProxyType(
    {
        "SIGN_IN_NOT_SET_UP": "Sign-in is not set up yet. Ask the administrator to run this command on the host: arbora-identity setup",
        "PERSON_NOT_ADMITTED": "Your account may not use this installation. Ask the administrator for access.",
        "PERSON_REFUSED": "Your account is disabled or was not accepted. Ask the administrator.",
        "SECOND_FACTOR_REQUIRED": "Your account needs a second factor. Sign in with the browser.",
        "TENANT_UNRESOLVED": "The sign-in provider did not name your organisation.",
        "TENANT_DENIED": "Your account belongs to another organisation than this installation.",
        "CALLER_UNCLEAR": "The credential does not show whether a person or a service uses it. Ask the administrator to add the claim email to the access token.",
        "TOKEN_SUPERSEDED": "This sign-in has ended. Sign in again. If that is refused too, wait half a minute.",
        "TOKEN_TOO_LONG_LIVED": "This access token lives longer than arbora allows. Shorten the life of access tokens at the sign-in provider. Or allow up to 120 minutes: ARBORA_PERSON_TOKEN_MINUTES for people, ARBORA_SERVICE_TOKEN_MINUTES for services.",
        "NAME_RESERVED": "The name in this credential is reserved. Ask the administrator.",
        "RATE_LIMITED": "Many new people signed in just now. Try again in a minute.",
        "IDENTITY_UNAVAILABLE": "Sign-in can not be checked at the moment. Try again in a minute.",
    }
)
_NOT_SET_UP = frozenset(
    {"IDENTITY_NOT_INITIALIZED", "IDENTITY_NOT_AUTHORIZED", "IDENTITY_NOT_FOUND"}
)


_STATUS = MappingProxyType(
    {
        "IDENTITY_UNAVAILABLE": 503,
        "SIGN_IN_NOT_SET_UP": 503,
        "RATE_LIMITED": 429,
        "TOKEN_SUPERSEDED": 401,
        "TOKEN_TOO_LONG_LIVED": 401,
    }
)
#: New people in one minute; the engine's directory has room for 10,000 in all.
_NEW_PER_MINUTE = 60


class PersonRefused(PermissionError):
    """A verified token whose person may not come in, with a sentence for them."""

    def __init__(self, code: str, missing: str = "") -> None:
        """``missing`` names the claim that the provider would have to state."""
        self.code = code
        self.sentence = SENTENCES[code]
        if missing:
            self.sentence += (
                f" The claim {missing} is missing. Tell this to the administrator."
            )
        self.status_code = _STATUS.get(code, 403)
        super().__init__(self.sentence)


class Directory(Protocol):
    """The engine calls that naming a person needs."""

    async def sign_in(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """``external_login`` as the broker; the session it opens is closed again."""
        ...

    async def open_session(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """``external_login`` as the broker; the session it opens stays open."""
        ...

    async def session_holder(self, secret: str) -> str | None:
        """Whose live session this is; ``None`` when it ended, or never was."""
        ...

    async def end_session(self, secret: str) -> None:
        """End the session for good."""
        ...

    async def linked(self, idp_id: str, subject: str) -> str | None:
        """The id that is linked to a provider's subject; creates nothing."""
        ...

    async def current(self, principal: str) -> Any:
        """The person at this moment: account, rights, and ``last_sign_in_ms``."""
        ...

    async def cutoff(self, principal: str) -> Cutoff:
        """From when on the person's tokens count."""
        ...

    async def end_tokens(self, principal: str, to: Cutoff) -> None:
        """Move that time forward; it never moves back."""
        ...

    async def record(
        self, principal: str, before: str, after: str, note: str = ""
    ) -> None:
        """Write a sign-in with its change of roles into the engine's audit chain."""
        ...


def is_reserved_name(subject: str) -> bool:
    """Whether a provider's subject could be taken for a name that arbora gives."""
    return subject.casefold().startswith(STORE_PREFIX) or subject in _RESERVED


def check_admitted(subject: str, claims: Mapping[str, Any], tenant: str) -> None:
    """Refuse a person before the engine hears of them.

    Raises:
        PersonRefused: the name is reserved, the required claim is absent, or the token
            states no tenant or another one than this installation's.
    """
    if is_reserved_name(subject):
        raise PersonRefused("NAME_RESERVED")
    if not is_admitted(claims):
        raise PersonRefused("PERSON_NOT_ADMITTED", missing_claim(claims))
    try:
        stated = tenant_for(claims)
    except TenantRefused as refused:
        if refused.code != "TENANT_UNRESOLVED":
            raise PersonRefused("TENANT_DENIED") from None
        stated = ""
    if not stated:
        raise PersonRefused("TENANT_UNRESOLVED", tenant_claim())
    if stated != tenant:
        raise PersonRefused("TENANT_DENIED")


def shows_a_service(claims: Mapping[str, Any]) -> bool:
    """Whether anything in a verified token speaks of a service."""
    account = str(claims.get("preferred_username") or "")
    return (
        is_service(claims)
        or account.startswith(_SERVICE_ACCOUNT)
        or claims.get("principal_kind") not in (None, "human", "user", "person")
        or claims.get("gty") == "client-credentials"
        or claims.get("idtyp") == "app"
        # An application's own token names one object twice; a person's subject differs.
        or claims.get("oid") == claims.get("sub", "")
    )


def states_a_person(claims: Mapping[str, Any]) -> bool:
    """Whether a verified token shows a person: a positive sign, and none of a service."""
    if shows_a_service(claims):
        return False
    return any(claims.get(name) for name in _PERSON_CLAIMS)


def shows_a_person(claims: Mapping[str, Any], clients: Collection[str]) -> bool:
    """A person's own token: their claims, or one of ``clients`` that only sign people in.

    Some providers write no claim about the person into an access token.
    """
    if shows_a_service(claims) or acts_for_another(claims):
        return False
    return states_a_person(claims) or client_of(claims) in clients


def client_of(claims: Mapping[str, Any]) -> str:
    """The provider's client that the token was issued to."""
    for name in ("azp", "client_id", "cid", "appid"):
        value = claims.get(name)
        if isinstance(value, str) and value:
            return value
    return ""


def sign_in_of(claims: Mapping[str, Any]) -> str:
    """A name for the sign-in behind a verified token, the same for its renewed tokens.

    A provider that states neither its session nor the time of the sign-in leaves only the
    token itself. The value is a digest: records never hold the provider's own session id.
    """
    who = (claims.get("iss"), claims.get("sub"))
    for name in ("sid", "auth_time", "jti", "iat"):
        if value := claims.get(name):
            text = repr((*who, name, value))
            return f"sign-in:{hashlib.sha256(text.encode()).hexdigest()[:32]}"
    return ""


def _name_hint(claims: Mapping[str, Any]) -> dict[str, str]:
    """The name that arbora shows for a new person; it is never compared."""
    shown = claims.get("preferred_username") or claims.get("email")
    return {"username_hint": shown} if isinstance(shown, str) and shown else {}


def _signed_in(answer: Mapping[str, Any]) -> str:
    """The person's id in the engine's answer to a sign-in, or the refusal."""
    outcome = str(answer.get("outcome"))
    if outcome.startswith("mfa_"):
        raise PersonRefused("SECOND_FACTOR_REQUIRED")
    if outcome != "ok" or not answer.get("principal_id"):
        raise PersonRefused("PERSON_REFUSED")
    return str(answer["principal_id"])


@dataclasses.dataclass(frozen=True, slots=True)
class Arrival:
    """Who comes to sign in: the id of a known person, empty for a new one."""

    principal: str = ""
    roles: tuple[str, ...] = ()


def _token_claims(claims: Mapping[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in claims.items() if name != "auth_type"}


def _raise_first(refusals: list[BaseException | None]) -> None:
    for refusal in filter(None, refusals):
        raise refusal


def _failure(answer: Any) -> BaseException | None:
    return answer if isinstance(answer, BaseException) else None


def _too_old(cutoff: Any, claims: Mapping[str, Any] | None) -> BaseException | None:
    """Why a token of these claims does not count; ``None`` when it does."""
    if claims is None or isinstance(cutoff, BaseException):
        return _failure(cutoff)
    return PersonRefused("TOKEN_SUPERSEDED") if cutoff.refuses(claims) else None


def _without_wait(
    turn: asyncio.Lock, reading: PersonReading | None
) -> PersonReading | None:
    """What was read before a wait for the turn may be old, so it is dropped."""
    return None if turn.locked() else reading


def _arrival_of(person: Any) -> Arrival:
    return Arrival(person.principal_id, tuple(sorted(person.roles)))


def person_since(reading: PersonReading, started: int) -> Any:
    """The person of a reading, for work that began at ``started``.

    Raises:
        PersonRefused: an administrator ended all sessions since then.
    """
    if reading.cutoff.ends_run(started):
        raise PersonRefused("TOKEN_SUPERSEDED")
    return reading.person


class DirectoryPeople:
    """Name the person of a verified provider token by their id in the engine."""

    def __init__(
        self,
        directory: Directory,
        *,
        idp_id: str,
        issuer: str,
        tenant: Callable[[], str],
        clients: frozenset[str],
        own_issuer: str = "",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._directory = directory
        self._idp_id, self._issuer, self._tenant = idp_id, issuer, tenant
        self._clients, self._clock = clients, clock
        self._own_issuer = own_issuer
        self._held: dict[str, tuple[str, float]] = {}
        self._asking: dict[str, asyncio.Future[tuple[str, bool]]] = {}
        self._new: deque[float] = deque()
        self._limiting: set[str] = set()
        #: The clients whose scopes were compared with arbora's rights once.
        self._compared: set[str] = set()
        self._old_rights_said = False
        self._noted: set[tuple[str, str, str]] = set()
        #: Roles before a change whose audit entry could not be written yet.
        self._unrecorded: dict[str, tuple[str, ...]] = {}
        #: For each person: the engine's time of our last sign-in, and that token's ``iat``.
        self._applied: dict[str, tuple[int, int]] = {}
        self._one_at_a_time: WeakValueDictionary[tuple[int, str], asyncio.Lock] = (
            WeakValueDictionary()
        )

    async def name(
        self,
        actor: ActorContext,
        claims: Mapping[str, Any],
        scope: Mapping[str, Any] = NO_REQUEST,
    ) -> ActorContext:
        """``actor`` under the person's own id and present rights.

        One read of the person serves the whole decision. ``scope`` is the request that
        presented the token; its first door may have made that read already.

        A service keeps its name. A token that shows neither a person nor a service is
        refused, and so is one of another issuer: otherwise its holder would keep the rights
        that the token states, and disabling the person would change nothing.

        Raises:
            PersonRefused: they may not come in, or the token does not show who they are.
        """
        if claims.get("iss") == self._own_issuer != self._issuer:
            return actor  # arbora made this token itself, for an id of the directory
        if is_reserved_name(actor.actor_id):  # for a service's token too
            raise PersonRefused("NAME_RESERVED")
        subject = self._subject(claims)
        if is_service(claims):
            return actor
        delegated = acts_for_another(claims)
        if not (delegated or shows_a_person(claims, self._clients)):
            raise PersonRefused("CALLER_UNCLEAR")
        check_admitted(subject, claims, self._tenant())
        reading = await self._read_for(subject, claims, scope, delegated=delegated)
        if not delegated:
            self._comes_in(reading.principal, claims)
        await self._note_page_names(actor, claims, reading.person)
        named = self._as_person(actor, claims, reading.person)
        return dataclasses.replace(
            named, present_rights=self._present_rights(actor, claims, named)
        )

    def _present_rights(
        self, actor: ActorContext, claims: Mapping[str, Any], named: ActorContext
    ) -> PresentRights:
        """What the request asks after a wait: the account, its sessions, its rights."""
        started = int(self._clock())

        async def now() -> frozenset[str]:
            person = await self.standing_since(named.person_id, started)
            present = self._as_person(actor, claims, person)
            return held_by(present.roles, present.groups)

        return PresentRights(held_by(named.roles, named.groups), now)

    async def _read(
        self,
        principal: str,
        claims: Mapping[str, Any] | None = None,
        *,
        account_first: bool = False,
    ) -> PersonReading:
        """Everything that a decision about the person needs, read together now.

        ``claims`` are those of a token of the person's own, which has to be young enough.
        A part that can not be read refuses. A token from before gets "sign in again";
        with ``account_first`` a locked account is named instead, because a new token of
        that person would be refused as well.
        """
        began, token = time.monotonic(), "" if claims is None else self._key(claims)
        cutoff, person = await at_one_moment(
            lambda: self._ask(self._directory.cutoff(principal)),
            lambda: self._current(principal),
        )
        refusals = [_too_old(cutoff, claims), _failure(person)]
        _raise_first(refusals[::-1] if account_first else refusals)
        return PersonReading(principal, cutoff, person, token, self._tenant(), began)

    async def _read_for(
        self,
        subject: str,
        claims: Mapping[str, Any],
        scope: Mapping[str, Any],
        *,
        delegated: bool,
    ) -> PersonReading:
        """The one read of a request, made anew when its sign-in changed something."""
        if delegated:
            # A token for acting in somebody's name never creates that somebody. A sign-out
            # does not stop the agents that the person started.
            found = await self.linked(subject)
            if not found:
                raise PersonRefused("PERSON_REFUSED")
            return await self._read(found)
        key = self._key(claims)
        reading = take_for_request(scope, key, self._tenant())
        held = self._held_principal(key)
        if held:
            if reading is not None and reading.principal == held:
                return reading
            return await self._read(held, claims)
        principal, unchanged = await self._signed_in(key, subject, claims, reading)
        self._remember(key, principal, claims.get("exp"))
        if reading is not None and unchanged and reading.principal == principal:
            return reading
        return await self._read(principal, claims)

    # -- which person ---------------------------------------------------------------

    def _subject(self, claims: Mapping[str, Any]) -> str:
        subject = claims.get("sub")
        if claims.get("iss") != self._issuer or not isinstance(subject, str):
            raise PersonRefused("CALLER_UNCLEAR")
        return subject

    def _held_principal(self, key: str) -> str:
        """The person of a token that signed in here before; it says nothing of rights."""
        held = self._held.get(key)
        return held[0] if held is not None and self._clock() < held[1] else ""

    async def _signed_in(
        self,
        key: str,
        subject: str,
        claims: Mapping[str, Any],
        reading: PersonReading | None,
    ) -> tuple[str, bool]:
        """The person's id, and whether a read from before the sign-in still counts.

        Requests with the same new token share its one sign-in. They never share a read.
        """
        running = self._asking.get(key)
        if running is not None and running.get_loop() is asyncio.get_running_loop():
            return await asyncio.shield(running)
        task = asyncio.ensure_future(self._sign_in_alone(subject, claims, reading))
        self._asking[key] = task
        try:
            return await asyncio.shield(task)
        finally:
            if self._asking.get(key) is task:
                del self._asking[key]

    def _key(self, claims: Mapping[str, Any]) -> str:
        """One token: every claim that names it, never its text.

        ``auth_type`` is a note of arbora's own beside the claims; not every door adds it.
        """
        facts = sorted((str(n), repr(v)) for n, v in _token_claims(claims).items())
        return hashlib.sha256(repr(facts).encode()).hexdigest()

    def _remember(self, key: str, principal: str, expires_at: Any) -> None:
        if not isinstance(expires_at, int | float):
            return
        if len(self._held) >= _MAX_HELD:
            now = self._clock()
            self._held = {k: v for k, v in self._held.items() if now < v[1]}
        if len(self._held) < _MAX_HELD:
            self._held[key] = (principal, float(expires_at))

    async def _sign_in_alone(
        self, subject: str, claims: Mapping[str, Any], reading: PersonReading | None
    ) -> tuple[str, bool]:
        """One sign-in of a person after the other, so the newest token has the last word."""
        turn = self._turn(subject)
        reading = _without_wait(turn, reading)
        async with turn:
            return await self._sign_in(subject, claims, reading)

    def _turn(self, subject: str) -> asyncio.Lock:
        # The web interface has a loop of its own, and a lock belongs to one loop.
        here = (id(asyncio.get_running_loop()), subject)
        return self._one_at_a_time.setdefault(here, asyncio.Lock())

    def _comes_in(self, principal: str, claims: Mapping[str, Any]) -> None:
        """A sign-in after a revocation allows new runs again."""
        CALLER_REVOCATIONS.signed_in(self._tenant(), principal, signed_in_at(claims))

    async def superseded(
        self, claims: Mapping[str, Any], scope: Mapping[str, Any] = NO_REQUEST
    ) -> bool:
        """Whether this is a person's token from before; for a door that says so early.

        The client then fetches a new token by itself. Everything unclear is ``False``
        here, because :meth:`name` decides about the request. The read of the person is
        handed on to it inside the request of ``scope``.
        """
        if claims.get("iss") != self._issuer:
            return False
        if not shows_a_person(claims, self._clients):
            return False
        try:
            await self._read_early(claims, scope)
        except PersonRefused as refused:
            return refused.code == "TOKEN_SUPERSEDED"
        return False

    async def _read_early(
        self, claims: Mapping[str, Any], scope: Mapping[str, Any]
    ) -> None:
        held = self._held_principal(self._key(claims))
        known = held or await self.linked(str(claims.get("sub")))
        if known:
            keep_for_request(scope, await self._read(known, claims))

    def _is_news(self, person: Any, claims: Mapping[str, Any]) -> bool:
        """Whether the token was issued after the last one that set this person's roles.

        The engine keeps the time of the last sign-in, which is never before the issue of
        the token it applied. Only this process knows that token's own time, and it counts
        as long as nobody else signed the person in since.
        """
        issued = claims.get("iat")
        if type(issued) is not int:
            return False
        last = person.last_sign_in_ms
        ours = self._applied.get(person.principal_id)
        if ours is not None and ours[0] == last:
            return issued > ours[1]
        return issued * 1000 > last

    def _applied_now(self, person: Any, claims: Mapping[str, Any]) -> None:
        issued = claims.get("iat")
        if type(issued) is int and len(self._applied) < _MAX_HELD:
            self._applied[person.principal_id] = (person.last_sign_in_ms, issued)

    async def _stays_as_stored(
        self, reading: PersonReading | None, claims: Mapping[str, Any], sets_roles: bool
    ) -> str:
        """The known person about whom this token changes nothing, or an empty text."""
        if reading is None:
            return ""
        sets_roles = sets_roles and reading.cutoff.lets_set_roles(claims)
        if sets_roles and self._is_news(reading.person, claims):
            return ""
        if reading.principal in self._unrecorded:
            await self.arrived(_arrival_of(reading.person), reading.principal)
        return reading.principal

    async def _sign_in(
        self, subject: str, claims: Mapping[str, Any], reading: PersonReading | None
    ) -> tuple[str, bool]:
        """The person's id; only a listed client may change the roles they hold.

        A token without any role or group claim changes nothing either: some providers put
        them elsewhere, and only the browser sign-in reads the other places. A claim that is
        present and empty takes the roles away. A token that is older than the one applied
        last signs the person in with the rights stored now. The second value says whether
        ``reading`` still counts, because nothing was changed.
        """
        self._report_old_rights(claims)
        known = await self._known(subject, claims, reading)
        sets_roles = self._sets_roles(claims) and states_roles(claims)
        if unchanged := await self._stays_as_stored(known, claims, sets_roles):
            return unchanged, reading is not None
        return await self._apply(subject, claims, sets_roles, known), False

    async def _apply(
        self,
        subject: str,
        claims: Mapping[str, Any],
        sets_roles: bool,
        known: PersonReading | None,
    ) -> str:
        """Let the engine apply this sign-in, and record what it changed."""
        request = self._request(subject, claims, sets_roles)
        principal = _signed_in(await self._ask(self._directory.sign_in(request)))
        arrival = Arrival() if known is None else _arrival_of(known.person)
        person = await self.arrived(arrival, principal)
        self._applied_now(person, claims if sets_roles else {"iat": 0})
        await self._still_count(subject, principal, claims, sets_roles)
        return principal

    async def _known(
        self, subject: str, claims: Mapping[str, Any], reading: PersonReading | None
    ) -> PersonReading | None:
        """The read of a known person; ``None`` for a new one who may come in now."""
        if reading is not None:
            return reading
        found = await self.linked(subject)
        if found:
            return await self._read(found, claims, account_first=True)
        self._let_in_new()
        return None

    async def _still_count(
        self, subject: str, principal: str, claims: Mapping[str, Any], sets_roles: bool
    ) -> None:
        """Undo the roles just applied if the person lost a right meanwhile."""
        cutoff: Cutoff = await self._ask(self._directory.cutoff(principal))
        if not sets_roles or cutoff.lets_set_roles(claims):
            return
        await self._ask(self._directory.sign_in(self._request(subject, claims, False)))
        logger.warning("a right was taken during a sign-in; its roles are gone again")
        raise PersonRefused("TOKEN_SUPERSEDED")

    def _request(
        self, subject: str, claims: Mapping[str, Any], sets_roles: bool
    ) -> dict[str, Any]:
        stated = rule_claims(claims)
        if not sets_roles:
            stated = {k: v for k, v in stated.items() if k in ("iss", "tenant")}
        return {
            "idp_id": self._idp_id,
            "subject": subject,
            "claims": stated,
            "session_token": secrets.token_urlsafe(32),
            **_name_hint(claims),
        }

    # -- the session of a browser -------------------------------------------------------

    async def open_session(self, claims: Mapping[str, Any]) -> tuple[str, str]:
        """Open the engine's session for a browser: whose it is, and its secret.

        For a token that the provider issued a moment ago for a sign-in in the browser. The
        engine ends the session with a sign-out, when the person is disabled and at the end
        of its life, so a copy of the browser's cookie is worth nothing afterwards.
        """
        subject = self._subject(claims)
        own = self._sets_roles(claims) and not acts_for_another(claims)
        if not (own and shows_a_person(claims, self._clients)):
            raise PersonRefused("CALLER_UNCLEAR")
        check_admitted(subject, claims, self._tenant())
        async with self._turn(subject):
            return await self._open(subject, claims)

    async def _open(self, subject: str, claims: Mapping[str, Any]) -> tuple[str, str]:
        arrival = await self.admit(self._idp_id, subject)
        if claims["iat"] < self._applied.get(arrival.principal, (0, 0))[1]:
            raise PersonRefused("IDENTITY_UNAVAILABLE")  # a newer sign-in came first
        sets_roles = states_roles(claims)
        if arrival.principal:
            known = await self._read(arrival.principal, claims)
            sets_roles = sets_roles and known.cutoff.lets_set_roles(claims)
        request = self._request(subject, claims, sets_roles)
        secret = str(request["session_token"])
        try:
            answer = await self._ask(self._directory.open_session(request))
            principal = _signed_in(answer)
            self._applied_now(await self.arrived(arrival, principal), claims)
            await self._still_count(subject, principal, claims, sets_roles)
            await self._current(principal)
        except PersonRefused:
            with contextlib.suppress(PersonRefused):
                await self.end_session(secret)
            raise
        return principal, secret

    async def session_holder(self, secret: str) -> str | None:
        """Whose live session this is, or ``None``."""
        found = await self._ask(self._directory.session_holder(secret))
        return str(found) if found else None

    async def sign_out(self, secret: str, claims: Mapping[str, Any]) -> None:
        """End the browser's session, and every token that its person got so far.

        ``claims`` are those of the page's own token, or empty when it ran out. The
        person's other devices fetch new tokens; their agents go on.
        """
        person = await self.session_holder(secret)
        if person is None:
            return
        issued = claims.get("iat")
        last = issued if type(issued) is int else 0
        now = int(self._clock())
        await self._ask(
            self._directory.end_tokens(person, Cutoff(tokens=now, signed_out=last))
        )
        await self.end_session(secret)

    async def end_session(self, secret: str) -> None:
        await self._ask(self._directory.end_session(secret))

    async def linked(self, subject: str) -> str | None:
        """The id that this provider's ``subject`` is linked to, or ``None``."""
        found = await self._ask(self._directory.linked(self._idp_id, subject))
        return str(found) if found else None

    async def admit(self, idp_id: str, subject: str) -> Arrival:
        """A known person with their present roles, or a new one who may come in now.

        Raises:
            PersonRefused: too many new people came within the last minute. Known people
                are never held up.
        """
        found = await self._ask(self._directory.linked(idp_id, subject))
        if found:
            return _arrival_of(await self._current(str(found)))
        self._let_in_new()
        return Arrival()

    def _let_in_new(self) -> None:
        """Count a new person; too many within a minute are refused."""
        now = self._clock()
        while self._new and now - self._new[0] >= 60:
            self._new.popleft()
        if len(self._new) >= _NEW_PER_MINUTE:
            raise PersonRefused("RATE_LIMITED")
        self._new.append(now)

    async def arrived(self, arrival: Arrival, principal: str) -> Any:
        """The person after a sign-in; a change that can not be recorded is refused.

        The engine has applied the change by then and keeps its own entry. So the person
        stays out at the next request too, until the readable entry is written.
        """
        person = await self._current(principal)
        roles = tuple(sorted(person.roles))
        before = self._unrecorded.get(principal, arrival.roles)
        if arrival.principal and before == roles:
            self._unrecorded.pop(principal, None)
            return person
        self._unrecorded[principal] = before
        await self._ask(
            self._directory.record(principal, ",".join(before), ",".join(roles))
        )
        self._unrecorded.pop(principal, None)
        return person

    def _sets_roles(self, claims: Mapping[str, Any]) -> bool:
        return client_of(claims) in self._clients

    async def _ask(self, answer: Awaitable[Any]) -> Any:
        """One engine call; whatever is no clear answer refuses."""
        try:
            return await answer
        except PersonRefused:
            raise
        except _FAULTS as error:
            code = str(getattr(error, "code", "") or "")
            logger.warning(
                "a person could not be read from the engine (%s)",
                code or type(error).__name__,
                exc_info=error,
            )
            reason = "SIGN_IN_NOT_SET_UP" if code in _NOT_SET_UP else None
            raise PersonRefused(reason or "IDENTITY_UNAVAILABLE") from None

    # -- what they may do now ---------------------------------------------------------

    async def standing(self, principal: str) -> Any:
        """The person as the engine knows them now; :class:`PersonRefused` for anyone else.

        For work that goes on after its request. An engine that does not answer refuses.
        """
        return await self._current(principal)

    async def rights(self, principal: str) -> frozenset[str]:
        """Every role, right and group of the person now, whatever they signed in with."""
        person = await self.standing(principal)
        return held_by((*person.roles, *person.scopes), person.groups)

    async def standing_since(self, principal: str, started: int) -> Any:
        """:meth:`standing` for work that began at ``started``, with one read.

        Raises:
            PersonRefused: also when an administrator ended all sessions since then.
        """
        return person_since(await self._read(principal), started)

    async def reading(self, principal: str) -> PersonReading:
        """The account, its rights and its cutoff, read together now."""
        return await self._read(principal)

    async def sessions_ended(self, principal: str, started: int) -> bool:
        """Whether all sessions of the person were ended after work began at ``started``.

        A sign-out by the person themselves ends no work.
        """
        cutoff: Cutoff = await self._ask(self._directory.cutoff(principal))
        return cutoff.ends_run(started)

    async def _current(self, principal: str) -> Any:
        try:
            person = await self._directory.current(principal)
        except PermissionError:
            raise PersonRefused("PERSON_REFUSED") from None
        except _FAULTS as error:
            logger.warning(
                "the rights of a person could not be read (%s)",
                getattr(error, "code", type(error).__name__),
            )
            raise PersonRefused("IDENTITY_UNAVAILABLE") from None
        if person.principal_id != principal or person.kind != "human":
            raise PersonRefused("PERSON_REFUSED")
        if person.status != "active" or person.is_bootstrap:
            raise PersonRefused("PERSON_REFUSED")
        if person.mfa_required:
            raise PersonRefused("SECOND_FACTOR_REQUIRED")
        return person

    async def _note_page_names(
        self, actor: ActorContext, claims: Mapping[str, Any], person: Any
    ) -> None:
        """Record once for each session that page names limited nothing in it."""
        from .token_rights import names_only_pages

        key = (person.principal_id, client_of(claims), sign_in_of(claims))
        if key in self._noted or not names_only_pages(*_said(actor, claims)):
            return
        roles = ",".join(sorted(person.roles))
        await self._ask(
            self._directory.record(person.principal_id, roles, roles, PAGES_ONLY)
        )
        if len(self._noted) >= _MAX_HELD:
            self._noted.clear()
        self._noted.add(key)

    def _report_old_rights(self, claims: Mapping[str, Any]) -> None:
        """Say once that a role in the tokens no longer opens shared data by itself."""
        if self._old_rights_said or not unmapped_writer(claims):
            return
        self._old_rights_said = True
        logger.warning(
            "a token carries the role kg:write or kg:admin, which gives no right by itself "
            "any more. Set %s (for example roles=kg:write) and run arbora-identity setup, so "
            "that these people may change shared data",
            EDITOR_CLAIM,
        )

    @staticmethod
    def _name_unknown(client: str, scopes: tuple[str, ...]) -> None:
        """Name the scopes that limit people although arbora knows no such right."""
        from .token_rights import unknown_rights

        if unknown := [name[:80] for name in unknown_rights(scopes)[:5]]:
            logger.warning(
                "tokens of the client %r carry scopes in the form of a right that arbora "
                "does not know: %s. They count as a limit. Take them out of the client, "
                "or name rights of arbora",
                client,
                unknown,
            )

    def _name_resembling(self, client: str, scopes: tuple[str, ...]) -> None:
        """Say once for each client that a scope looks like a right and is none."""
        from .token_rights import resembling_rights

        if client in self._compared or len(self._compared) >= _MAX_HELD:
            return
        self._compared.add(client)
        if alike := [name[:80] for name in resembling_rights(scopes)[:5]]:
            logger.warning(
                "tokens of the client %r carry %s. Each looks like a right of arbora but "
                "is none, so it limits nobody. Write it with a colon to limit people",
                client,
                alike,
            )

    def _report_limit(
        self, client: str, left: int, held: int, scopes: tuple[str, ...]
    ) -> None:
        """Say once for each client that its tokens open less than the person may do."""
        self._name_resembling(client, scopes)
        if left >= held or client in self._limiting or len(self._limiting) >= _MAX_HELD:
            return
        self._limiting.add(client)
        self._name_unknown(client, scopes)
        logger.info(
            "tokens of the client %r limit people: %d of %d rights are left. Such a token "
            "names single rights of arbora, or its client is not in %s",
            client,
            left,
            held,
            SIGN_IN_CLIENTS,
        )

    def _as_person(
        self, actor: ActorContext, claims: Mapping[str, Any], person: Any
    ) -> ActorContext:
        from .token_rights import effective_scopes, role_names

        stated, roles = _said(actor, claims)
        scopes = effective_scopes(
            person.scopes, stated, trusted=self._sets_roles(claims), roles=roles
        )
        held = len(set(person.scopes))
        self._report_limit(client_of(claims), len(scopes), held, stated)
        return dataclasses.replace(
            actor,
            actor_id=person.principal_id,
            person_id=person.principal_id,
            person_label=person.username,
            person_sign_in=sign_in_of(claims),
            actor_type=ActorType.HUMAN,
            roles=(*role_names(person.roles), *scopes),
            groups=tuple(person.groups),
            verified_service=False,
        )


def _said(
    actor: ActorContext, claims: Mapping[str, Any]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The scopes of the token, and apart from them its roles and groups."""
    from .identity import token_scopes

    scopes = token_scopes(claims)
    return scopes, tuple(role for role in actor.roles if role not in scopes)


#: How the record of a run names the linked chat that started it (ARBORA-MESSAGING-R007.4).
CHAT_SIGN_IN = "chat:"


class PeopleSlot:
    """Where the host puts its :class:`DirectoryPeople` once the engine is composed."""

    def __init__(self) -> None:
        #: Whether the chat link with this id stands; bound by the host of the chats.
        self.chat_stands: Callable[[str], Awaitable[bool]] | None = None
        self._people: DirectoryPeople | None = None

    def bind(self, people: DirectoryPeople) -> None:
        self._people = people

    @property
    def bound(self) -> bool:
        """Whether people are looked up in a directory at each request."""
        return self._people is not None

    def directory(self) -> DirectoryPeople:
        """The bound directory.

        Raises:
            PersonRefused: the host has none yet.
        """
        if self._people is None:
            raise PersonRefused("SIGN_IN_NOT_SET_UP")
        return self._people

    async def name(
        self,
        actor: ActorContext,
        claims: Mapping[str, Any],
        scope: Mapping[str, Any] = NO_REQUEST,
    ) -> ActorContext:
        """The named person; without a directory the caller keeps a name without rights."""
        if self._people is None:
            return actor
        return await self._people.name(actor, claims, scope)

    async def superseded(
        self, claims: Mapping[str, Any], scope: Mapping[str, Any] = NO_REQUEST
    ) -> bool:
        """:meth:`DirectoryPeople.superseded`; ``False`` without a directory."""
        return self._people is not None and await self._people.superseded(claims, scope)

    async def linked(self, subject: str) -> str | None:
        """The id that a provider's subject is linked to; creates nobody."""
        return None if self._people is None else await self._people.linked(subject)

    async def standing(self, principal: str) -> Any:
        """:meth:`DirectoryPeople.standing`, or ``None`` without a directory."""
        return None if self._people is None else await self._people.standing(principal)

    async def rights(self, principal: str) -> frozenset[str]:
        """:meth:`DirectoryPeople.rights`; refused without a directory."""
        return await self.directory().rights(principal)

    async def standing_since(self, principal: str, started: int) -> Any:
        """:meth:`DirectoryPeople.standing_since`, or ``None`` without a directory."""
        if self._people is None:
            return None
        return await self._people.standing_since(principal, started)

    async def sessions_ended(self, principal: str, started: int) -> bool:
        """:meth:`DirectoryPeople.sessions_ended`; ``False`` without a directory."""
        return self._people is not None and await self._people.sessions_ended(
            principal, started
        )

    async def chat_ended(self, sign_in: str) -> bool:
        """Whether ``sign_in`` names a chat whose link was ended; its runs end with it."""
        if not sign_in.startswith(CHAT_SIGN_IN):
            return False
        stands = self.chat_stands
        link_id = sign_in.removeprefix(CHAT_SIGN_IN)
        return stands is None or not await stands(link_id)

    async def admit(self, idp_id: str, subject: str) -> Arrival:
        """:meth:`DirectoryPeople.admit` for a sign-in in the browser."""
        if self._people is None:
            return Arrival()
        return await self._people.admit(idp_id, subject)

    async def arrived(self, arrival: Arrival, principal: str) -> None:
        """:meth:`DirectoryPeople.arrived` for a sign-in in the browser."""
        if self._people is not None:
            await self._people.arrived(arrival, principal)


def directory_people(config: RuntimeConfig) -> PeopleSlot:
    """The one directory of people of this host."""
    return config.owned("directory_people", PeopleSlot)
