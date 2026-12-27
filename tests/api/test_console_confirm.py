"""A person confirms one held plan on arbora's own page (ARBORA-OPS-R918.12.2)."""

from __future__ import annotations

import time
from dataclasses import fields, replace
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.http.console_confirm import PLAN_SIGN_IN, ConsolePage, callback_route
from arbora.api.invoke.attended import LOCAL_PAGE, with_own_client
from arbora.api.invoke.pipeline_authority import _console_ready, console_gate
from arbora.api.invoke.steps import (
    AnonymousCaller,
    PlanConfirmation,
    VerifiedCaller,
)
from arbora.api.registry import Confirm, Effect, Surface
from arbora.identity.fresh_flow import FRESH_CALLBACK, FreshClient, FreshFlow
from arbora.identity.fresh_sign_in import RequiredMethods
from arbora.identity.plan_sign_in import PlanSignIn
from arbora.security.operation_result import OpError, OpResult
from tests._declared_call import require_declared
from tests.identity.test_fresh_flow import ISSUER, _Provider, _Seals

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.12.2")

PAGE = "https://arbora.example"
REF = "plan-1"
ITEM = "action_approval:p-1"
PLAN, ASKED = f"/console/confirmations/{REF}", f"/console/approvals/{ITEM}"
_CONSOLE = SimpleNamespace(
    id="ops.backup", confirm=Confirm.CONSOLE, effect=Effect.ADMIN, scope="ops:admin"
)

_FACTS = tuple(field.name for field in fields(AnonymousCaller) if field.init)


def _person(**changes: Any) -> VerifiedCaller:
    facts: dict[str, Any] = {
        "principal": "usr:1",
        "tenant": "acme",
        "principal_kind": "human",
        "delegated": False,
        "credential_kind": "bearer",
        "client": "web",
        "own_request": True,
        "mfa_at_ms": None,
        "confirmation": None,
        "request_id": "r-1",
        "effective_scopes": frozenset(),
        "engine_claims": {},
        "authenticated": True,
        "policy_revision": "r",
    }
    return VerifiedCaller(**{**facts, **changes})


def _confirmed(ref: str = REF, age_ms: int = 0) -> PlanConfirmation:
    return PlanConfirmation(ref, int(time.time() * 1000) - age_ms)


def _refusal(caller: Any, plan_ref: str | None, surface: Surface) -> str:
    refused = console_gate(_CONSOLE, caller, surface, SimpleNamespace(), plan_ref)
    return "" if refused is None else refused.code


def test_the_page_sees_the_plan_and_only_a_confirmation_runs_it() -> None:
    page = Surface.CONSOLE
    assert _refusal(_person(), None, page) == ""
    assert _refusal(_person(), REF, page) == "PRINCIPAL_NOT_ALLOWED"
    assert _refusal(_person(confirmation=_confirmed()), REF, page) == ""
    for refused in (
        _person(confirmation=_confirmed("plan-2")),
        _person(confirmation=_confirmed(age_ms=900_001)),
        _person(confirmation=_confirmed(), delegated=True),
        _person(confirmation=_confirmed(), principal_kind="service"),
        _person(confirmation=_confirmed(), principal_kind="agent"),
    ):
        assert _refusal(refused, REF, page) == "PRINCIPAL_NOT_ALLOWED"
    # Neither the token nor a bypass: any other door has no confirmation at all.
    for door in (Surface.HTTP, Surface.MCP, Surface.A2A):
        assert not _console_ready(_person(confirmation=_confirmed()), door, REF)
        assert not _console_ready(_person(), door, None)


def test_nothing_inside_another_operation_keeps_the_confirmation() -> None:
    caller = _person(confirmation=_confirmed())
    own = with_own_client("ops.backup", {}, caller, nested=False)
    assert own.confirmation == caller.confirmation
    inner = with_own_client("ops.backup", {}, caller, nested=True)
    assert inner.confirmation is None


def _request(origin: str | None) -> Any:
    return SimpleNamespace(headers={"origin": origin} if origin else {}, scope={})


