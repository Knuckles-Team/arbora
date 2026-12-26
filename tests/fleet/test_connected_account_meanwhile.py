"""What two sides do to one account at the same time, and what a store does not do (R059.7)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import Mock

import pytest

from arbora.api.domain.fleet.account_contract import AccountRefused, Ended
from arbora.fleet import account_store
from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import CLAIM_S, RENEWAL_WITHIN_S, SignInNeeded
from arbora.fleet.connected_accounts import _said_to_the_person
from arbora.fleet.remote_oauth_tokens import ProviderUnanswered
from arbora.fleet.time_limit import ProviderTooSlow, within
from arbora.security.secrets import (
    SecretsClient,
    SecretStoreUnanswered,
    VaultBackend,
)
from tests.fleet.test_connected_account_store import BACK, Setup, answer, person
from tests.identity._small_vault import TOKEN, SmallVault, served_vault

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.7")


def _key(setup: Setup) -> str:
    return setup.broker.key_for("t1", "usr:1")


# -- Taken back meanwhile ---------------------------------------------------------


def _before_it_is_kept(
    monkeypatch: pytest.MonkeyPatch, setup: Setup, act: Callable[[], object]
) -> None:
    """Do ``act`` once the provider gave a token, before the store takes it."""
    given = setup.provider._given

    def then(*asked: Any) -> Any:
        said = given(*asked)
        act()
        return said

    monkeypatch.setattr(setup.provider, "_given", then)


def test_a_token_that_comes_after_the_account_was_taken_back_ends_at_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.provider.forgets_one = True
    setup.connect()
    setup.now += 3_600
    ended: list[Ended] = []
    _before_it_is_kept(
        monkeypatch, setup, lambda: ended.append(setup.other.take_back(person()))
    )
    with pytest.raises(SignInNeeded):
        setup.token()
    # A new token was on its way, so nobody could promise that all are gone.
    assert ended == [Ended(provider_told=False, removed=True)]
    assert setup.provider.renewals() == 1
    assert not setup.provider.good and not setup.provider.refresh
    assert setup.broker.standing(person()) is AccountState.DISCONNECTED


def test_a_sign_in_that_is_taken_back_leaves_no_token_at_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.provider.forgets_one = True
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    setup.now += 1
    _before_it_is_kept(monkeypatch, setup, lambda: setup.other.take_back(person()))
    with pytest.raises(AccountRefused) as refused, _said_to_the_person():
        setup.broker.finish(person(), back, begun.cookie)
    assert (refused.value.status, refused.value.code) == (409, "INTERACTION_REQUIRED")
    assert "You ended the connection" in refused.value.sentence
    assert not setup.provider.good and not setup.provider.refresh


def test_a_token_that_is_renewed_just_before_the_end_is_taken_back_as_well(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The renewal ends between the look at the account and its deletion."""
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    look, first = setup.kept.look, [True]

    def slow(key: str) -> str | None:
        held = look(key)
        if first and key == _key(setup):
            first.clear()
            setup.token(setup.other)
        return held

    monkeypatch.setattr(setup.kept, "look", slow)
    assert setup.broker.take_back(person()) == Ended(True, True)
    assert setup.provider.renewals() == 1
    assert not setup.provider.good and not setup.provider.refresh


def test_an_account_that_is_connected_while_the_record_is_deleted_goes_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.connect()
    delete, first = setup.kept.delete, [True]

    def slow(key: str) -> bool:
        done = bool(delete(key))
        if first and key == _key(setup):
            first.clear()
            kept = setup.other.accounts.read(_key(setup))
            assert kept.state is AccountState.ABSENT
            setup.connect()
        return done

    monkeypatch.setattr(setup.kept, "delete", slow)
    ended = setup.broker.take_back(person())
    assert ended.removed
    assert setup.broker.standing(person()) is AccountState.DISCONNECTED
    assert not setup.provider.good and not setup.provider.refresh


# -- What the store does not do ---------------------------------------------------


