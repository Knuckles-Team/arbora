"""The page on which a person confirms one held plan or one approval (R918.12.2, .3).

``GET /console/confirmations/{ref}`` shows the person their own plan. ``POST .../sign-in`` sends
them to the identity provider, which brings them back to :func:`callback_route`, and
``POST .../confirm`` runs the held call. The page sends only the reference: the operation
and its arguments come from the sealed plan. ``/console/approvals/{id}`` is the same for a
request that the person approves: its confirmation is ``approvals.decide`` for exactly the
content that the page showed. No token of a program and no agent gets here,
because the door admits only what a person sends from arbora's own page.
"""

from __future__ import annotations

import html
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from arbora.api.invoke.steps import AnonymousCaller, PlanConfirmation
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.plan_sign_in import (
    APPROVE,
    CALL,
    PlanSignInRefused,
    ShownPlan,
)
from arbora.security.operation_result import OpError

from .auth import HTTPAuthenticationError
from .routes import caller_session_scope, error_response

__all__ = [
    "PLAN_SIGN_IN",
    "PROOF_COOKIE",
    "ConsolePage",
    "callback_route",
    "mount_console_page",
]

#: The name under which the composition root binds the sign-in for held plans.
PLAN_SIGN_IN = "plan_sign_in"
BROWSER_COOKIE = "__Host-arbora_fresh"
PROOF_COOKIE = "__Host-arbora_confirmed"
_OP = "console.confirm"
_BROWSER_S, _PROOF_S = 600, 300
#: Where the page of each purpose lies, for the way back from the provider.
_PAGES: Mapping[str, str] = MappingProxyType(
    {CALL: "/console/confirm/", APPROVE: "/console/approve/"}
)
#: The operation wants a reason; on the page the click is one, unless the person writes it.
_SEEN_HERE = "The person read the request on arbora's own page and approved it there."
_NOT_CHECKED = "The confirmation could not be checked now. Nothing was changed."
_NOT_THE_PAGE = "Open this confirmation in the web interface of arbora."

#: What the page shows of a request, whose it is included; the sign-in covers all of it.
_ITEM_FACTS = (
    "approval_id",
    "op",
    "call",
    "money",
    "asked_by",
    "asked_at_ms",
    "why_asked",
)

logger = logging.getLogger(__name__)
type _Handler = Callable[[Request], Awaitable[Response]]


class _Refused(Exception):
    """An answer that ends the request."""

    def __init__(self, response: Response) -> None:
        super().__init__("refused")
        self.response = response


def _subject(caller: Any, request: Request) -> str:
    """The account at the provider: the subject of the token that was verified for this."""
    from arbora.security.client_credentials import unverified_claims

    if isinstance(caller, AnonymousCaller):
        return "-"
    _, _, token = request.headers.get("authorization", "").partition(" ")
    return str(unverified_claims(token.strip()).get("sub") or "")


def _said(details: Any) -> str:
    """What to do next, else the reason; empty when the refusal names neither."""
    told = details or {}
    return str(told.get("next_step") or told.get("reason") or "")


