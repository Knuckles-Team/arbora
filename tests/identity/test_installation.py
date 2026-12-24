"""``arbora-identity setup`` over a recorded store, and the start checks (ARBORA-IDENTITY-R056)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.identity import cli, own_keys, sign_in_checks
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.installation import (
    ROLE_GRANTS,
    SetupPlan,
    configured_plan,
    role_mark,
    role_scopes,
    set_up,
    tenant_role,
)
from arbora.identity.own_keys import KeyFiles, make_own_keys
from arbora.identity.sign_in_checks import SignInMisconfigured

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R056")
ISSUER = "https://idp.example"
ADMIN = {"administrator": ("roles", "arbora-admin")}


@pytest.fixture(autouse=True)
def _own_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(own_keys, "_marker", lambda: tmp_path / "keys-made.json")


class Store:
    """The engine's identity store, as far as the setup uses it."""

    def __init__(self) -> None:
        self.config: dict[str, Any] | None = None
        self.roles: dict[str, dict[str, Any]] = {}
        self.idps: dict[str, dict[str, Any]] = {}
        self.groups: dict[str, dict[str, Any]] = {}
        self.links: dict[tuple[str, str], str] = {}
        self.writes: list[str] = []

    async def identity(
        self,
        _client: Any,
        _claims: Any,
        family: str,
        op: str,
        request: Any = None,
        *,
        expect: str,
    ) -> Any:
        assert expect
        answer = getattr(self, f"{family}_{op}")(request)
        if op not in {"get", "list", "list_roles", "list_groups"}:
            self.writes.append(f"{family}.{op}")
        return answer

    def config_get(self, _request: Any) -> Any:
        if self.config is None:
            raise IdentityRefused("IDENTITY_NOT_INITIALIZED")
        return dict(self.config)

    def config_initialize(self, request: Any) -> Any:
        assert len(request["admin_password"]) >= 48
        self.config = {"mode": request["mode"], "epoch": 1}
        return {"principal_id": cli.BOOTSTRAP_PRINCIPAL}

    def config_transition(self, request: Any) -> Any:
        assert self.config is not None
        linked = {self.links[k] for k in self.links if self.idps[k[0]]["enabled"]}
        if cli.BOOTSTRAP_PRINCIPAL not in linked:
            raise IdentityRefused("IDENTITY_PRECONDITION_FAILED")
        self.config.update(
            mode=request["to"], epoch=2, local_fallback=request["local_fallback"]
        )
        return dict(self.config)

    def access_list_roles(self, _request: Any) -> Any:
        return list(self.roles.values())

    def access_upsert_role(self, request: Any) -> None:
        self.roles[request["role_id"]] = dict(request)

    def access_change_user_role(self, request: Any) -> None:
        assert request["role_id"].startswith("tenant:")
        self.roles[request["role_id"]] = {"role_id": request["role_id"]}

    def access_list_groups(self, _request: Any) -> Any:
        return list(self.groups.values())

    def access_upsert_group(self, request: Any) -> None:
        assert set(request["roles"]) <= set(self.roles)
        self.groups[request["group_id"]] = dict(request)

    def idp_list(self, _request: Any) -> Any:
        return list(self.idps.values())

    def idp_upsert(self, request: Any) -> None:
        for rule in request["rules"]:
            kind, _, name = rule["target"].partition(":")
            assert name in {"role": self.roles, "group": self.groups}[kind], rule
            privileged = name in {"administrator", "action-approvers"}
            assert rule["privileged"] is privileged
        self.idps[request["idp_id"]] = dict(request)

    def idp_remove(self, request: Any) -> None:
        del self.idps[request["id"]]
        self.links = {k: v for k, v in self.links.items() if k[0] != request["id"]}

    def idp_link(self, request: Any) -> None:
        self.links[request["idp_id"], request["subject"]] = request["principal_id"]

    def idp_unlink(self, request: Any) -> None:
        del self.links[request["idp_id"], request["subject"]]

    def user_list(self, _request: Any) -> Any:
        return []


