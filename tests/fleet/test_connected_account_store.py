"""A person's account at a provider: sign-in, use, renewal and end (ARBORA-IDENTITY-R059.4, R059.7)."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import pytest

from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import AccountStore, SignInNeeded
from arbora.fleet.connect_machine import ConnectRefused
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
from tests.fleet._account_provider import RESOURCE, Provider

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
    back = dict(parse_qsl(urlsplit(address).query))
    code = "" if "error" in back else back["code"]
    return Answer(state=back["state"], code=code, issuer=back.get("iss"))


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


def test_the_address_carries_pkce_and_no_secret_of_the_sign_in() -> None:
    setup = Setup()
    begun = setup.broker.begin(person(), BACK)
    asked = dict(parse_qsl(urlsplit(begun.address).query))
    assert asked["resource"] == RESOURCE and asked["scope"] == "read"
    assert asked["redirect_uri"] == BACK and asked["state"] == begun.state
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
    code = answer(setup.provider.signs_in(begun.address)).code
    back = Answer(state=begun.state, code=code, issuer=said)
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
    assert setup.broker.take_back(person()) is True
    assert not setup.provider.good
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
    with pytest.raises((ConnectRefused, SignInNeeded)):
        setup.broker.finish(person(), back, begun.cookie)
    with pytest.raises(SignInNeeded):
        setup.token()


def test_an_account_whose_registration_asks_for_less_now_needs_a_new_yes() -> None:
    setup = Setup()
    setup.connect()
    setup.about = setup.about.model_copy(update={"scopes": ()})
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
