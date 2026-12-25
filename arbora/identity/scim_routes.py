"""SCIM ``Users`` routes (ARBORA-IDENTITY-R011.2.4).

Mounted at ``/scim/v2`` (the ``PROTOCOL_ROUTES`` path). Each request passes
``check_scim_credential`` first; the credential binds one provider id, so a token for
another provider answers 403. Responses use the SCIM error schema. One audit event per
call holds the provider id and a digest of the user id, never a token. A provider reaches
only its own people: every effect goes through the :class:`ScimIdentityPort` made for it.
What arbora does not do is answered with 501 and never as done.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.scim import (
    MAX_PAGE,
    ScimCredentialRefused,
    ScimIdentityPort,
    ScimPage,
    ScimServiceCredential,
    ScimUserInvalid,
    check_scim_credential,
    page_of,
    scim_create_user,
    scim_deactivate_user,
    scim_patch_user,
    scim_update_user,
    sought,
)

__all__ = ["ScimPorts", "scim_app"]

ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
_MAX_BODY = 64 * 1024


@dataclass(frozen=True, slots=True)
class ScimPorts:
    """The credential map (bearer token to provider-scoped credential) and the ports."""

    credentials: Mapping[str, ScimServiceCredential]
    #: From the id of a provider to the port of its own people.
    identity: Callable[[str], ScimIdentityPort]
    emit: Callable[[Mapping[str, str]], None] = field(default=lambda event: None)


_NO_MORE: Mapping[str, str] = MappingProxyType({})


def _error(
    status: int, code: str, detail: str, more: Mapping[str, str] = _NO_MORE
) -> JSONResponse:
    """The error of the standard; ``more`` holds its own word, ``code`` is that of arbora."""
    return JSONResponse(
        {
            "schemas": [ERROR_SCHEMA],
            "status": str(status),
            **more,
            "detail": f"{code}: {detail}",
        },
        status_code=status,
        media_type="application/scim+json",
    )


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _credential_refusal(
    ports: ScimPorts, token: str | None, provider: str, refused: Exception
) -> JSONResponse:
    known = token in ports.credentials if token else False
    status, code = (
        (403, "SCIM_PROVIDER_MISMATCH") if known else (401, "SCIM_CREDENTIAL_INVALID")
    )
    ports.emit({"op": "scim", "provider": provider, "outcome": code})
    return _error(status, code, str(refused) if known else "credential invalid")


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    return (
        header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else None
    )


#: The status and the body.
Answer = tuple[int, dict[str, Any] | None]


def _object(raw: bytes) -> dict[str, Any]:
    try:
        body = json.loads(raw or b"{}")
    except ValueError as unreadable:
        raise ScimUserInvalid("the body is no JSON", "invalidSyntax") from unreadable
    if not isinstance(body, dict):
        raise ScimUserInvalid("the body must be an object", "invalidSyntax")
    return body


async def _body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > _MAX_BODY:
        raise ScimUserInvalid("the body is too large", "tooMany")
    return _object(raw)


async def _found(port: ScimIdentityPort, _user_id: str, request: Request) -> Answer:
    """The provider's own people: the one of a filter, or a page of all."""
    asked = request.query_params
    if "filter" in asked:
        held = await port.find_user(*sought(asked["filter"]))
        people = () if held is None else (held,)
        return 200, ScimPage(people, len(people)).resource()
    place = page_of(asked.get("startIndex", "1"), asked.get("count", str(MAX_PAGE)))
    return 200, (await port.list_users(*place)).resource()


async def _read(port: ScimIdentityPort, user_id: str, _request: Request) -> Answer:
    return 200, (await port.get_user(user_id)).resource()


async def _created(port: ScimIdentityPort, _user_id: str, request: Request) -> Answer:
    return 201, (await scim_create_user(port, await _body(request))).resource()


async def _updated(port: ScimIdentityPort, user_id: str, request: Request) -> Answer:
    done = await scim_update_user(port, user_id, await _body(request))
    return 200, done.resource()


async def _patched(port: ScimIdentityPort, user_id: str, request: Request) -> Answer:
    done = await scim_patch_user(port, user_id, await _body(request))
    return 200, done.resource()


async def _deactivated(
    port: ScimIdentityPort, user_id: str, _request: Request
) -> Answer:
    await scim_deactivate_user(port, user_id)
    return 204, None


async def _no_groups(_port: ScimIdentityPort, _id: str, request: Request) -> Answer:
    """Arbora keeps no group of a directory, so the true answer is an empty list."""
    if "id" in request.path_params:
        raise IdentityRefused("IDENTITY_NOT_FOUND")
    return 200, ScimPage((), 0).resource()


