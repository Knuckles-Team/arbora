"""A person's account at a provider: sign-in, use, renewal and end (ARBORA-IDENTITY-R059.4, R059.7)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qsl, urlsplit

import pytest

from arbora.api.domain.fleet.account_contract import Ended
from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import AccountStore, SignInNeeded, account_key
from arbora.fleet.connect_machine import ConnectRefused, way_of
from arbora.fleet.remote_oauth_broker import Answer, RemoteOAuthBroker
from arbora.fleet.remote_oauth_tokens import (
    OAuthDiscoveryError,
    OAuthProviderError,
    ProviderDescriptor,
    ProviderRefused,
    ProviderUnanswered,
)
from arbora.security.secrets import SecretsClient
from tests._support import FakeSecretsBackend
from tests.fleet._account_provider import ISSUER, RESOURCE, Provider, back_from

pytestmark = [
    pytest.mark.spec("ARBORA-IDENTITY-R059.4"),
    pytest.mark.spec("ARBORA-IDENTITY-R059.7"),
]

BACK = "https://arbora.example/auth/connect/callback"


def person(name: str = "usr:1", tenant: str = "t1") -> Any:
    return SimpleNamespace(actor_id=name, tenant_id=tenant, authenticated=True)


class Setup:
    """One server, its provider and the two brokers of two processes with one store."""

    def __init__(self, **more: Any) -> None:
        self.provider = Provider()
        self.now = 1_000.0
        self.kept = SecretsClient(backend=FakeSecretsBackend())
        about = {
            "provider_id": "notes",
            "resource_url": RESOURCE,
            "dynamic_client_registration": True,
            "scopes": ("read",),
        }
        self.about = ProviderDescriptor(**{**about, **more})
        self.broker, self.other = self._broker(), self._broker()

    def _broker(self) -> RemoteOAuthBroker:
        accounts = AccountStore(self.kept, clock=lambda: self.now, sleep=self._wait)
        return RemoteOAuthBroker(
            "notes",
            self.about,
            self.kept,
            self.provider.client,
            clock=lambda: self.now,
            accounts=accounts,
        )

    @staticmethod
    def _wait(_seconds: float) -> None:
        threading.Event().wait(0.005)

    def connect(self, who: Any = None, **said: Any) -> str:
        """The whole way in one browser; the state that was used."""
        begun = self.broker.begin(who or person(), BACK)
        back = answer(self.provider.signs_in(begun.address, **said))
        self.broker.finish(who or person(), back, begun.cookie)
        return begun.state

    def token(self, broker: Any = None, **more: Any) -> str:
        headers, _ = (broker or self.broker).grant(person(), RESOURCE, **more)
        return headers["Authorization"].removeprefix("Bearer ")

    def revision(self) -> str:
        return self.broker.grant(person(), RESOURCE)[1].grant_revision


def answer(address: str) -> Answer:
    back = back_from(address)
    code = "" if "error" in back else back["code"]
    return Answer(back["state"], code, back.get("iss"), back["way"])


def test_the_whole_way_ends_with_a_token_for_this_person_and_server_only() -> None:
    setup = Setup()
    with pytest.raises(SignInNeeded):
        setup.token()
    setup.connect()
    assert setup.token() in setup.provider.good
    assert setup.token(setup.other) in setup.provider.good
    assert setup.broker.standing(person()) is AccountState.CONNECTED
    for stranger in (person("usr:2"), person(tenant="t2")):
        with pytest.raises(SignInNeeded):
            setup.broker.grant(stranger, RESOURCE)
    with pytest.raises(OAuthProviderError):
        setup.broker.grant(person(), "https://notes.example/other")


@pytest.mark.spec("ARBORA-IDENTITY-R059.1")
@pytest.mark.parametrize("answer_ends", ["", "/"])
@pytest.mark.parametrize("metadata_ends", ["", "/"])
@pytest.mark.parametrize("list_ends", ["", "/"])
@pytest.mark.parametrize("registered", [None, ISSUER, f"{ISSUER}/"])
def test_a_provider_with_a_slash_at_its_end_works_the_whole_way(
    registered: str | None, list_ends: str, metadata_ends: str, answer_ends: str
) -> None:
    setup = Setup(authorization_server_url=registered)
    ends = {"list": list_ends, "metadata": metadata_ends, "answer": answer_ends}
    setup.provider.ends = ends
    setup.connect()
    setup.now += 3_600
    # The list is written in another way by now, and still names the same provider.
    ends["list"] = {"": "/", "/": ""}[list_ends]
    assert setup.token() in setup.provider.good
    assert setup.provider.renewals() == 1
    assert setup.broker.take_back(person()) == Ended(True, True)
    assert not setup.provider.good


def test_the_address_carries_pkce_and_no_secret_of_the_sign_in() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    asked = dict(parse_qsl(urlsplit(begun.address).query))
    assert asked["resource"] == RESOURCE and asked["scope"] == "read"
    assert (
        asked["redirect_uri"] == f"{BACK}/{way_of(ISSUER)}"
        and asked["state"] == begun.state
    )
    assert begun.cookie not in begun.address
    stored = "".join(setup.kept.look(key) or "" for key in setup.kept.list_keys())
    assert begun.state not in stored and begun.cookie not in stored


@pytest.mark.parametrize(
    ("who", "cookie"),
    [
        (person(), "another-browser"),
        (person("usr:2"), None),
        (person(tenant="t2"), None),
    ],
    ids=["another browser", "another person", "another tenant"],
)
def test_only_who_began_can_end_it_and_nobody_else_can_spoil_it(
    who: Any, cookie: str | None
) -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        setup.broker.finish(who, back, cookie or begun.cookie)
    setup.broker.finish(person(), back, begun.cookie)
    assert setup.token() in setup.provider.good


def test_an_answer_counts_once() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    setup.broker.finish(person(), back, begun.cookie)
    asked = len(setup.provider.asked)
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        setup.broker.finish(person(), back, begun.cookie)
    assert len(setup.provider.asked) == asked


def test_the_state_has_to_fit_also_in_the_right_browser() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        setup.broker.finish(person(), replace(back, state="another"), begun.cookie)
    setup.broker.finish(person(), back, begun.cookie)
    assert setup.token() in setup.provider.good


def test_of_two_answers_at_once_only_one_sends_the_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    look, first = setup.kept.look, [True]

    def slow(key: str) -> str | None:
        """What was read is old by the time it is used."""
        held = look(key)
        if first and "sign-in" in key:
            first.clear()
            setup.other.finish(person(), back, begun.cookie)
        return held

    monkeypatch.setattr(setup.kept, "look", slow)
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        setup.broker.finish(person(), back, begun.cookie)
    [sent] = setup.provider.forms_at("/token")
    assert sent["code"] == back.code


def test_two_people_connect_at_the_same_time() -> None:
    setup = Setup()
    people = [person("usr:1"), person("usr:2")]
    begun = [setup.broker.begin(who, BACK) for who in people]
    for who, one in zip(people, begun, strict=True):
        back = answer(setup.provider.signs_in(one.address, who=who.actor_id))
        setup.broker.finish(who, back, one.cookie)
    tokens = {str(setup.broker.grant(who, RESOURCE)[0]) for who in people}
    assert len(tokens) == 2


def test_a_newer_sign_in_survives_the_end_of_the_older_one() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    newer: list[Any] = []
    setup.provider.meanwhile["/token"] = lambda: newer.append(
        setup.other.begin(person(), BACK)
    )
    setup.broker.finish(person(), back, begun.cookie)
    back = answer(setup.provider.signs_in(newer[0].address))
    setup.broker.finish(person(), back, newer[0].cookie)


@pytest.mark.parametrize("renews", [False, True])
def test_only_the_login_server_of_the_start_gets_the_code_and_the_refresh_token(
    renews: bool,
) -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    if not renews:
        setup.provider.listed_first = "https://other.example"
    setup.broker.finish(person(), back, begun.cookie)
    setup.provider.listed_first = "https://other.example"
    setup.now += 3_600
    assert setup.token() in setup.provider.good


def test_each_server_of_one_provider_has_its_own_account() -> None:
    who = ("t1", "usr:1", "notes")
    assert account_key(*who, RESOURCE) != account_key(*who, "https://b.example/mcp")


def test_a_sign_in_that_took_too_long_connects_nothing() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    setup.now += 300
    with pytest.raises(ConnectRefused, match="INPUT_TIMEOUT"):
        setup.broker.finish(person(), back, begun.cookie)
    with pytest.raises(SignInNeeded):
        setup.token()


def test_a_person_who_says_no_connects_nothing() -> None:
    setup = Setup()
    with pytest.raises(ConnectRefused, match="INTERACTION_REQUIRED"):
        setup.connect(declines=True)
    assert setup.broker.standing(person()) is AccountState.ABSENT


@pytest.mark.parametrize(
    ("promised", "said", "taken"),
    [
        (True, "https://evil.example", False),
        (True, None, False),
        (False, "https://evil.example", False),
        (False, None, True),
    ],
)
def test_the_issuer_of_the_answer_is_compared_and_demanded_when_promised(
    promised: bool, said: str | None, taken: bool
) -> None:
    setup = Setup()
    setup.provider.names_itself = promised
    begun = setup.broker.begin(person(), BACK)
    back = replace(answer(setup.provider.signs_in(begun.address)), issuer=said)
    if taken:
        setup.broker.finish(person(), back, begun.cookie)
        assert setup.token() in setup.provider.good
        return
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        setup.broker.finish(person(), back, begun.cookie)
    assert "/token" not in dict(setup.provider.asked)


def test_a_provider_that_gives_more_than_was_asked_is_refused() -> None:
    setup = Setup()
    setup.provider.grants = "read admin"
    with pytest.raises(ProviderRefused):
        setup.connect()
    assert setup.broker.standing(person()) is AccountState.ABSENT


def test_a_client_is_registered_once_for_each_way_back() -> None:
    setup = Setup()
    setup.connect()
    setup.connect()
    assert len(setup.provider.clients) == 1
    setup.broker.begin(person(), "http://127.0.0.1:1/auth/connect/callback")
    assert len(setup.provider.clients) == 2


def test_a_server_whose_registration_is_off_connects_nobody_and_gives_no_token() -> (
    None
):
    setup = Setup(enabled=False)
    with pytest.raises(OAuthProviderError):
        setup.broker.begin(person(), BACK)
    with pytest.raises(OAuthProviderError):
        setup.token()


def test_a_provider_that_answers_for_another_issuer_is_not_used() -> None:
    setup = Setup()
    setup.provider.issuer = "https://login.example/other"
    setup.about = setup.about.model_copy(
        update={"authorization_server_url": "https://login.example"}
    )
    with pytest.raises(OAuthDiscoveryError):
        setup._broker().begin(person(), BACK)


# -- Renewal ---------------------------------------------------------------------


def test_a_token_is_renewed_shortly_before_its_end_and_the_new_refresh_token_is_kept() -> (
    None
):
    setup = Setup()
    setup.connect()
    first = setup.token()
    setup.now += 3_500
    assert setup.token() == first and setup.provider.renewals() == 0
    for _again in range(3):
        setup.now += 3_600
        assert setup.token() in setup.provider.good
    assert setup.provider.renewals() == 3


def test_a_token_is_renewed_a_minute_before_it_ends() -> None:
    setup = Setup()
    setup.connect()
    first = setup.token()
    setup.now += 3_545
    assert setup.token() != first and setup.provider.renewals() == 1


def test_a_renewal_without_a_new_refresh_token_keeps_the_old_one() -> None:
    setup = Setup()
    setup.connect()
    key = setup.broker.key_for("t1", "usr:1")
    before = setup.broker.accounts.read(key).refresh_token
    setup.provider.gives_refresh = False
    setup.now += 3_600
    setup.token()
    assert before and setup.broker.accounts.read(key).refresh_token == before


def test_whoever_finds_a_renewal_on_its_way_waits_for_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    waited: list[float] = []

    def meanwhile() -> None:
        """Another process asks while this renewal is at the provider."""
        monkeypatch.setattr(setup.other.accounts, "_sleep", stop)
        with pytest.raises(InterruptedError):
            setup.token(setup.other)

    def stop(seconds: float) -> None:
        waited.append(seconds)
        raise InterruptedError

    setup.provider.meanwhile["/token"] = meanwhile
    assert setup.token() in setup.provider.good
    assert waited and setup.provider.renewals() == 1


def test_who_loses_the_claim_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    write, first = setup.kept.compare_and_set, [True]

    def late(*given: Any, **more: Any) -> bool:
        if first:
            first.clear()
            setup.token(setup.other)
        return bool(write(*given, **more))

    monkeypatch.setattr(setup.kept, "compare_and_set", late)
    assert setup.token() in setup.provider.good
    assert setup.provider.renewals() == 1


def test_a_renewed_token_whose_write_seemed_to_fail_is_not_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    write, calls = setup.kept.compare_and_set, iter(range(9))

    def lost(*given: Any, **more: Any) -> bool:
        done = bool(write(*given, **more))
        if next(calls) == 1:  # the first one claims the renewal
            raise ConnectionError("the answer of the store is lost")
        return done

    monkeypatch.setattr(setup.kept, "compare_and_set", lost)
    assert setup.token() in setup.provider.good
    assert setup.provider.renewals() == 1


def test_a_token_that_the_server_refused_is_renewed_once() -> None:
    setup = Setup()
    setup.connect()
    refused = setup.revision()
    renewed = setup.token(refused_revision=refused)
    assert renewed in setup.provider.good
    # Somebody else who held the same old token gets the new one that is there already.
    assert setup.token(refused_revision=refused) == renewed
    assert setup.provider.renewals() == 1


def test_calls_at_once_in_two_processes_renew_once() -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    with ThreadPoolExecutor(12) as pool:
        both = [setup.broker, setup.other] * 6
        tokens = set(pool.map(setup.token, both))
    assert tokens == setup.provider.good and setup.provider.renewals() == 1


def test_a_refused_renewal_asks_the_person_and_the_provider_only_once() -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    setup.provider.refuses_renewal = True
    for _again in range(3):
        with pytest.raises(SignInNeeded, match="sign-in to notes needed"):
            setup.token()
    assert setup.provider.renewals() == 1
    assert setup.broker.standing(person()) is AccountState.SIGN_IN_NEEDED
    setup.provider.refuses_renewal = False
    setup.connect()
    assert setup.token() in setup.provider.good


@pytest.mark.parametrize("fault", [0, 500, 503, 400, 200])
def test_a_provider_that_does_not_answer_ends_no_account(fault: int) -> None:
    """A bare 400 of a proxy names no error of the sign-in, so it is no refusal."""
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    setup.provider.token_fault = fault
    with pytest.raises(ProviderUnanswered):
        setup.token()
    assert setup.broker.standing(person()) is AccountState.CONNECTED
    setup.provider.token_fault = None
    assert setup.token() in setup.provider.good


@pytest.mark.parametrize(
    ("status", "said"),
    [
        (400, {"error": "temporarily_unavailable"}),
        (400, {"error": "slow_down"}),
        (500, {"error": "invalid_grant"}),
        (400, {"error": {"code": "invalid_grant"}}),
        (200, {"access_token": "new", "padding": "x" * 2_000_000}),
    ],
    ids=["busy", "slower", "broken", "another form", "endless"],
)
def test_what_is_no_clear_refusal_ends_no_account(
    status: int, said: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    with monkeypatch.context() as patch:
        patch.setattr(setup.provider, "_token", lambda _form: (status, said))
        with pytest.raises(ProviderUnanswered):
            setup.token()
    assert setup.token() in setup.provider.good


def test_a_login_server_that_the_resource_does_not_name_is_not_used() -> None:
    setup = Setup(authorization_server_url="https://other.example")
    with pytest.raises(OAuthDiscoveryError, match="not among"):
        setup.broker.begin(person(), BACK)


def test_a_token_that_is_still_good_is_used_while_the_provider_is_silent() -> None:
    setup = Setup()
    setup.connect()
    first = setup.token()
    setup.now += 3_550
    setup.provider.token_fault = 503
    assert setup.token() == first


def test_without_a_refresh_token_the_end_asks_the_person() -> None:
    setup = Setup()
    setup.provider.gives_refresh = False
    setup.connect()
    setup.now += 3_550
    assert setup.token() in setup.provider.good
    setup.now += 100
    with pytest.raises(SignInNeeded):
        setup.token()


def test_who_died_during_a_renewal_holds_up_nobody_for_long() -> None:
    setup = Setup()
    setup.connect()
    key = setup.broker.key_for("t1", "usr:1")
    text = (setup.kept.look(key) or "").replace('"connected"', '"renewing"')
    setup.kept.set(key, text)
    setup.now += 3_600
    assert setup.token() in setup.provider.good


# -- The end ------------------------------------------------------------------------


def test_taking_the_account_back_deletes_the_token_here_and_at_the_provider() -> None:
    setup = Setup()
    setup.connect()
    token = setup.token()
    assert setup.broker.take_back(person()) == Ended(True, True)
    assert not setup.provider.good
    first, second = setup.provider.forms_at("/revoke")
    assert (first["token"][:8], second["token"]) == ("refresh-", token)
    stored = "".join(setup.kept.look(key) or "" for key in setup.kept.list_keys())
    assert token not in stored and "refresh-" not in stored
    with pytest.raises(SignInNeeded):
        setup.token()


def test_a_sign_in_that_began_before_the_account_was_taken_back_connects_nothing() -> (
    None
):
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    setup.now += 1
    setup.other.take_back(person())
    asked = len(setup.provider.asked)
    with pytest.raises(ConnectRefused, match="STATE_MISMATCH"):
        setup.broker.finish(person(), back, begun.cookie)
    assert len(setup.provider.asked) == asked, "the code goes nowhere"
    with pytest.raises(SignInNeeded):
        setup.token()


def test_an_account_that_is_taken_back_during_the_sign_in_stays_away() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    setup.now += 1
    setup.provider.meanwhile["/token"] = lambda: setup.other.take_back(person())
    with pytest.raises(SignInNeeded):
        setup.broker.finish(person(), back, begun.cookie)
    assert setup.broker.standing(person()) is AccountState.DISCONNECTED


def test_one_token_that_the_provider_keeps_is_not_told_as_taken_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.connect()
    says: Iterator[tuple[int, dict[str, Any]]] = iter([(200, {}), (503, {})])
    monkeypatch.setattr(setup.provider, "_revoke", lambda _form: next(says))
    assert setup.broker.take_back(person()) == Ended(False, True)


def test_the_record_with_the_tokens_is_deleted_and_not_only_written_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A secret store keeps former versions of a record that is only written over."""
    setup = Setup()
    setup.connect()
    delete = Mock(side_effect=setup.kept.delete)
    monkeypatch.setattr(setup.kept, "delete", delete)
    setup.broker.take_back(person())
    delete.assert_called_with(setup.broker.key_for("t1", "usr:1"))


def test_an_account_whose_registration_asks_for_less_now_needs_a_new_yes() -> None:
    setup = Setup(scopes=("read", "write"))
    setup.connect()
    setup.about = setup.about.model_copy(update={"scopes": ("read",)})
    with pytest.raises(SignInNeeded):
        setup.token(setup._broker())


def test_no_code_state_or_token_is_in_a_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    setup = Setup()
    state = setup.connect()
    setup.now += 3_600
    token = setup.token()
    setup.broker.take_back(person())
    names = [state, token, "code-", "refresh-", "usr:1"]
    assert caplog.text and not [name for name in names if name in caplog.text]
