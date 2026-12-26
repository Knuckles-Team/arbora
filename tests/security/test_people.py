"""One name for a person at every door, and what they may do (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.security import people, token_rights
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.people import DirectoryPeople, PersonRefused
from arbora.security.run_authority import CallerRevocations, RunCredentialLease
from arbora.security.token_age import ALWAYS, Cutoff

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.3")

ISSUER = "https://idp.example/tenant/one"
HELD = ("kg:read", "kv:write", "work:write")
SCOPES = {
    "kg:read": "user",
    "kg:write": "user",
    "kv:write": "user",
    "work:write": "user",
    "kg:admin": "admin",
    "approvals:decide": "approver",
}


@pytest.fixture(autouse=True)
def known_scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_rights, "scope_classes", lambda: SCOPES)
    for name in ("ROLES_CLAIMS", "GROUPS_CLAIMS", "REQUIRED_CLAIM", "TENANT_RULES"):
        monkeypatch.delenv(f"ARBORA_{name}", raising=False)


class Engine:
    """The three engine calls over a small directory."""

    def __init__(self) -> None:
        self.links: dict[str, str] = {}
        self.stated: list[dict[str, Any]] = []
        self.scopes: dict[str, tuple[str, ...]] = {}
        self.status = "active"
        self.kind = "human"
        self.mfa_required = False
        self.bootstrap = False
        self.outcome = "ok"
        self.fault: Exception | None = None
        self.records: list[tuple[str, str, str]] = []
        self.notes: list[str] = []
        self.roles: tuple[str, ...] = ("person", "tenant:acme")
        self.signed_in = 0
        self.cut = ALWAYS
        self.sessions: dict[str, str] = {}

    async def cutoff(self, _principal: str) -> Cutoff:
        if self.fault:
            raise self.fault
        return self.cut

    async def end_tokens(self, _principal: str, to: Cutoff) -> None:
        self.cut = self.cut.with_later(to)

    async def open_session(self, request: Any) -> dict[str, Any]:
        answer = await self.sign_in(request)
        if answer["outcome"] == "ok":
            self.sessions[request["session_token"]] = answer["principal_id"]
        return answer

    async def session_holder(self, secret: str) -> str | None:
        return self.sessions.get(secret)

    async def end_session(self, secret: str) -> None:
        self.sessions.pop(secret, None)

    async def sign_in(self, request: Any) -> dict[str, Any]:
        await asyncio.sleep(0)
        if self.fault:
            raise self.fault
        self.stated.append(dict(request))
        if self.outcome != "ok":
            return {"outcome": self.outcome}
        self.signed_in += 1
        subject = request["subject"]
        self.links.setdefault(subject, f"usr:{len(self.links) + 1}")
        return {"outcome": "ok", "principal_id": self.links[subject]}

    async def linked(self, _idp: str, subject: str) -> str | None:
        if self.fault:
            raise self.fault
        return self.links.get(subject)

    async def current(self, principal: str) -> Any:
        if self.fault:
            raise self.fault
        return SimpleNamespace(
            principal_id=principal,
            kind=self.kind,
            status=self.status,
            is_bootstrap=self.bootstrap,
            mfa_required=self.mfa_required,
            username="ada",
            roles=self.roles,
            groups=("staff",),
            scopes=self.scopes.get(principal, HELD),
            last_sign_in_ms=self.signed_in,
        )

    async def record(
        self, principal: str, before: str, after: str, note: str = ""
    ) -> None:
        self.records.append((principal, before, after))
        if note:
            self.notes.append(note)


def _people(engine: Engine, clock: Any = lambda: 1_000.0) -> DirectoryPeople:
    return DirectoryPeople(
        engine,
        idp_id="primary-oidc",
        issuer=ISSUER,
        tenant=lambda: "acme",
        clients=frozenset({"console"}),
        clock=clock,
    )


def _claims(**changes: Any) -> dict[str, Any]:
    claims = {
        "iss": ISSUER,
        "sub": "subject-1",
        "azp": "console",
        "tenant_id": "acme",
        "roles": ["staff"],
        "email": "ada@example.invalid",
        "preferred_username": "ada",
        "iat": 900,
        "exp": 2_000,
        **changes,
    }
    return {name: value for name, value in claims.items() if value is not None}


def _name(engine: Any, claims: dict[str, Any], *token: str) -> ActorContext:
    directory = engine if isinstance(engine, DirectoryPeople) else _people(engine)
    actor = ActorContext(
        actor_id=str(claims.get("sub")),
        actor_type=ActorType.HUMAN,
        roles=token,
        tenant_id="acme",
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    return asyncio.run(directory.name(actor, claims))


def _refusal(engine: Any, claims: dict[str, Any]) -> PersonRefused:
    with pytest.raises(PersonRefused) as refused:
        _name(engine, claims)
    return refused.value


def test_a_person_gets_the_id_and_the_rights_of_the_directory() -> None:
    engine = Engine()
    named = _name(engine, _claims())
    assert (named.actor_id, named.person_id) == ("usr:1", "usr:1")
    assert named.person_label == "ada"
    assert set(HELD) <= set(named.roles) and "tenant:acme" in named.roles
    [request] = engine.stated
    assert request["claims"] == {
        "iss": [ISSUER],
        "tenant": ["acme"],
        "roles": ["staff"],
    }


def test_the_rights_are_asked_for_at_each_request_and_the_person_once() -> None:
    engine = Engine()
    directory = _people(engine)
    _name(directory, _claims())
    engine.scopes["usr:1"] = ("kg:read",)
    named = _name(directory, _claims())
    assert "kv:write" not in named.roles and len(engine.stated) == 1
    engine.status = "disabled"
    assert _refusal(directory, _claims()).code == "PERSON_REFUSED"


def test_many_tokens_and_two_at_once_lead_to_one_person() -> None:
    engine = Engine()
    directory = _people(engine)

    async def both() -> list[ActorContext]:
        actor = ActorContext(
            actor_id="subject-1",
            actor_type=ActorType.HUMAN,
            roles=(),
            tenant_id="acme",
            used_by=SessionUse.REQUEST,
        )
        same = [directory.name(actor, _claims()) for _ in range(5)]
        return await asyncio.gather(*same)

    assert {named.actor_id for named in asyncio.run(both())} == {"usr:1"}
    assert len(engine.stated) == 1 and len(engine.links) == 1


@pytest.mark.parametrize(
    "service",
    [
        {"sub": "reports", "azp": "reports"},
        {"sub": "reports@clients", "azp": "reports", "gty": "client-credentials"},
        {"idtyp": "app", "azp": "reports"},
        {"principal_kind": "service"},
        {
            "preferred_username": "service-account-reports",
            "azp": "reports",
            "client_id": "reports",
        },
    ],
)
def test_a_service_never_becomes_a_person(service: dict[str, Any]) -> None:
    engine = Engine()
    claims = _claims(**{"email": None, "preferred_username": None, **service})
    named = _name(engine, claims, "kg:read")
    assert named.actor_id == claims["sub"] and named.person_id == ""
    assert engine.stated == [] and engine.links == {}


@pytest.mark.parametrize(
    "unclear",
    [
        {"email": None, "preferred_username": None, "azp": "unlisted"},
        {"email": None, "preferred_username": None, "azp": None},
        {"preferred_username": "service-account-bob"},
        {"gty": "client-credentials"},
        {"idtyp": "app"},
        {"principal_kind": "robot"},
        {"iss": "https://other.example"},
        {"sub": None},
    ],
)
def test_a_token_that_does_not_show_who_uses_it_is_refused(
    unclear: dict[str, Any],
) -> None:
    """Else its holder would keep the rights in the token, also when they are disabled."""
    engine = Engine()
    engine.links["subject-1"] = "usr:1"
    refused = _refusal(engine, _claims(scope="kg:admin", **unclear))
    assert (refused.code, refused.status_code) == ("CALLER_UNCLEAR", 403)
    assert "claim email" in refused.sentence
    assert engine.stated == []


def test_a_bare_token_of_the_web_client_is_a_persons() -> None:
    engine = Engine()
    bare = _claims(email=None, preferred_username=None, scope="kg:admin")
    assert _name(engine, bare).actor_id == "usr:1"
    engine.status = "disabled"
    assert _refusal(engine, bare).code == "PERSON_REFUSED"


def test_a_token_for_acting_in_a_persons_name_creates_nobody() -> None:
    engine = Engine()
    exchanged = _claims(act={"sub": "some-agent"})
    assert _refusal(engine, exchanged).code == "PERSON_REFUSED"
    assert engine.stated == [] and engine.links == {}
    engine.links["subject-1"] = "usr:9"
    assert _name(engine, exchanged).actor_id == "usr:9" and engine.stated == []


@pytest.mark.parametrize("subject", ["usr:1", "USR:1", "system", "anonymous"])
def test_a_reserved_name_is_refused_for_every_token(subject: str) -> None:
    engine = Engine()
    assert _refusal(engine, _claims(sub=subject)).code == "NAME_RESERVED"
    service = _claims(sub=subject, preferred_username="service-account-x")
    assert _refusal(engine, service).code == "NAME_RESERVED"


@pytest.mark.parametrize(
    ("change", "code", "word"),
    [
        ({"tenant_id": "other"}, "TENANT_DENIED", "another organisation"),
        ({"tenant_id": None}, "TENANT_UNRESOLVED", "claim tenant_id is missing"),
        ({"tenant": "other"}, None, ""),
    ],
)
def test_the_tenant_of_the_token_must_be_this_one(
    change: dict[str, Any], code: str | None, word: str
) -> None:
    engine = Engine()
    if code is None:
        # The first of the default claims names the tenant.
        assert _name(engine, _claims(**change)).person_id == "usr:1"
        return
    refused = _refusal(engine, _claims(**change))
    assert refused.code == code and word in refused.sentence
    assert engine.stated == [] and engine.links == {}


def test_the_required_claim_is_checked_before_the_engine_hears_of_anybody(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_REQUIRED_CLAIM", "groups=staff")
    engine = Engine()
    refused = _refusal(engine, _claims())
    assert refused.code == "PERSON_NOT_ADMITTED" and "groups" in refused.sentence
    assert "is missing" not in _refusal(engine, _claims(groups=["guests"])).sentence
    assert engine.stated == []
    assert _name(engine, _claims(groups=["staff"])).person_id == "usr:1"


def test_only_a_listed_client_with_role_claims_changes_roles() -> None:
    engine = Engine()
    directory = _people(engine)
    _name(directory, _claims())
    _name(directory, _claims(azp="phone", roles=[], exp=2_001))
    _name(directory, _claims(roles=None, exp=2_002))
    assert len(engine.stated) == 1
    _name(directory, _claims(roles=[], iat=901, exp=2_003))
    assert engine.stated[-1]["claims"] == {"iss": [ISSUER], "tenant": ["acme"]}


def test_another_client_creates_a_person_without_the_roles_it_claims() -> None:
    engine = Engine()
    _name(engine, _claims(azp="phone", roles=["admins"]))
    assert engine.stated[0]["claims"] == {"iss": [ISSUER], "tenant": ["acme"]}


def test_the_token_narrows_the_rights_and_never_widens_them() -> None:
    engine = Engine()
    engine.scopes["usr:1"] = (*HELD, "kg:admin", "approvals:decide")
    full = _name(engine, _claims())
    assert "kg:admin" in full.roles
    limited = _name(engine, _claims(), "kg:read")
    assert "kg:read" in limited.roles
    assert not {"kv:write", "kg:admin", "approvals:decide"} & set(limited.roles)
    misspelled = _name(engine, _claims(), "kg:raed")
    assert not set(SCOPES) & set(misspelled.roles)
    engine.scopes["usr:1"] = HELD
    assert "kg:admin" not in _name(engine, _claims(), "kg:admin").roles


def test_an_unlisted_client_gets_no_administrator_rights_unasked() -> None:
    engine = Engine()
    engine.scopes["usr:1"] = (*HELD, "kg:admin", "approvals:decide")
    named = _name(engine, _claims(azp="phone"))
    assert set(HELD) <= set(named.roles)
    assert not {"kg:admin", "approvals:decide"} & set(named.roles)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"outcome": "bad"}, "PERSON_REFUSED"),
        ({"outcome": "mfa_required"}, "SECOND_FACTOR_REQUIRED"),
        ({"mfa_required": True}, "SECOND_FACTOR_REQUIRED"),
        ({"bootstrap": True}, "PERSON_REFUSED"),
        ({"kind": "service"}, "PERSON_REFUSED"),
        ({"fault": TimeoutError()}, "IDENTITY_UNAVAILABLE"),
        ({"fault": ConnectionError()}, "IDENTITY_UNAVAILABLE"),
    ],
)
def test_every_unclear_answer_refuses(change: dict[str, Any], code: str) -> None:
    engine = Engine()
    for name, value in change.items():
        setattr(engine, name, value)
    refused = _refusal(engine, _claims())
    assert refused.code == code and refused.sentence.startswith(people.SENTENCES[code])


def test_a_flood_of_new_people_does_not_hold_up_a_known_one() -> None:
    engine, now = Engine(), [1_000.0]
    directory = _people(engine, lambda: now[0])
    for number in range(60):
        _name(directory, _claims(sub=f"new-{number}"))
    refused = _refusal(directory, _claims(sub="one-more"))
    assert (refused.code, refused.status_code) == ("RATE_LIMITED", 429)
    assert _name(directory, _claims(sub="new-3", exp=2_001)).person_id == "usr:4"
    now[0] += 61
    assert _name(directory, _claims(sub="one-more")).person_id == "usr:61"


def test_a_new_person_and_a_changed_role_are_recorded_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Engine()
    directory = _people(engine)
    _name(directory, _claims())
    _name(directory, _claims(exp=2_001))
    assert engine.records == [("usr:1", "", "person,tenant:acme")]

    asked = engine.sign_in

    async def promoted(request: Any) -> dict[str, Any]:
        engine.roles = ("editor", "person", "tenant:acme")
        return dict(await asked(request))

    monkeypatch.setattr(engine, "sign_in", promoted)
    _name(directory, _claims(iat=901, exp=2_002))
    before, after = "person,tenant:acme", "editor,person,tenant:acme"
    assert engine.records[1:] == [("usr:1", before, after)]


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_work_that_goes_on_can_ask_whether_the_person_still_may() -> None:
    from arbora.security.people import PeopleSlot

    engine, slot = Engine(), PeopleSlot()
    assert asyncio.run(slot.standing("usr:1")) is None
    slot.bind(_people(engine))
    assert asyncio.run(slot.standing("usr:1")).scopes == HELD
    for change in ({"status": "disabled"}, {"kind": "service"}, {"fault": OSError()}):
        slot.bind(_people(changed := Engine()))
        vars(changed).update(change)
        with pytest.raises(PersonRefused):
            asyncio.run(slot.standing("usr:1"))


def test_an_older_token_never_brings_back_a_role() -> None:
    engine = Engine()
    directory = _people(engine)
    older = _claims(iat=900, roles=["staff", "admin"])
    _name(directory, older)
    _name(directory, _claims(iat=950, roles=["staff"]))
    for late in ({}, {"exp": 2_001}):  # the same token, and one issued with it
        assert _name(directory, {**older, **late}).actor_id == "usr:1"
    assert [request["claims"]["roles"] for request in engine.stated] == [
        ["staff", "admin"],
        ["staff"],
    ]


def test_after_a_restart_the_engines_last_sign_in_decides() -> None:
    engine = Engine()
    _name(engine, _claims(iat=950, roles=["staff"]))
    engine.signed_in = 951_500  # the engine's own time of that sign-in
    _name(engine, _claims(iat=900, roles=["staff", "admin"]))
    assert len(engine.stated) == 1
    _name(engine, _claims(iat=960, roles=["staff", "writer"]))
    assert len(engine.stated) == 2


def test_two_tokens_at_once_end_with_the_newest_one() -> None:
    engine = Engine()
    directory = _people(engine)

    async def both() -> None:
        actor = ActorContext(
            actor_id="subject-1",
            actor_type=ActorType.HUMAN,
            roles=(),
            tenant_id="acme",
            authenticated=True,
            used_by=SessionUse.REQUEST,
        )
        newer = _claims(iat=950, roles=["staff"])
        older = _claims(iat=900, roles=["admin"])
        await asyncio.gather(*(directory.name(actor, c) for c in (newer, older)))

    asyncio.run(both())
    assert engine.stated[-1]["claims"]["roles"] == ["staff"]


def test_a_page_role_says_nothing_about_rights_and_a_limit_is_reported_once(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        token_rights, "scope_classes", lambda: {**SCOPES, "webui:admin": "admin"}
    )
    engine = Engine()
    directory = _people(engine)
    caplog.set_level("INFO")
    page = _name(directory, _claims(), "webui:admin")
    assert set(HELD) <= set(page.roles) and "webui:admin" not in page.roles
    _name(directory, _claims(), "webui:admin")
    assert engine.notes == [people.PAGES_ONLY]  # once for the session
    _name(directory, _claims(sid="another"), "webui:admin")
    assert engine.notes == [people.PAGES_ONLY] * 2
    engine.notes.clear()
    assert "limit people" not in caplog.text
    # A misspelled page name is a misspelled right, and a right beside a page name counts.
    assert not set(_name(directory, _claims(), "webui:raeder").roles) & set(HELD)
    beside = _name(directory, _claims(azp="phone"), "webui:admin", "kg:read")
    assert set(beside.roles) & set(HELD) == {"kg:read"}
    assert caplog.text.count("limit people") == 2  # once for each of the two clients
    assert engine.notes == []
    _name(directory, _claims(), "kg:read")
    assert caplog.text.count("limit people") == 2


def test_a_change_that_is_not_recorded_keeps_the_person_out_until_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = Engine()
    directory = _people(engine)
    written = engine.record

    async def broken(*_: Any) -> None:
        raise RuntimeError("AUDIT_WRITER_UNAVAILABLE")

    monkeypatch.setattr(engine, "record", broken)
    for _ in range(2):  # the engine knows the person by the second time
        with pytest.raises(PersonRefused, match="can not be checked"):
            _name(directory, _claims())
    monkeypatch.setattr(engine, "record", written)
    assert _name(directory, _claims()).person_id == "usr:1"
    assert engine.records == [("usr:1", "", "person,tenant:acme")]


@pytest.mark.spec("ARBORA-IDENTITY-R055")
def test_an_unused_token_does_not_bring_a_lost_role_back() -> None:
    engine = Engine()
    directory = _people(engine)
    _name(directory, _claims(iat=800))
    unused = _claims(iat=900, roles=["staff", "admin"])
    engine.cut = Cutoff(tokens=1_000, roles=1_000)
    signed_in = len(engine.stated)
    assert _refusal(directory, unused).code == "TOKEN_SUPERSEDED"
    within_the_skew = _claims(iat=1_010, roles=["staff", "admin"])
    assert _name(directory, within_the_skew).actor_id == "usr:1"
    assert len(engine.stated) == signed_in
    _name(directory, _claims(iat=1_031, roles=["staff"]))
    assert len(engine.stated) == signed_in + 1


@pytest.mark.spec("ARBORA-IDENTITY-R055")
def test_the_door_refuses_a_token_from_before_all_sessions_were_ended() -> None:
    engine = Engine()
    directory = _people(engine)
    engine.cut = Cutoff(tokens=1_000, everywhere=1_000)
    assert _refusal(directory, _claims(iat=900)).code == "TOKEN_SUPERSEDED"
    assert _name(directory, _claims(iat=1_031)).person_id == "usr:1"


@pytest.mark.spec("ARBORA-IDENTITY-R055")
def test_the_end_of_all_sessions_ends_the_work_from_before_and_a_sign_out_none() -> (
    None
):
    engine = Engine()
    directory = _people(engine)
    engine.cut = Cutoff(tokens=1_000, roles=1_000, signed_out=1_000)
    assert not asyncio.run(directory.sessions_ended("usr:1", 900))
    engine.cut = Cutoff(tokens=1_000, everywhere=1_000)
    assert asyncio.run(directory.sessions_ended("usr:1", 900))
    # Nobody can sign in within the skew, so what began in it is from before as well.
    assert asyncio.run(directory.sessions_ended("usr:1", 1_030))
    assert not asyncio.run(directory.sessions_ended("usr:1", 1_031))
    engine.fault = ConnectionError("down")
    with pytest.raises(PersonRefused):
        asyncio.run(directory.sessions_ended("usr:1", 1_031))


@pytest.mark.spec("ARBORA-IDENTITY-R029.5")
def test_only_a_sign_in_after_the_revocation_lets_a_person_start_runs_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revocations = CallerRevocations()
    monkeypatch.setattr(people, "CALLER_REVOCATIONS", revocations)
    monkeypatch.setattr("time.time", lambda: 1_000.0)
    directory = _people(Engine())
    ada = _name(directory, _claims())

    def starts() -> bool:
        lease = RunCredentialLease(3_000, run_deadline=9_000, run_ref="run:1")
        revocations.register(ada, lease)
        return lease.revocation_reason is None

    assert starts()
    revocations.revoke_caller("acme", "usr:1", "stolen")
    assert not starts()
    # The same token, a renewed one of the same sign-in, one within the clocks'
    # difference, and one for acting in the person's name.
    for old in (
        _claims(),
        _claims(iat=1_500, auth_time=900),
        _claims(iat=1_030),
        _claims(iat=1_500, act={"sub": "some-agent"}),
    ):
        _name(directory, old)
        assert not starts()
    _name(directory, _claims(iat=1_500, auth_time=1_400))
    assert starts()


@pytest.mark.spec("ARBORA-IDENTITY-R055")
def test_a_sign_out_ends_the_session_and_the_earlier_tokens() -> None:
    engine = Engine()
    now = [1_000.0]
    directory = _people(engine, lambda: now[0])
    page = _claims(iat=995)
    person, secret = asyncio.run(directory.open_session(page))
    assert asyncio.run(directory.session_holder(secret)) == person == "usr:1"
    agents = _claims(iat=900, act={"sub": "some-agent"})
    asyncio.run(directory.sign_out(secret, page))
    assert asyncio.run(directory.session_holder(secret)) is None
    for before in (page, _claims(iat=900)):
        assert _refusal(directory, before).code == "TOKEN_SUPERSEDED"
        assert _refusal(directory, before).status_code == 401
        assert asyncio.run(directory.superseded(before))
    assert _name(directory, agents).actor_id == "usr:1"
    at_once = _claims(iat=996)  # the provider's clock is four seconds behind
    assert asyncio.run(directory.open_session(at_once))[0] == "usr:1"
    assert not asyncio.run(directory.superseded(at_once))


@pytest.mark.spec("ARBORA-IDENTITY-R055")
def test_an_unreadable_record_refuses() -> None:
    engine: Any = Engine()
    directory = _people(engine)
    _name(directory, _claims())

    async def unreadable(_principal: str) -> Cutoff:
        raise RuntimeError("no answer")

    engine.cutoff = unreadable
    assert _refusal(directory, _claims()).code == "IDENTITY_UNAVAILABLE"


@pytest.mark.spec("ARBORA-IDENTITY-R055")
def test_a_right_taken_during_the_sign_in_stays_taken() -> None:
    engine: Any = Engine()
    directory = _people(engine)
    apply = engine.sign_in

    async def meanwhile(request: Any) -> dict[str, Any]:
        answer = await apply(request)
        engine.cut = Cutoff(tokens=1_000, roles=1_000)
        return answer

    engine.sign_in = meanwhile
    late = _claims(iat=990, roles=["staff", "admin"])
    assert _refusal(directory, late).code == "TOKEN_SUPERSEDED"
    assert "admin" in str(engine.stated[0]) and "admin" not in str(engine.stated[-1])


# spec: ARBORA-IDENTITY-R050
@pytest.mark.spec("ARBORA-IDENTITY-R050")
def test_a_role_that_earlier_opened_shared_data_is_reported_once(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ARBORA_EDITOR_CLAIM", "roles=kg:write")
    _name(_people(Engine()), _claims(roles=["kg:write"]))
    assert "ARBORA_EDITOR_CLAIM" not in caplog.text
    monkeypatch.delenv("ARBORA_EDITOR_CLAIM")
    directory = _people(Engine())
    _name(directory, _claims(roles=["staff"]))
    assert "ARBORA_EDITOR_CLAIM" not in caplog.text
    _name(directory, _claims(sid="one", roles=["kg:write"]))
    _name(directory, _claims(sid="two", roles=["kg:write"]))
    assert caplog.text.count("ARBORA_EDITOR_CLAIM") == 1