def test_only_the_page_of_arbora_is_the_console() -> None:
    door = AmbientHTTPAuthenticator(console_origin=PAGE, web_client="web")
    assert door.is_console_request(_request(PAGE), _person())
    for request, caller in (
        (_request(None), _person()),
        (_request("https://other.example"), _person()),
        (_request(PAGE), _person(client="tool")),
        (_request(PAGE), _person(client="")),
        (_request(PAGE), _person(delegated=True)),
        (_request(PAGE), _person(principal_kind="service")),
        (_request(PAGE), _person(own_request=False)),
    ):
        assert not door.is_console_request(request, caller)
    bare = AmbientHTTPAuthenticator(console_origin=PAGE)
    assert not bare.is_console_request(_request(PAGE), _person(client=""))
    local = _person(credential_kind="none", admission=LOCAL_PAGE)
    assert door.is_console_request(_request(None), local)
    # The secret of the installation is no person: every program can read it.
    secret = _person(credential_kind="none", admission="secret")
    assert not door.is_console_request(_request(PAGE), secret)


def test_the_page_calls_every_other_operation_like_any_client() -> None:
    from arbora.api.http.routes import _operation_surface

    door = AmbientHTTPAuthenticator(console_origin=PAGE, web_client="web")
    asked = (_request(PAGE), _person(), door.is_console_request)
    served = SimpleNamespace(surfaces={Surface.HTTP, Surface.CONSOLE})
    assert _operation_surface(*asked, served) is Surface.CONSOLE
    assert (
        _operation_surface(*asked, SimpleNamespace(surfaces={Surface.HTTP}))
        is Surface.HTTP
    )
    foreign = (_request(None), _person(), door.is_console_request)
    assert _operation_surface(*foreign, served) is Surface.HTTP


def _waits_for_a_sign_in() -> dict[str, Any]:
    return {
        "allowed": False,
        "code": "SELF_APPROVAL",
        "reason": "second_factor_too_old",
        "next_step": "open console_url and sign in again to approve this one request",
        "console_url": f"/console/approve/{ITEM}",
    }


def _accepts(op_id: str, params: Any, given: Any) -> None:
    """The real parameters of the operation; a write names its key or its plan."""
    judge = {"ops.backup": lambda *_: None}.get(op_id, require_declared)
    judge(op_id, params)
    named = given.get("idempotency_key") or given.get("plan_ref")
    assert named or op_id == "approvals.get", op_id


class _Plans:
    def __init__(self) -> None:
        self.shown: dict[str, Any] = {"label": "before"}

    async def get_console_plan(self, ref: str, caller: Any, _digest: str) -> Any:
        if ref != REF or caller.principal != "usr:1":
            return None, OpError("PLAN_MISMATCH")
        return {"plan_ref": ref, "op": "ops.backup", "params": self.shown}, None

    async def held_call(self, *_given: Any) -> Any:
        return "ops.backup", {"label": "before", "token": "sealed"}


