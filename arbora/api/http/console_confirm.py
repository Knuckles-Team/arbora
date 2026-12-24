"""The page on which a person confirms one held plan (ARBORA-OPS-R918.12.2).

``GET /console/confirmations/{ref}`` shows the person their own plan. ``POST .../sign-in`` sends
them to the identity provider, which brings them back to :func:`callback_route`, and
``POST .../confirm`` runs the held call. The page sends only the reference: the operation
and its arguments come from the sealed plan. No token of a program and no agent gets here,
because the door admits only what a person sends from arbora's own page.
"""

from __future__ import annotations

import html
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from arbora.api.invoke.steps import AnonymousCaller, PlanConfirmation
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.plan_sign_in import PlanSignInRefused, ShownPlan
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
_NOT_CHECKED = "The confirmation could not be checked now. Nothing was changed."
_NOT_THE_PAGE = "Open this confirmation in the web interface of arbora."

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

    async def _shown(self, request: Request, caller: Any, plan_ref: str) -> ShownPlan:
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
        plan = await self._shown(request, caller, request.path_params["plan_ref"])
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

    async def sign_in(self, request: Request) -> Response:
        caller = await self._person(request)
        plan = await self._shown(request, caller, request.path_params["plan_ref"])
        cookie = secrets.token_urlsafe(32)
        address = await self._sign_in().start(plan, cookie)
        answer = self._answer({"result": {"address": address}})
        _keep(answer, BROWSER_COOKIE, cookie, _BROWSER_S)
        answer.delete_cookie(PROOF_COOKIE, secure=True, httponly=True)
        return answer

    async def back(self, request: Request) -> Response:
        """The provider's answer: a proof for the browser, and the page again."""
        caller = await self._caller(request)

        async def shown(plan_ref: str) -> ShownPlan:
            return await self._shown(request, caller, plan_ref)

        cookie = request.cookies.get(BROWSER_COOKIE, "")
        query = dict(request.query_params)
        plan_ref, proof = await self._sign_in().complete(query, cookie, shown)
        answer = RedirectResponse(f"/console/confirm/{plan_ref}", status_code=303)
        _keep(answer, PROOF_COOKIE, proof, _PROOF_S)
        return answer

    async def _confirmation(
        self, request: Request, caller: Any, plan: ShownPlan
    ) -> PlanConfirmation:
        if isinstance(caller, AnonymousCaller):
            now_ms = int(time.time() * 1000)
            return PlanConfirmation(plan.plan_ref, now_ms, "local page")
        proof = request.cookies.get(PROOF_COOKIE, "")
        cookie = request.cookies.get(BROWSER_COOKIE, "")
        at_ms, method = await self._sign_in().spend(plan, proof, cookie)
        return PlanConfirmation(plan.plan_ref, at_ms, method)

    async def confirm(self, request: Request) -> Response:
        """Run the held call, once, as the person who confirmed it."""
        from arbora.api.registry import Surface

        caller = await self._person(request)
        plan = await self._shown(request, caller, request.path_params["plan_ref"])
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
        for name in (PROOF_COOKIE, BROWSER_COOKIE):
            answer.delete_cookie(name, secure=True, httponly=True)
        return answer

    def mount(self, app: FastAPI) -> None:
        path = "/console/confirmations/{plan_ref}"
        for suffix, method, handler in (
            ("", "GET", self.show),
            ("/sign-in", "POST", self.sign_in),
            ("/confirm", "POST", self.confirm),
        ):
            app.add_api_route(
                path + suffix,
                self._guarded(handler),
                methods=[method],
                include_in_schema=False,
            )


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
