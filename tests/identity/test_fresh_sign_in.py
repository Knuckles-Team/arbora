"""A sign-in counts for one confirmation only, and only when it was made for it."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from typing import Any

import pytest

from arbora.identity.fresh_sign_in import (
    FreshBinding,
    FreshSignIn,
    FreshSignInRefused,
    RequiredMethods,
    check_fresh,
    fresh_from_claims,
    proves_second_factor,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.12.1")

START_S = 1_800_000_000
BINDING = FreshBinding(
    purpose="approve",
    tenant="tenant:one",
    reference="approval:1@4",
    shown_digest="d" * 64,
    person="usr:bea",
    provider="idp",
    subject="sub-bea",
    cookie_sha256="c" * 64,
    started_at_ms=START_S * 1000,
)
NONCE = f"random.{BINDING.digest()}"


def _claims(**changed: Any) -> dict[str, Any]:
    return {"sub": "sub-bea", "nonce": NONCE, "auth_time": START_S + 20, **changed}


def _fresh(
    claims: dict[str, Any],
    *,
    at_s: float = START_S + 30,
    nonce: str = NONCE,
    required: RequiredMethods | None = None,
) -> FreshSignIn:
    now_ms = int(at_s * 1000)
    return fresh_from_claims(
        claims, BINDING, nonce=nonce, now_ms=now_ms, required=required
    )


def test_a_sign_in_for_this_confirmation_counts_and_survives_its_sealing() -> None:
    proof = _fresh(_claims(acr="gold", amr=["pwd", "otp"]))
    assert (proof.acr, proof.amr) == ("gold", ("pwd", "otp"))
    sealed = json.loads(json.dumps(asdict(proof)))
    assert FreshSignIn.unsealed(sealed) == proof
    check_fresh(proof, BINDING, now_ms=(START_S + 60) * 1000)


def test_a_provider_that_does_not_say_how_is_recorded_so() -> None:
    proof = _fresh(_claims())
    assert (proof.acr, proof.amr) == (None, ())


@pytest.mark.parametrize("before_s", [0, 2, 5])
def test_the_tolerance_covers_whole_seconds_and_two_clocks(before_s: int) -> None:
    assert _fresh(_claims(auth_time=START_S - before_s)).auth_time_ms


@pytest.mark.parametrize("before_s", [6, 240])
def test_a_sign_in_from_before_the_start_proves_nothing(before_s: int) -> None:
    with pytest.raises(FreshSignInRefused, match="auth_time_before_start"):
        _fresh(_claims(auth_time=START_S - before_s), at_s=START_S + 1)


@pytest.mark.parametrize("value", [None, True, "1800000020", 1_800_000_020.0, []])
def test_an_auth_time_that_is_no_whole_number_is_missing(value: Any) -> None:
    with pytest.raises(FreshSignInRefused, match="auth_time_missing"):
        _fresh(_claims(auth_time=value))
    absent = _claims()
    del absent["auth_time"]
    with pytest.raises(FreshSignInRefused, match="auth_time_missing"):
        _fresh(absent)


def test_the_future_is_refused_beyond_the_tolerance() -> None:
    assert _fresh(_claims(auth_time=START_S + 35))
    with pytest.raises(FreshSignInRefused, match="auth_time_future"):
        _fresh(_claims(auth_time=START_S + 36))


def test_the_age_is_judged_again_when_the_confirmation_takes_effect() -> None:
    proof = _fresh(_claims())
    check_fresh(proof, BINDING, now_ms=(START_S + 320) * 1000)
    with pytest.raises(FreshSignInRefused, match="auth_time_old"):
        check_fresh(proof, BINDING, now_ms=(START_S + 320) * 1000 + 1)
    with pytest.raises(FreshSignInRefused, match="auth_time_old"):
        _fresh(_claims(), at_s=START_S + 321)


@pytest.mark.parametrize(
    ("claims", "nonce", "reason"),
    [
        (_claims(sub="sub-carl"), NONCE, "other_person"),
        (_claims(sub=None), NONCE, "other_person"),
        (_claims(sub="\ud800"), NONCE, "other_person"),
        (_claims(nonce="\ud800"), NONCE, "changed"),
        (_claims(nonce="other"), NONCE, "changed"),
        (_claims(nonce=None), NONCE, "changed"),
        (_claims(nonce="random." + "0" * 64), "random." + "0" * 64, "changed"),
    ],
)
def test_another_person_or_another_request_is_refused(
    claims: dict[str, Any], nonce: str, reason: str
) -> None:
    with pytest.raises(FreshSignInRefused, match=reason):
        _fresh(claims, nonce=nonce)


@pytest.mark.parametrize(
    ("part", "value", "reason"),
    [
        ("purpose", "call", "wrong_purpose"),
        ("tenant", "tenant:two", "changed"),
        ("reference", "approval:1@5", "changed"),
        ("shown_digest", "e" * 64, "changed"),
        ("person", "usr:carl", "changed"),
        ("provider", "other", "other_person"),
        ("subject", "sub-carl", "other_person"),
        ("cookie_sha256", "f" * 64, "changed"),
        ("started_at_ms", START_S * 1000 + 1, "changed"),
    ],
)
def test_a_proof_counts_for_no_other_confirmation(
    part: str, value: Any, reason: str
) -> None:
    proof = _fresh(_claims())
    other = replace(BINDING, **{part: value})
    assert other.digest() != BINDING.digest()
    with pytest.raises(FreshSignInRefused, match=reason):
        check_fresh(proof, other, now_ms=(START_S + 60) * 1000)


@pytest.mark.parametrize(
    "required",
    [
        RequiredMethods(acr=("gold", "silver"), amr=("otp",)),
        RequiredMethods(acr=("gold",)),
        RequiredMethods(amr=("pwd", "otp")),
    ],
)
def test_the_methods_the_operator_demands_must_be_named(
    required: RequiredMethods,
) -> None:
    assert _fresh(_claims(acr="gold", amr=["pwd", "otp"]), required=required)
    for claims in (_claims(), _claims(acr="bronze", amr=["pwd"])):
        with pytest.raises(FreshSignInRefused, match="strength_missing"):
            _fresh(claims, required=required)


@pytest.mark.parametrize(
    "changed",
    [{"purpose": "other"}, {"person": ""}, {"started_at_ms": True}, {"tenant": None}],
)
def test_a_binding_names_every_part(changed: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        replace(BINDING, **changed)


@pytest.mark.parametrize("name", ["subject", "auth_time_ms", "binding_digest"])
def test_a_sealed_proof_without_a_part_is_refused(name: str) -> None:
    sealed = asdict(_fresh(_claims()))
    for value in (None, True):
        with pytest.raises(FreshSignInRefused, match="changed"):
            FreshSignIn.unsealed({**sealed, name: value})


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
def test_only_a_named_method_proves_a_second_factor() -> None:
    proof = replace(_fresh(_claims()), acr="2", amr=("pwd", "otp"))
    for demanded, proved in (
        (RequiredMethods(), False),
        (RequiredMethods(acr=("2",)), True),
        (RequiredMethods(amr=("otp",)), True),
        (RequiredMethods(acr=("3",)), False),
        (RequiredMethods(acr=("2",), amr=("hwk",)), False),
    ):
        assert proves_second_factor(proof, demanded) is proved