#: (resource, method, has an id) to the handler and its outcome name.
_DISPATCH: Mapping[
    tuple[str, str, bool], tuple[Callable[..., Awaitable[Answer]], str]
] = MappingProxyType(
    {
        ("Users", "GET", False): (_found, "found"),
        ("Users", "GET", True): (_read, "read"),
        ("Users", "POST", False): (_created, "created"),
        ("Users", "PUT", True): (_updated, "updated"),
        ("Users", "PATCH", True): (_patched, "patched"),
        ("Users", "DELETE", True): (_deactivated, "deactivated"),
        ("Groups", "GET", False): (_no_groups, "found"),
        ("Groups", "GET", True): (_no_groups, "read"),
    }
)


def _of(kind: str) -> dict[str, str]:
    """The word that the standard has for this refusal."""
    return {"scimType": kind}


Refusal = tuple[int, str, str, Mapping[str, str]]
_INVALID: Refusal = (
    400,
    "SCIM_USER_INVALID",
    "this user is refused",
    _of("invalidValue"),
)
#: What a directory reads when the engine refuses: a name in use, or nobody of this id.
_REFUSED = MappingProxyType(
    {
        "IDENTITY_COLLISION": (
            409,
            "SCIM_USER_EXISTS",
            "the user is in use",
            _of("uniqueness"),
        ),
        "IDENTITY_NOT_FOUND": (404, "SCIM_USER_UNKNOWN", "nobody has this id", {}),
        "IDENTITY_INVALID": _INVALID,
        "SCIM_PROVIDER_UNKNOWN": (
            403,
            "SCIM_PROVIDER_UNKNOWN",
            "nobody signs in at a provider with the name of this directory",
            {},
        ),
    }
)


def _refusal_of(refused: Exception) -> Refusal:
    """The answer to a call that did nothing, or not everything.

    A directory sends a call again after 503 and drops it after 400. A removal that the
    engine could not finish has to come again.
    """
    if isinstance(refused, NotImplementedError):
        return 501, "SCIM_NOT_SUPPORTED", "arbora does not answer this call", {}
    if isinstance(refused, ScimUserInvalid):
        return 400, "SCIM_USER_INVALID", refused.detail, _of(refused.kind)
    again: Refusal = (503, "SCIM_TRY_AGAIN", "not done; send this call again", {})
    return _REFUSED.get(getattr(refused, "code", ""), again)


async def _unsupported(*_call: Any) -> Answer:
    raise NotImplementedError


def _action(request: Request) -> tuple[Callable[..., Awaitable[Answer]], str]:
    """What answers this call, and the name of its outcome."""
    asked = request.path_params
    key = (asked.get("resource", ""), request.method, "id" in asked)
    return _DISPATCH.get(key, (_unsupported, ""))


def _answered(request: Request, status: int, body: dict[str, Any] | None) -> Response:
    if body is None:
        return Response(status_code=status)
    made = JSONResponse(body, status_code=status, media_type="application/scim+json")
    if status == 201:
        made.headers["Location"] = f"{request.url.replace(query='')}/{body['id']}"
    return made


async def _served(ports: ScimPorts, provider: str, request: Request) -> Response:
    """The answer to a call with a good credential, and one audit line for it."""
    user_id = request.path_params.get("id", "")
    action, outcome = _action(request)
    try:
        answer = await action(ports.identity(provider), user_id, request)
    except (IdentityRefused, OSError, RuntimeError, ValueError) as refused:
        refusal = _refusal_of(refused)
        ports.emit({"op": "scim", "provider": provider, "outcome": refusal[1]})
        return _error(*refusal)
    who = {"user": _digest(user_id) if user_id else ""}
    ports.emit({"op": "scim", "provider": provider, **who, "outcome": outcome})
    return _answered(request, *answer)


def _routes(handle: Any) -> list[Route]:
    every = ["GET", "POST", "PUT", "PATCH", "DELETE"]

    def at(path: str) -> Route:
        return Route(f"/{{provider_id}}{path}", handle, methods=every)

    return [*map(at, ("/{resource}", "/{resource}/{id}", "", "/{rest:path}"))]


def scim_app(ports: ScimPorts) -> Starlette:
    async def handle(request: Request) -> Response:
        provider = request.path_params["provider_id"]
        token = _bearer(request)
        try:
            check_scim_credential(ports.credentials, token, provider)
        except ScimCredentialRefused as refused:
            return _credential_refusal(ports, token, provider, refused)
        return await _served(ports, provider, request)

    return Starlette(routes=_routes(handle))