SCOPES = role_scopes(get_registry())


def _plan(issuer: str = ISSUER, **mapped: tuple[str, str]) -> SetupPlan:
    return SetupPlan("primary-oidc", issuer, "acme", mapped or ADMIN, SCOPES)


def _run(store: Store, tmp_path: Path, plan: SetupPlan, **more: Any) -> dict[str, Any]:
    keys = KeyFiles(tmp_path / "ring")
    make_own_keys(store=keys)
    env = cli.Environment(admin=store, client=None, claims={}, keys=lambda: keys)
    return asyncio.run(set_up(env, plan, **more))


def test_a_new_store_is_set_up_and_a_second_run_changes_nothing(tmp_path: Path) -> None:
    store = Store()
    done = _run(store, tmp_path, _plan())
    assert (done["claimed"], done["provider"], done["opened"]) == (
        True,
        "registered",
        True,
    )
    assert store.config is not None and store.config["mode"] == "external"
    # No password of the store signs anybody in beside the provider.
    assert store.config["local_fallback"] == "off"
    assert set(store.roles) == {"person", "administrator", "tenant:acme"}
    # Whoever administers sees the whole tenant's work items with their outcome. Nobody
    # writes to the graph that holds them, and no role opens anything else.
    assert store.roles["person"]["graph_grants"] == []
    assert store.roles["administrator"]["graph_grants"] == [
        {"resource": {"Graph": "__control__"}, "action": action, "effect": "Allow"}
        for action in ("Admin", "Read")
    ]
    assert set(ROLE_GRANTS) == {"administrator"}
    # The emergency account is linked to nobody of the provider afterwards.
    assert store.links == {}
    before = list(store.writes)
    again = _run(store, tmp_path, _plan())
    assert (again["claimed"], again["provider"], again["opened"]) == (
        False,
        "present",
        False,
    )
    assert store.writes == before


def test_everybody_of_the_issuer_gets_the_same_ordinary_role() -> None:
    by_target = {rule["target"]: rule for rule in _plan().rules()}
    everybody = by_target["role:person"]
    assert (everybody["claim_path"], everybody["match_kind"], everybody["value"]) == (
        "iss",
        "equals",
        ISSUER,
    )
    person = set(SCOPES["person"])
    assert {"work:write", "work:submit", "kv:write", "kg:read"} <= person
    assert not {"kg:write", "kv:shared:write", "kg:admin", "approvals:decide"} & person
    assert "approvals:decide" not in SCOPES["administrator"]


def test_the_ordinary_roles_hold_only_ordinary_rights() -> None:
    from arbora.security.scope_registry import scope_classes

    classes = scope_classes()
    for role in ("person", "editor"):
        assert {classes[scope] for scope in SCOPES[role]} <= {"user", "domain"}
    assert not {classes[scope] for scope in SCOPES["administrator"]} & {
        "approver",
        "service-only",
    }