class _Door:
    """The routes of the page over a caller, a provider and held plans of the test."""

    def __init__(self, required: RequiredMethods | None = None) -> None:
        self.caller = _person()
        self.calls: list[Any] = []
        self.now = float(int(time.time()))
        self.item: dict[str, Any] = {
            "op": "notes.remove",
            "call": {"arguments": {"id": "n1"}},
            "plan_digest": "d1",
            "asked_by": {"id": "agent-7", "kind": "agent", "over": "agent run"},
            "asked_at_ms": 5,
            "why_asked": "It can destroy something.",
            "money": False,
            "decide": {"approve": _waits_for_a_sign_in()},
        }
        self.provider, self.plans = _Provider(), _Plans()
        client = FreshClient("corp", ISSUER, "web", PAGE, lambda: "minted")
        flow = FreshFlow(
            _Seals(),
            self.provider,  # type: ignore[arg-type]
            client,
            required=required,
            clock=lambda: self.now,
        )
        auth: Any = AmbientHTTPAuthenticator(console_origin=PAGE, web_client="web")
        auth.authenticate = self._authenticate
        bindings = {PLAN_SIGN_IN: PlanSignIn(lambda: flow, "corp")}
        registry = SimpleNamespace(digest="g", get=lambda _op: None)
        services = SimpleNamespace(
            registry=registry,
            plans=self.plans,
            runtime=SimpleNamespace(bindings=bindings),
        )
        page = ConsolePage(
            services=services, auth=auth, invoke=self._invoke, respond=self._respond
        )
        app = FastAPI()
        page.mount(app)
        app.add_route(FRESH_CALLBACK, callback_route(page), methods=["GET"])
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url=PAGE,
            headers={"Origin": PAGE, "Authorization": f"Bearer {_token('alice')}"},
        )

    async def _authenticate(self, _request: Any) -> Any:
        return self.caller

    async def _invoke(
        self, op_id: str, params: Any, caller: Any, *more: Any, **kw: Any
    ):
        _accepts(op_id, params, kw)
        reads = {"approvals.get": {"item": {**self.item, **params}}}
        self.calls += [(op_id, params, caller, more, kw)] * (op_id not in reads)
        return OpResult(value=reads.get(op_id, {"done": True}))

    def _respond(self, outcome: Any, _op: Any, _request_id: str) -> Any:
        from fastapi.responses import JSONResponse

        return JSONResponse(outcome.value)

    async def back(self, path: str = PLAN, **changes: Any) -> httpx.Response:
        started = await self.http.post(f"{path}/sign-in")
        assert started.status_code == 200, started.text
        address = started.json()["result"]["address"]
        stated = {
            "auth_time": int(self.now),
            "iat": self.now,
            "exp": self.now + 300,
            **changes,
        }
        query = self.provider.signs_in(address, **stated)
        return await self.http.get(FRESH_CALLBACK, params=query)

    async def confirm(
        self, path: str = PLAN, digest: str = "d1", **more: Any
    ) -> tuple[int, str]:
        shown = {"plan_digest": digest, **more}
        done = await self.http.post(f"{path}/confirm", json=shown)
        error = done.json().get("error", {})
        return done.status_code, str(error.get("details", {}).get("reason", ""))


async def test_the_page_says_why_a_plan_can_not_be_used_any_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door = _Door()
    said = "arbora has started again; preview the call again"

    async def refused(*_given: Any) -> Any:
        return None, OpError("PLAN_STALE", {"reason": said})

    monkeypatch.setattr(door.plans, "get_console_plan", refused)
    answer = await door.http.get(f"/console/confirmations/{REF}")
    error = answer.json()["error"]
    assert (answer.status_code, error["code"], error["message"]) == (
        409,
        "PLAN_STALE",
        said,
    )


def _token(subject: str) -> str:
    """A token whose signature the door of the test has checked already."""
    import base64
    import json

    body = base64.urlsafe_b64encode(json.dumps({"sub": subject}).encode()).decode()
    return f"h.{body.rstrip('=')}.s"


async def test_the_held_call_runs_once_after_the_person_signed_in_again() -> None:
    door = _Door()
    shown = (await door.http.get(f"/console/confirmations/{REF}")).json()["result"]
    assert (shown["op"], shown["preview"]) == ("ops.backup", {"label": "before"})
    assert (shown["way"], shown["signed_in"]) == ("sign_in", False)
    assert await door.confirm() == (403, "fresh_sign_in_spent")
    back = await door.back(acr="2", amr=["pwd", "otp"])
    assert back.status_code == 303, back.text
    assert back.headers["location"] == f"/console/confirm/{REF}"
    assert (await door.confirm())[0] == 200
    ((op_id, params, caller, more, given),) = door.calls
    assert (op_id, params["token"], more) == (
        "ops.backup",
        "sealed",
        (Surface.CONSOLE,),
    )
    assert given["plan_ref"] == REF
    assert caller.confirmation.plan_ref == REF
    assert caller.confirmation.method == "acr=2; amr=pwd otp"
    assert await door.confirm() == (403, "fresh_sign_in_spent")
    assert len(door.calls) == 1