class ConsolePage:
    """The three requests of the page and the provider's answer."""

    def __init__(self, *, services: Any, auth: Any, invoke: Any, respond: Any) -> None:
        self._services, self._auth = services, auth
        self._invoke, self._respond = invoke, respond

    def _answer(self, body: dict[str, Any], status: int = 200) -> JSONResponse:
        """The envelope of every operation, with ``body`` in it."""
        meta = {"registry_digest": self._services.registry.digest, "api_version": "v1"}
        headers = {"Cache-Control": "no-store"}
        content = {"ok": status == 200, **body, "meta": meta}
        return JSONResponse(content, status_code=status, headers=headers)

    def _told(self, status: int, code: str, reason: str, sentence: str) -> _Refused:
        error: dict[str, Any] = {"code": code, "message": sentence}
        error |= {"details": {"reason": reason}, "source": "arbora"}
        error["retryable"] = status == 503
        return _Refused(self._answer({"error": error}, status))

    def _guarded(self, handler: _Handler) -> _Handler:
        """``handler`` with every refusal of the confirmation as its answer."""

        async def answered(request: Request) -> Response:
            try:
                return await handler(request)
            except _Refused as refused:
                return refused.response
            except PlanSignInRefused as refused:
                reason, sentence = refused.reason, refused.sentence
                return self._told(403, "POLICY_DENIED", reason, sentence).response
            except IdentityUnavailable:
                logger.warning("a confirmation could not be checked", exc_info=True)
                told = self._told(503, "UNAVAILABLE", "unavailable", _NOT_CHECKED)
                return told.response

        return answered

    def _sign_in(self) -> Any:
        bindings = getattr(self._services.runtime, "bindings", {}) or {}
        found = bindings.get(PLAN_SIGN_IN)
        if found is None:
            raise self._told(
                403,
                "POLICY_DENIED",
                "not_set_up",
                "This installation has no identity provider at which you could confirm.",
            )
        return found

    def _code(self, code: str) -> _Refused:
        digest = self._services.registry.digest
        return _Refused(error_response(code, digest=digest, op=_OP))

    def _plan(self, refusal: OpError | None) -> _Refused:
        """Why the held plan can not be used, with the reason that the store names."""
        if refusal is None:
            return self._code("PLAN_MISMATCH")
        reason = _said(refusal.details)
        if not reason:
            return self._code(refusal.code)
        return self._told(409, refusal.code, "plan_unusable", reason)

    async def _caller(self, request: Request) -> Any:
        try:
            return await self._auth.authenticate(request)
        except HTTPAuthenticationError as refusal:
            raise self._code(refusal.code) from None
        except IdentityUnavailable:
            raise self._code("UNAVAILABLE") from None

    async def _person(self, request: Request) -> Any:
        """The caller of a request that changes something: a person on the page."""
        caller = await self._caller(request)
        if not self._auth.is_console_request(request, caller):
            raise self._told(403, "POLICY_DENIED", "not_the_page", _NOT_THE_PAGE)
        return caller

    async def _shown(
        self, request: Request, caller: Any, purpose: str, reference: str
    ) -> ShownPlan:
        shown = {CALL: self._shown_plan, APPROVE: self._shown_item}[purpose]
        return await shown(request, caller, reference)

    async def _asked(self, request: Request, caller: Any) -> ShownPlan:
        """The plan or the approval that the address of this request names."""
        ((name, reference),) = request.path_params.items()
        purpose = {"plan_ref": CALL, "approval_id": APPROVE}[name]
        return await self._shown(request, caller, purpose, reference)

    async def _served(
        self, op_id: str, params: Mapping[str, Any], caller: Any, **more: Any
    ) -> tuple[Any, Response]:
        """What an operation answers as this person, and the same as a response."""
        from arbora.api.registry import Surface

        services = self._services
        with caller_session_scope(caller):
            outcome = await self._invoke(
                op_id, dict(params), caller, Surface.HTTP, services=services, **more
            )
        op = services.registry.get(op_id)
        return outcome, self._respond(outcome, op, caller.request_id)

    async def _item(self, caller: Any, approval_id: str) -> dict[str, Any]:
        """The request as ``approvals.get`` shows it to this person."""
        given = {"approval_id": approval_id}
        outcome, answer = await self._served("approvals.get", given, caller)
        if isinstance(outcome, OpError):
            raise _Refused(answer)
        return dict(outcome.value["item"])

    async def _shown_item(
        self, request: Request, caller: Any, approval_id: str
    ) -> ShownPlan:
        """An open request that a sign-in of this person can approve."""
        item = await self._item(caller, approval_id)
        may = item["decide"]["approve"]
        if not (may["allowed"] or may.get("console_url")):
            # A sign-in changes nothing here, so nobody is sent to the provider for it.
            told = may.get("next_step") or "This request can not be approved here."
            raise self._told(403, may["code"], may["reason"], told)
        content = {name: item.get(name) for name in _ITEM_FACTS}
        content |= {"plan_digest": item["plan_digest"], "decision": "approved"}
        subject = _subject(caller, request)
        return ShownPlan(
            caller.tenant, approval_id, content, caller.principal, subject, APPROVE
        )

    async def _shown_plan(
        self, request: Request, caller: Any, plan_ref: str
    ) -> ShownPlan:
        digest = self._services.registry.digest
        try:
            plan, refusal = await self._services.plans.get_console_plan(
                plan_ref, caller, digest
            )
        except Exception:
            logger.warning("the held plan could not be read", exc_info=True)
            raise self._code("UNAVAILABLE") from None
        if plan is None:
            raise self._plan(refusal)
        subject = _subject(caller, request)
        return ShownPlan(caller.tenant, plan_ref, plan, caller.principal, subject)

    async def show(self, request: Request) -> Response:
        caller = await self._caller(request)
        plan = await self._asked(request, caller)
        op = self._services.registry.get(str(plan.content["op"]))
        local = isinstance(caller, AnonymousCaller)
        return self._answer(
            {
                "result": {
                    "plan_ref": plan.plan_ref,
                    "op": plan.content["op"],
                    "title": op.summary if op else "",
                    "preview": plan.content["params"],
                    # Without sign-in the person on this machine confirms with one click.
                    "way": "here" if local else "sign_in",
                    "signed_in": local or PROOF_COOKIE in request.cookies,
                }
            }
        )

    async def show_item(self, request: Request) -> Response:
        caller = await self._caller(request)
        item = await self._asked(request, caller)
        op = self._services.registry.get(str(item.content["op"]))
        local = isinstance(caller, AnonymousCaller)
        way = {
            "title": op.summary if op else "",
            "way": "here" if local else "sign_in",
            "signed_in": local or PROOF_COOKIE in request.cookies,
        }
        return self._answer({"result": {**item.content, **way}})

    async def approve(self, request: Request) -> Response:
        """Approve the request, once, as the person who signed in for it."""
        caller = await self._person(request)
        item = await self._asked(request, caller)
        sent = await _sent(request)
        if sent.get("plan_digest") != item.content["plan_digest"]:
            raise self._code("PLAN_MISMATCH")
        given = await self._confirmation(request, caller, item)
        names = ("approval_id", "plan_digest", "decision")
        _outcome, answer = await self._served(
            "approvals.decide",
            {**{name: item.content[name] for name in names}, "reason": _reason(sent)},
            replace(caller, confirmation=given),
            # The sign-in counts once, so each click is a call of its own.
            idempotency_key=f"console-{secrets.token_hex(16)}",
        )
        return _without_cookies(answer)

    async def sign_in(self, request: Request) -> Response:
        caller = await self._person(request)
        plan = await self._asked(request, caller)
        cookie = secrets.token_urlsafe(32)
        address = await self._sign_in().start(plan, cookie)
        answer = self._answer({"result": {"address": address}})
        _keep(answer, BROWSER_COOKIE, cookie, _BROWSER_S)
        answer.delete_cookie(PROOF_COOKIE, secure=True, httponly=True)
        return answer

    async def back(self, request: Request) -> Response:
        """The provider's answer: a proof for the browser, and the page again."""
        caller = await self._caller(request)

        async def shown(purpose: str, reference: str) -> ShownPlan:
            return await self._shown(request, caller, purpose, reference)

        cookie = request.cookies.get(BROWSER_COOKIE, "")
        query = dict(request.query_params)
        done, proof = await self._sign_in().complete(query, cookie, shown)
        page = _PAGES[done.purpose] + done.reference
        answer = RedirectResponse(page, status_code=303)
        _keep(answer, PROOF_COOKIE, proof, _PROOF_S)
        return answer

    async def _confirmation(
        self, request: Request, caller: Any, plan: ShownPlan
    ) -> PlanConfirmation:
        now_ms = int(time.time() * 1000)
        named = {CALL: (plan.plan_ref, ""), APPROVE: ("", plan.plan_ref)}
        plan_ref, approval_id = named[plan.purpose]
        if isinstance(caller, AnonymousCaller):
            return PlanConfirmation(plan_ref, now_ms, "local page", approval_id)
        proof = request.cookies.get(PROOF_COOKIE, "")
        cookie = request.cookies.get(BROWSER_COOKIE, "")
        at_ms, method, second = await self._sign_in().spend(plan, proof, cookie)
        # The clock of the provider may be a little ahead.
        at_ms = min(at_ms, now_ms)
        return PlanConfirmation(plan_ref, at_ms, method, approval_id, second)

    async def confirm(self, request: Request) -> Response:
        """Run the held call, once, as the person who confirmed it."""
        from arbora.api.registry import Surface

        caller = await self._person(request)
        plan = await self._asked(request, caller)
        given = await self._confirmation(request, caller, plan)
        logger.info(
            "%s confirmed %s of %s (%s)",
            caller.principal,
            plan.plan_ref,
            plan.content["op"],
            given.method or "the provider names no method",
        )
        services = self._services
        held = await services.plans.held_call(
            plan.plan_ref, caller, services.registry.digest
        )
        if isinstance(held, OpError):
            raise self._plan(held)
        op_id, params = held
        with caller_session_scope(caller):
            outcome = await self._invoke(
                op_id,
                params,
                replace(caller, confirmation=given),
                Surface.CONSOLE,
                services=services,
                plan_ref=plan.plan_ref,
                idempotency_key=None,
                require_plan=False,
            )
        answer = self._respond(outcome, services.registry.get(op_id), caller.request_id)
        return _without_cookies(answer)

    def mount(self, app: FastAPI) -> None:
        plan, item = (
            "/console/confirmations/{plan_ref}",
            "/console/approvals/{approval_id}",
        )
        for path, method, handler in (
            (plan, "GET", self.show),
            (f"{plan}/sign-in", "POST", self.sign_in),
            (f"{plan}/confirm", "POST", self.confirm),
            (item, "GET", self.show_item),
            (f"{item}/sign-in", "POST", self.sign_in),
            (f"{item}/confirm", "POST", self.approve),
        ):
            app.add_api_route(
                path,
                self._guarded(handler),
                methods=[method],
                include_in_schema=False,
            )


