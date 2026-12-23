"""From when on a person's tokens count (ARBORA-IDENTITY-R055)."""

from __future__ import annotations

import pytest

from arbora.security.token_age import ALWAYS, Cutoff

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R055")


def test_without_a_record_every_token_counts() -> None:
    assert not ALWAYS.refuses({"iat": 1}) and not ALWAYS.refuses({})
    assert ALWAYS.lets_set_roles({"iat": 1})


@pytest.mark.parametrize(
    ("issued", "refused"), [(None, True), (969, True), (970, False), (1_000, False)]
)
def test_older_tokens_are_refused_within_the_clock_difference(
    issued: int | None, refused: bool
) -> None:
    assert Cutoff(tokens=1_000).refuses({"iat": issued}) is refused


def test_the_token_that_signed_out_is_refused_however_young() -> None:
    cutoff = Cutoff(tokens=1_000, signed_out=999)
    assert cutoff.refuses({"iat": 999}) and not cutoff.refuses({"iat": 1_000})


@pytest.mark.parametrize(
    ("claims", "refused"),
    [
        ({"iat": 980}, True),
        ({"iat": 1_020}, True),
        ({"iat": 1_031}, False),
        # Renewed with the sign-in from before: its own time is late, the sign-in is not.
        ({"iat": 5_000, "auth_time": 900}, True),
        ({"iat": 5_000, "auth_time": 1_031}, False),
        ({"iat": 980, "auth_time": 5_000}, True),
        ({"iat": 1_031, "auth_time": "900"}, False),
    ],
)
def test_the_end_of_all_sessions_ends_young_and_renewed_tokens_too(
    claims: dict[str, object], refused: bool
) -> None:
    assert Cutoff(tokens=1_000, everywhere=1_000).refuses(claims) is refused


def test_a_sign_out_lets_other_devices_renew() -> None:
    assert not Cutoff(tokens=1_000).refuses({"iat": 1_001, "auth_time": 900})


def test_only_a_surely_later_token_sets_roles() -> None:
    cutoff = Cutoff(roles=1_000)
    assert not cutoff.lets_set_roles({"iat": 1_030})
    assert cutoff.lets_set_roles({"iat": 1_031})


def test_a_time_never_moves_back() -> None:
    held = Cutoff(tokens=5, roles=9)
    assert held.with_later(Cutoff(tokens=7, roles=2)) == Cutoff(tokens=7, roles=9)