@pytest.mark.parametrize("act", ["connect", "token", "take_back"])
def test_a_store_that_never_takes_a_write_holds_up_nobody(
    act: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = Setup()
    setup.connect()
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    setup.now += 3_600 * (act == "token")
    write, writes = setup.kept.compare_and_set, Mock()

    def refuses(key: str, *given: Any, **more: Any) -> bool:
        if key != _key(setup):
            return bool(write(key, *given, **more))
        writes()
        return False

    monkeypatch.setattr(setup.kept, "compare_and_set", refuses)
    acts: dict[str, Callable[[], object]] = {
        "connect": lambda: setup.broker.finish(person(), back, begun.cookie),
        "token": setup.token,
        "take_back": lambda: setup.broker.take_back(person()),
    }
    with pytest.raises(SecretStoreUnanswered):
        acts[act]()
    assert 1 < writes.call_count <= account_store._LOOKS


@contextmanager
def _in_a_vault() -> Iterator[tuple[SmallVault, Setup]]:
    vault = SmallVault()
    with served_vault(vault) as address:
        setup = Setup()
        backend = VaultBackend(url=address, token=TOKEN, auth_method="token")
        setup.kept = SecretsClient(backend=backend)
        setup.broker, setup.other = setup._broker(), setup._broker()
        yield vault, setup


@pytest.mark.spec("ARBORA-IDENTITY-R059.4")
def test_a_record_that_was_deleted_by_hand_takes_a_new_account() -> None:
    with _in_a_vault() as (vault, setup):
        setup.connect()
        vault.emptied.add(_key(setup))
        assert setup.broker.standing(person()) is AccountState.ABSENT
        setup.connect()
        assert setup.token() in setup.provider.good
        assert setup.broker.take_back(person()) == Ended(True, True)
        assert len(vault.held[_key(setup)]) == 1, "only the word that it ended"


def test_a_store_that_keeps_the_former_versions_is_told_to_the_person() -> None:
    with _in_a_vault() as (vault, setup):
        setup.connect()
        vault.keeps_former = 403
        assert setup.broker.take_back(person()) == Ended(True, False)
        assert setup.broker.standing(person()) is AccountState.DISCONNECTED
        with pytest.raises(SignInNeeded):
            setup.token()


def test_a_store_that_is_silent_during_the_deletion_is_told_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.connect()
    delete, own = setup.kept.delete, {_key(setup): Mock(side_effect=ConnectionError)}
    monkeypatch.setattr(setup.kept, "delete", lambda key: own.get(key, delete)(key))
    assert setup.broker.take_back(person()) == Ended(True, False)
    assert setup.broker.standing(person()) is AccountState.DISCONNECTED
    assert not setup.provider.good


# -- One renewal at a time ----------------------------------------------------------


def test_a_renewal_ends_well_before_its_claim() -> None:
    """One step of a request may still take ten seconds after the limit."""
    assert RENEWAL_WITHIN_S + 10 < CLAIM_S


def test_a_slow_provider_keeps_the_claim_and_gets_no_second_renewal() -> None:
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    setup.broker._renewal_within_s = 0.05
    go_on, done = threading.Event(), threading.Event()

    def slow() -> None:
        go_on.wait(20)
        done.set()

    # It is slow before the token is asked for.
    setup.provider.meanwhile["/.well-known/oauth-protected-resource/mcp"] = slow
    with pytest.raises(ProviderUnanswered):
        setup.token()
    assert setup.broker.standing(person()) is AccountState.RENEWING
    go_on.set()
    assert done.wait(20)
    # The one who waited too long sends nothing any more; the next one does.
    assert setup.provider.renewals() == 0
    setup.now += CLAIM_S
    assert setup.token(setup.other) in setup.provider.good
    assert setup.provider.renewals() == 1


def test_a_token_that_is_still_good_is_used_while_the_provider_is_slow() -> None:
    setup = Setup()
    setup.connect()
    first = setup.token()
    setup.now += 3_550
    setup.broker._renewal_within_s = 0.05
    go_on = threading.Event()
    path = "/.well-known/oauth-protected-resource/mcp"
    setup.provider.meanwhile[path] = lambda: go_on.wait(20)
    assert setup.token() == first
    go_on.set()


def test_the_work_knows_that_its_time_is_over() -> None:
    go_on, heard = threading.Event(), threading.Event()

    def work(still: Any) -> None:
        still()
        go_on.wait(20)
        with pytest.raises(ProviderTooSlow):
            still()
        heard.set()

    with pytest.raises(ProviderTooSlow):
        within(0.05, work, Mock())
    go_on.set()
    assert heard.wait(20)
    assert within(20, lambda _still: "done", Mock()) == "done"
    with pytest.raises(LookupError):
        within(20, Mock(side_effect=LookupError), Mock())


def _answers_late(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> tuple[threading.Event, threading.Event]:
    """The provider renews at once and its answer hangs; the events let it go and end."""
    setup.broker._renewal_within_s = 0.05
    go_on, done, given = threading.Event(), threading.Event(), setup.provider._given

    def slow(form: Any, who: str) -> Any:
        made = given(form, who)
        go_on.wait(20)
        return made

    monkeypatch.setattr(setup.provider, "_given", slow)
    kept = setup.broker.accounts._kept_or_forgotten

    def settled(*args: Any) -> Any:
        try:
            return kept(*args)
        finally:
            done.set()

    monkeypatch.setattr(setup.broker.accounts, "_kept_or_forgotten", settled)
    return go_on, done


def test_a_token_that_comes_after_the_limit_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The provider has ended the former one with it, so else the person signs in again."""
    setup = Setup()
    setup.connect()
    setup.now += 3_600
    go_on, done = _answers_late(setup, monkeypatch)
    with pytest.raises(ProviderUnanswered):
        setup.token()
    go_on.set()
    assert done.wait(20)
    assert setup.token(setup.other) in setup.provider.good
    assert setup.provider.renewals() == 1


def test_a_token_that_comes_after_the_limit_and_the_end_is_revoked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = Setup()
    setup.provider.forgets_one = True
    setup.connect()
    setup.now += 3_600
    go_on, done = _answers_late(setup, monkeypatch)
    with pytest.raises(ProviderUnanswered):
        setup.token()
    assert not setup.other.take_back(person()).provider_told
    go_on.set()
    assert done.wait(20)
    assert not setup.provider.good and not setup.provider.refresh
    assert setup.broker.standing(person()) is AccountState.DISCONNECTED


# -- What the provider allows ------------------------------------------------------


@pytest.mark.spec("ARBORA-IDENTITY-R059.2")
def test_a_registration_that_names_no_right_keeps_what_the_provider_gives() -> None:
    setup = Setup(scopes=())
    setup.provider.grants = "write read"
    begun = setup.broker.begin(person(), BACK)
    back = answer(setup.provider.signs_in(begun.address))
    assert "scope=" not in begun.address
    assert setup.broker.finish(person(), back, begun.cookie) == ("read", "write")
    assert setup.broker.granted(person()) == ("read", "write")
    assert setup.token() in setup.provider.good
    setup.now += 3_600
    assert setup.token() in setup.provider.good


def test_a_token_that_allows_too_much_is_given_back() -> None:
    setup = Setup()
    setup.provider.grants = "read admin"
    with pytest.raises(RuntimeError):
        setup.connect()
    assert not setup.provider.good and not setup.provider.refresh