async def _sent(request: Request) -> dict[str, Any]:
    """What the page sends: the digest of what it showed, and the person's reason.

    Without sign-in nothing else says what the person saw.
    """
    try:
        sent = json.loads(await request.body())
    except ValueError:
        return {}
    return sent if isinstance(sent, dict) else {}


def _reason(sent: Mapping[str, Any]) -> str:
    """The person's own words, else that they approved here; the operation judges them."""
    return str(sent.get("reason") or "").strip() or _SEEN_HERE


def _without_cookies(answer: Response) -> Response:
    for name in (PROOF_COOKIE, BROWSER_COOKIE):
        answer.delete_cookie(name, secure=True, httponly=True)
    return answer


def _keep(answer: Response, name: str, value: str, seconds: int) -> None:
    # ``lax``: the provider sends the browser back from another site.
    answer.set_cookie(
        name, value, max_age=seconds, secure=True, httponly=True, samesite="lax"
    )


def _page(sentence: str, status: int) -> HTMLResponse:
    """The refusal of a browser that comes from the provider: one sentence, no script."""
    text = f"<!doctype html><title>Arbora</title><p>{html.escape(sentence)}</p>"
    text += '<p><a href="/">Back to arbora</a></p>'
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    return HTMLResponse(text, status_code=status, headers=headers)


def mount_console_page(app: FastAPI, **parts: Any) -> None:
    """The page's requests below ``app``; the host mounts the provider's way back."""
    app.state.console_page = page = ConsolePage(**parts)
    page.mount(app)


def callback_route(page: ConsolePage) -> _Handler:
    """``GET /auth/fresh/callback``: where the provider sends the person back."""

    async def callback(request: Request) -> Response:
        try:
            return await page.back(request)
        except PlanSignInRefused as refused:
            logger.info("a confirmation ended without effect: %s", refused.reason)
            return _page(refused.sentence, 403)
        except _Refused as refused:
            sentence = (
                "This confirmation is no longer open. Start again from the request."
            )
            return _page(sentence, refused.response.status_code)
        except IdentityUnavailable:
            logger.warning("a confirmation could not be checked", exc_info=True)
            return _page(_NOT_CHECKED, 503)

    return callback