def test_who_administers_also_approves_unless_two_settings_separate_them(
    settings: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings.setenv("ARBORA_ADMIN_CLAIM", "groups=it")
    plan = configured_plan(_config(), "acme", get_registry())
    assert plan.mapped["approver"] == plan.mapped["administrator"] == ("groups", "it")
    store = Store()
    _run(store, tmp_path, plan)
    rule = next(r for r in plan.rules() if r["target"] == "group:action-approvers")
    assert (rule["value"], rule["privileged"]) == ("it", True)
    held = store.groups["action-approvers"]["roles"]
    assert set(held) == {"operator", "action-approvers"}

    settings.setenv("ARBORA_APPROVER_CLAIM", "groups=board")
    assert configured_plan(_config(), "acme", get_registry()).mapped["approver"] == (
        "groups",
        "board",
    )


def test_a_tenant_that_is_no_identifier_has_the_role_name_of_the_engine() -> None:
    import hashlib

    assert tenant_role("acme") == "tenant:acme"
    for tenant in ("Acme", "x" * 256):
        digest = hashlib.sha256(tenant.encode()).hexdigest()
        assert tenant_role(tenant) == f"tenant-sha256:{digest}"


def test_a_store_without_an_administrator_rule_is_not_opened(tmp_path: Path) -> None:
    store = Store()
    with pytest.raises(cli.CommandRefused) as refused:
        _run(store, tmp_path, _plan(editor=("groups", "data")))
    assert refused.value.code == "SETUP_NO_ADMINISTRATOR"
    assert "ARBORA_ADMIN_CLAIM" in refused.value.detail
    assert store.config is not None and store.config["mode"] == "local"
    assert not store.idps, "nothing that the corrected setting would differ from"
    # The next run with the setting completes it, and there is no change to confirm.
    assert _run(store, tmp_path, _plan())["opened"] is True


def test_changed_settings_are_named_and_applied_only_when_asked(tmp_path: Path) -> None:
    store = Store()
    _run(store, tmp_path, _plan())
    store.links["primary-oidc", "ada"] = "usr:1"
    changed = _plan(administrator=("groups", "chiefs"))
    before = json.dumps(store.idps)
    with pytest.raises(cli.CommandRefused) as refused:
        _run(store, tmp_path, changed)
    assert (refused.value.code, refused.value.detail) == (
        "SETUP_PROVIDER_DIFFERS",
        "rules",
    )
    assert json.dumps(store.idps) == before
    assert _run(store, tmp_path, changed, accept_change=True)["provider"] == "changed"
    assert store.links == {("primary-oidc", "ada"): "usr:1"}


def test_another_issuer_starts_without_the_links_of_the_first(tmp_path: Path) -> None:
    store = Store()
    _run(store, tmp_path, _plan())
    store.links["primary-oidc", "ada"] = "usr:1"
    _run(store, tmp_path, _plan("https://new.example"), accept_change=True)
    assert store.links == {}


@pytest.mark.parametrize("issuer", [ISSUER, "https://new.example"])
def test_a_provider_with_another_name_is_asked_about(
    tmp_path: Path, issuer: str
) -> None:
    """An equal subject is linked by the name of the provider, so it is a new person."""
    store = Store()
    _run(store, tmp_path, _plan())
    store.links["primary-oidc", "ada"] = "usr:1"
    renamed = replace(_plan(issuer), idp_id="second")
    with pytest.raises(cli.CommandRefused) as refused:
        _run(store, tmp_path, renamed)
    assert refused.value.code == "SETUP_PROVIDER_DIFFERS"
    assert "idp_id" in refused.value.detail and "second" not in store.idps
    assert _run(store, tmp_path, renamed, accept_change=True)["provider"] == "changed"
    # Nobody of the new provider has the link of an earlier person.
    assert store.links == {("primary-oidc", "ada"): "usr:1"}
    assert set(store.idps) == {"primary-oidc", "second"}


def test_a_role_with_other_rights_is_never_overwritten(tmp_path: Path) -> None:
    store = Store()
    store.roles["person"] = {"role_id": "person", "scopes": ["kg:read"]}
    with pytest.raises(cli.CommandRefused) as refused:
        _run(store, tmp_path, _plan())
    assert refused.value.code == "SETUP_ROLE_DIFFERS"
    assert store.roles["person"]["scopes"] == ["kg:read"] and store.idps == {}


# -- before arbora serves ---------------------------------------------------------------


def _config(issuer: str = ISSUER) -> Any:
    return SimpleNamespace(auth_idp_id="primary-oidc", auth_jwt_issuer=issuer)


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (
        "ARBORA_REQUIRED_CLAIM",
        "ARBORA_ADMIN_CLAIM",
        "ARBORA_EDITOR_CLAIM",
        "ARBORA_APPROVER_CLAIM",
        "ARBORA_TENANT_RULES",
        "ARBORA_IDENTITY_OIDC_PROVIDERS",
        "ARBORA_IDENTITY_ISSUER",
        "FASTMCP_SERVER_AUTH_JWT_ISSUER",
        "OIDC_ISSUER",
    ):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.mark.parametrize(
    "issuer",
    [
        "https://accounts.google.com",
        "https://gitlab.com",
        "https://www.linkedin.com/oauth",
        "https://www.facebook.com",
        "https://login.microsoftonline.com/common/v2.0",
        "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/v2.0",
    ],
)
def test_a_provider_for_anybody_needs_a_required_claim(
    settings: pytest.MonkeyPatch, issuer: str
) -> None:
    with pytest.raises(SignInMisconfigured, match="ARBORA_REQUIRED_CLAIM"):
        sign_in_checks.check_sign_in_settings(_config(issuer))
    settings.setenv("ARBORA_REQUIRED_CLAIM", f"iss={issuer}")
    with pytest.raises(SignInMisconfigured, match="every token"):
        sign_in_checks.check_sign_in_settings(_config(issuer))
    settings.setenv("ARBORA_REQUIRED_CLAIM", "groups=staff")
    sign_in_checks.check_sign_in_settings(_config(issuer))
    assert "required groups" in sign_in_checks.who_may_enter(_config(issuer))


@pytest.mark.parametrize("of_all", ["scope=openid", "typ=at+jwt", "sid=one"])
def test_a_claim_of_every_token_is_no_required_claim(
    settings: pytest.MonkeyPatch, of_all: str
) -> None:
    settings.setenv("ARBORA_REQUIRED_CLAIM", of_all)
    with pytest.raises(SignInMisconfigured, match="every token"):
        sign_in_checks.check_sign_in_settings(_config("https://accounts.google.com"))


@pytest.mark.parametrize(
    "issuer",
    [
        "https://acme.okta.com/oauth2/default",
        "https://login.microsoftonline.com/11111111-2222-3333-4444-555555555555/v2.0",
        "https://idp.example/realms/acme",
    ],
)
def test_a_provider_of_one_organisation_needs_none(
    settings: pytest.MonkeyPatch, issuer: str
) -> None:
    sign_in_checks.check_sign_in_settings(_config(issuer))
    assert sign_in_checks.who_may_enter(_config(issuer)) == (
        f"Everybody whom {issuer} signs in may enter."
    )


def test_a_second_issuer_stops_the_start(settings: pytest.MonkeyPatch) -> None:
    settings.setenv("FASTMCP_SERVER_AUTH_JWT_ISSUER", f"{ISSUER},https://b.example")
    with pytest.raises(SignInMisconfigured, match="One identity provider"):
        sign_in_checks.check_sign_in_settings(_config())


def _registered(rows: Any) -> None:
    async def providers() -> Any:
        if isinstance(rows, Exception):
            raise rows
        return rows

    asyncio.run(sign_in_checks.check_registered_provider(providers, _config()))


def test_the_start_compares_the_provider_with_the_store(
    settings: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def row(issuer: str, idp_id: str = "primary-oidc") -> dict[str, Any]:
        held = json.dumps({"issuer": issuer})
        return {"idp_id": idp_id, "config_json": held}

    _registered([row(ISSUER)])
    assert caplog.text == ""
    with pytest.raises(SignInMisconfigured, match="different people"):
        _registered([row("https://earlier.example")])
    with pytest.raises(SignInMisconfigured, match="different people"):
        _registered([row("https://earlier.example", "first")])
    with pytest.raises(SignInMisconfigured, match="starts as a new person"):
        _registered([row(ISSUER, "first")])
    # A change that somebody confirmed leaves the earlier provider in the store.
    _registered([row("https://earlier.example", "first"), row(ISSUER)])
    empty: tuple[Any, ...] = ([], IdentityRefused("IDENTITY_NOT_INITIALIZED"))
    for nobody in empty:
        caplog.clear()
        _registered(nobody)
        assert "arbora-identity setup" in caplog.text
    with pytest.raises(IdentityRefused):
        _registered(IdentityRefused("ACCESS_DENIED"))


# -- as a step of the installation -------------------------------------------------------


@pytest.fixture
def own_data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("arbora.core.settings.data_dir", lambda: tmp_path)


def _wait(answers: list[bool], codes: list[Any]) -> tuple[int, int, list[float]]:
    from arbora.identity.setup_wait import until_done

    now, pauses, runs = [0.0], [], [0]

    def run() -> int:
        runs[0] += 1
        code = codes.pop(0) if len(codes) > 1 else codes[0]
        if isinstance(code, Exception):
            raise code
        return code

    def sleep(seconds: float) -> None:
        pauses.append(seconds)
        now[0] += seconds

    done = until_done(
        "http://127.0.0.1:8000/health",
        run,
        answers=lambda _url: answers.pop(0) if len(answers) > 1 else answers[0],
        clock=lambda: now[0],
        sleep=sleep,
    )
    return done, runs[0], pauses


@pytest.mark.usefixtures("own_data")
def test_the_setup_waits_for_arbora_and_repeats_only_while_something_is_away() -> None:
    from arbora.identity.setup_record import read_state
    from arbora.identity.setup_wait import LONGEST_WAIT_S

    assert cli.UNAVAILABLE_EXIT == 3
    # Nothing runs before arbora answers: an earlier run could start an engine itself.
    assert _wait([False, False, True], [0]) == (0, 1, [2.0, 4.0])
    assert _wait([True], [3, RuntimeError("away"), 0])[:2] == (0, 3)
    # A refusal is an answer: it is reported once and not repeated.
    assert _wait([True], [cli.REFUSED_EXIT])[:2] == (cli.REFUSED_EXIT, 1)
    code, runs, pauses = _wait([False], [0])
    assert (code, runs) == (3, 0)
    assert read_state() == {"status": "failed", "reason": "SETUP_TIMED_OUT"}
    assert LONGEST_WAIT_S <= sum(pauses) < LONGEST_WAIT_S + 60 and max(pauses) == 60.0


def test_the_setup_waits_for_no_other_host() -> None:
    from arbora.identity.setup_wait import until_done

    with pytest.raises(ValueError, match="on this host"):
        until_done("http://arbora.example:8000/health", lambda: 0)


@pytest.mark.usefixtures("own_data")
def test_the_report_says_how_the_setup_ended(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from arbora.identity import setup_wait
    from arbora.identity.setup_record import read_state

    assert read_state() == {}
    seen: list[dict[str, str]] = []

    def environment() -> cli.Environment:
        seen.append(read_state())
        return cli.Environment(
            admin=Store(),
            client=None,
            claims={},
            keys=lambda: KeyFiles(tmp_path / "ring"),
            plan=lambda: _plan(editor=("groups", "data")),
        )

    monkeypatch.setattr(setup_wait.httpx, "get", lambda *_a, **_k: _Healthy())
    code = cli.main(["setup", "--wait", "http://localhost:1/health"], environment)
    assert (code, seen) == (cli.REFUSED_EXIT, [{"status": "running"}])
    assert read_state() == {"status": "failed", "reason": "SETUP_NO_ADMINISTRATOR"}
    assert "ARBORA_ADMIN_CLAIM" in capsys.readouterr().out
    # A damaged file is no report, and a free text never reaches one.
    (tmp_path / "identity" / "setup.json").write_text(
        '{"state": "failed", "code": "a b"}'
    )
    assert read_state() == {"status": "failed"}


class _Healthy:
    is_success = True


def test_a_role_says_which_setup_wrote_it(tmp_path: Path) -> None:
    store = Store()
    _run(store, tmp_path, _plan())
    held = store.roles["person"]
    assert held["description"] == role_mark("person", "acme", held["scopes"])
    assert role_mark("person", "acme", held["scopes"][1:]) != held["description"]
    assert role_mark("person", "other", held["scopes"]) != held["description"]