async def test_a_sign_in_that_proves_nothing_names_the_way_out() -> None:
    door = _Door()
    for stated, said in (
        ({"auth_time": None}, "does not say when you signed in"),
        ({"auth_time": int(door.now) - 3600}, "did not ask you to sign in again"),
        ({"sub": "bob"}, "Somebody else signed in"),
    ):
        back = await door.back(**stated)
        assert (back.status_code, said in back.text) == (403, True), back.text
        assert (await door.confirm())[0] == 403
    assert "arbora-identity" in (await door.back(auth_time=None)).text
    strict = _Door(RequiredMethods(acr=(), amr=("otp",)))
    assert "stronger sign-in" in (await strict.back(amr=["pwd"])).text
    assert (await strict.back(amr=["pwd", "otp"])).status_code == 303
    assert door.calls == []


async def test_a_plan_that_changed_or_waited_too_long_is_not_confirmed() -> None:
    door = _Door()
    assert (await door.back()).status_code == 303
    door.plans.shown = {"label": "another"}
    assert await door.confirm() == (403, "changed")
    assert (await door.back()).status_code == 303
    door.now += 301
    assert await door.confirm() == (403, "auth_time_old")
    assert door.calls == []


async def test_a_program_and_an_agent_never_reach_the_confirmation() -> None:
    door = _Door()
    assert (await door.back()).status_code == 303
    for impostor in (
        _person(client="tool"),
        _person(delegated=True),
        _person(principal_kind="service"),
        _person(own_request=False),
    ):
        door.caller = impostor
        assert await door.confirm() == (403, "not_the_page")
        started = await door.http.post(f"/console/confirmations/{REF}/sign-in")
        assert started.status_code == 403
    door.caller = _person(principal="usr:2")
    status, _ = await door.confirm()
    assert status != 200
    assert door.calls == []


