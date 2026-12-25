"""Arbora's answer to the web interface: who a person is and what they may do now.

The web interface asks for each bearer token before it serves a page or a call
(ARBORA-IDENTITY-R009.3). The answer comes from the same verification as every other door,
so a provider's token gives no right by itself, on a page as little as in a tool call. Its
``webui:`` roles are passed on: they only choose among the pages that a right already opens.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

from arbora.security.key_cache import JwksCache

__all__ = ["page_refusals", "person_answers", "person_factory_kwargs"]

_SIGN_IN_AGAIN = "Sign in again."
_TOO_OLD = (
    "The installed web interface can not ask arbora who a person is and whether "
    "they are still signed in. Update overstory to 3.2.0 or newer."
)


def _reason(fault: Exception) -> tuple[int, str, str]:
    """Status, code and sentence for the page; a fault that is no refusal goes on.

    The holder of a verified token learns why they may not come in. Everybody else is
    asked to sign in again.
    """
    from arbora.security.bearer import BearerRefused
    from arbora.security.people import PersonRefused

    if isinstance(fault, PersonRefused):
        return fault.status_code, fault.code, fault.sentence
    status = getattr(fault, "status_code", 401)
    if isinstance(fault, BearerRefused) and fault.sentence and status != 503:
        return status, fault.refusal.value, fault.sentence
    if status != 401:
        raise fault
    return 401, "UNAUTHENTICATED", _SIGN_IN_AGAIN


@contextmanager
def page_refusals() -> Iterator[None]:
    """Arbora's refusals inside, as the refusal that the web interface shows."""
    from overstory.people import PersonRefused

    from arbora.security.auth import TokenValidationError
    from arbora.security.bearer import BearerRefused

    try:
        yield
    except (BearerRefused, TokenValidationError, PermissionError) as fault:
        raise PersonRefused(*_reason(fault)) from None


def person_answers(keys: JwksCache) -> Callable[[str], Awaitable[Any]]:
    """The question of the web interface, answered with this host's keys and directory."""
    from overstory.people import Person, PersonRefused

    from arbora.security.bearer import precheck_bearer
    from arbora.security.request_identity import actor_from_bearer_token

    async def person_of(token: str) -> Person:
        with page_refusals():
            verified = await precheck_bearer(token, key_cache=keys)
            actor = await actor_from_bearer_token(token, keys=keys)
        if not actor.authenticated:
            raise PersonRefused(401, "UNAUTHENTICATED", _SIGN_IN_AGAIN)
        return Person(
            actor_id=actor.actor_id,
            subject=verified.subject if verified else actor.actor_id,
            tenant_id=str(actor.tenant_id or ""),
            label=actor.person_label,
            roles=(*actor.roles, *(verified.page_roles if verified else ())),
            groups=tuple(actor.groups),
            expires_at=actor.credential_expires_at,
            human=bool(actor.person_id),
        )

    return person_of


def _local_person(factory: Any, port: int) -> dict[str, Any]:
    """Who the one local person is, where arbora itself runs without sign-in."""
    from arbora.security import anonymous
    from arbora.webui_host.local_entry import LocalEntry

    if not anonymous.enabled():
        return {}
    if "local_entry" not in inspect.signature(factory).parameters:
        raise RuntimeError(_TOO_OLD)
    return {"local_entry": LocalEntry(port)}


def person_factory_kwargs(
    factory: Any, mode: str, keys: JwksCache, *, port: int
) -> dict[str, Any]:
    """The argument for the web interface's factory, in every mode who a person is.

    Raises:
        RuntimeError: the installed web interface can not take arbora's answer.
    """
    if mode == "none":
        return _local_person(factory, port)
    from arbora.webui_host.browser_sessions import BrowserSessions

    if not {"person_of", "host_sessions"} <= set(inspect.signature(factory).parameters):
        raise RuntimeError(_TOO_OLD)
    return {"person_of": person_answers(keys), "host_sessions": BrowserSessions(keys)}