async def test_the_address_of_the_provider_asks_for_a_new_sign_in() -> None:
    door = _Door()
    started = await door.http.post(f"/console/confirmations/{REF}/sign-in")
    address = started.json()["result"]["address"]
    asked = parse_qs(urlsplit(address).query)
    assert (asked["prompt"], asked["max_age"]) == (["login"], ["0"])
    assert "HttpOnly" in started.headers["set-cookie"]
    assert "Secure" in started.headers["set-cookie"]


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
async def test_a_request_is_approved_once_by_a_sign_in_for_exactly_it() -> None:
    door = _Door()
    shown = (await door.http.get(ASKED)).json()["result"]
    assert (shown["op"], shown["call"]) == ("notes.remove", door.item["call"])
    for whose in ("asked_by", "asked_at_ms", "why_asked", "money"):
        assert shown[whose] == door.item[whose]
    assert (shown["plan_digest"], shown["way"], shown["signed_in"]) == (
        "d1",
        "sign_in",
        False,
    )
    assert await door.confirm(ASKED) == (403, "fresh_sign_in_spent")
    # The clock of the provider is a little ahead.
    door.now += 20
    back = await door.back(ASKED)
    assert (back.status_code, back.headers["location"]) == (
        303,
        f"/console/approve/{ITEM}",
    )
    assert (await door.confirm(ASKED))[0] == 200
    ((op_id, params, caller, _more, _kw),) = door.calls
    decided = {"approval_id": ITEM, "plan_digest": "d1", "decision": "approved"}
    assert params.pop("reason")
    assert (op_id, params) == ("approvals.decide", decided)
    given = caller.confirmation
    assert (given.approval_id, given.plan_ref) == (ITEM, "")
    assert given.at_ms <= time.time() * 1000
    # The installation names no way to prove a second factor, so nothing proved one.
    assert given.second_factor is False
    assert dict(door.http.cookies) == {}
    assert await door.confirm(ASKED) == (403, "fresh_sign_in_spent")
    assert len(door.calls) == 1


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
@pytest.mark.parametrize(
    ("written", "kept"),
    [
        ({"reason": " It was agreed on Monday. "}, "It was agreed on Monday."),
        ({"reason": "  "}, "The person read the request on arbora's own page"),
        ({}, "The person read the request on arbora's own page"),
    ],
)
async def test_the_person_may_say_why_they_approve(written: Any, kept: str) -> None:
    door = _Door()
    assert (await door.back(ASKED)).status_code == 303
    assert (await door.confirm(ASKED, **written))[0] == 200
    ((_op, params, _caller, _more, _kw),) = door.calls
    assert params["reason"].startswith(kept)


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
@pytest.mark.parametrize(
    ("second", "said"), [(True, "factor proven"), (False, "factor not proven")]
)
def test_the_audit_says_whether_a_second_factor_was_proven(
    second: bool, said: str
) -> None:
    given = PlanConfirmation("", 7, "amr=otp", ITEM, second)
    assert given.evidence() == f"at=7; amr=otp; second {said}"


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
async def test_a_sign_in_for_another_thing_approves_nothing() -> None:
    """A plan and a request never share a sign-in, and a changed request needs a new one."""
    door = _Door()
    other = f"{ASKED}-other"
    for signed, used in ((PLAN, ASKED), (ASKED, PLAN), (ASKED, other)):
        assert (await door.back(signed)).status_code == 303
        status, _reason = await door.confirm(used)
        assert status == 403
    assert (await door.back(ASKED)).status_code == 303
    for name, now in (("plan_digest", "d2"), ("asked_by", {"id": "somebody"})):
        door.item[name] = now
        shown = door.item["plan_digest"]
        assert await door.confirm(ASKED, shown) == (403, "changed")
        assert (await door.back(ASKED)).status_code == 303
    assert (await door.back(ASKED)).status_code == 303
    door.now += 301
    assert await door.confirm(ASKED, "d2") == (403, "auth_time_old")
    assert door.calls == []


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
async def test_nobody_signs_in_for_what_they_can_not_approve() -> None:
    door = _Door()
    refused = {"allowed": False, "code": "SELF_APPROVAL"}
    refused |= {"reason": "another_approver_exists", "next_step": "ask them"}
    door.item["decide"] = {"approve": refused}
    for asked in (door.http.get(ASKED), door.http.post(f"{ASKED}/sign-in")):
        answer = await asked
        assert (answer.status_code, answer.json()["error"]["details"]["reason"]) == (
            403,
            "another_approver_exists",
        )
    door.item["decide"] = {"approve": _waits_for_a_sign_in()}
    for impostor in (_person(client="tool"), _person(delegated=True)):
        door.caller = impostor
        started = await door.http.post(f"{ASKED}/sign-in")
        assert started.json()["error"]["details"]["reason"] == "not_the_page"
        assert await door.confirm(ASKED) == (403, "not_the_page")
    assert door.calls == []


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
async def test_without_sign_in_the_person_on_the_page_approves_with_one_click() -> None:
    door = _Door()
    signed_in = {name: getattr(door.caller, name) for name in _FACTS}
    here: Any = AnonymousCaller(
        **{**signed_in, "credential_kind": "none", "admission": LOCAL_PAGE}
    )
    door.caller = here
    door.item["decide"] = {"approve": {"allowed": True}}
    shown = (await door.http.get(ASKED)).json()["result"]
    assert (shown["way"], shown["signed_in"]) == ("here", True)
    # The secret of the installation is no person: every program can read it.
    door.caller = replace(here, admission="secret")
    assert await door.confirm(ASKED) == (403, "not_the_page")
    assert door.calls == []
    door.caller = here
    # Without sign-in only the digest says what the person saw.
    assert (await door.confirm(ASKED, "d2"))[0] == 409
    assert (await door.http.post(f"{ASKED}/confirm")).status_code == 409
    assert door.calls == []
    assert (await door.confirm(ASKED))[0] == 200
    ((op_id, _params, caller, _more, _kw),) = door.calls
    assert (op_id, caller.confirmation.approval_id) == ("approvals.decide", ITEM)


@pytest.mark.spec("ARBORA-OPS-R918.12.2")
def test_the_page_carries_out_every_call_that_is_confirmed_on_it() -> None:
    """Else the person confirms a held call and it is refused at any door."""
    from arbora.api.ops.registry_factory import get_registry

    asked = [op for op in get_registry() if op.confirm is Confirm.CONSOLE]
    assert [op.id for op in asked if Surface.CONSOLE not in op.surfaces] == []
    assert len(asked) > 30
