"""The keys that arbora makes for itself (ARBORA-IDENTITY-R056, ARBORA-IDENTITY-R013.9)."""

from __future__ import annotations

import json
import stat
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet, KeySetSerialization, RSAKey

from arbora.identity import own_keys
from arbora.identity.deployment_settings import own_issuer
from arbora.identity.issuer import ISSUER_KEY_RING_PATH
from arbora.identity.own_keys import (
    OVERLAP_SECONDS,
    SESSION_KEY_PATH,
    KeyFiles,
    OwnKeyUnavailable,
    RotationTooSoon,
    make_own_keys,
    plan_seal_key,
    published_keys,
    replace_stolen_keys,
    rotate_signing_key,
    session_key,
)
from arbora.identity.sign_in_checks import SignInMisconfigured
from arbora.security.bearer import BearerRefusal, BearerRefused, verify_bearer
from tests.identity._bearer_fixture import JWKS, NOW, PROFILE, mint

_PRIVATE = {"d", "p", "q", "dp", "dq", "qi", "oth", "k"}


@pytest.fixture(name="store")
def _store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> KeyFiles:
    monkeypatch.setattr(own_keys, "_marker", lambda: tmp_path / "keys-made.json")
    return KeyFiles(tmp_path / "keys")


class Clock:
    now = 10_000.0

    def __call__(self) -> float:
        return self.now


def _active(store: KeyFiles) -> dict[str, Any]:
    held = store.get(ISSUER_KEY_RING_PATH)
    assert held is not None
    ring: dict[str, Any] = json.loads(held)
    return ring


def _token(key: dict[str, Any]) -> str:
    header = {"alg": "RS256", "kid": key["kid"]}
    return jwt.encode(header, {"sub": "usr:1"}, RSAKey.import_key(key))


def _accepted(token: str, public: dict[str, Any]) -> bool:
    try:
        jwt.decode(
            token,
            KeySet.import_key_set(cast(KeySetSerialization, public)),
            algorithms=["RS256"],
        )
    except (JoseError, ValueError):
        return False
    return True


# spec: ARBORA-IDENTITY-R056
@pytest.mark.spec("ARBORA-IDENTITY-R056")
def test_the_keys_are_made_once_and_closed_to_other_users(store: KeyFiles) -> None:
    made = ["issuer-signing-keys", "web-session-key", "plan-seal-key"]
    assert make_own_keys(store=store) == made
    first = {path: store.get(path) for path in (ISSUER_KEY_RING_PATH, SESSION_KEY_PATH)}
    assert make_own_keys(store=store) == []
    assert first == {path: store.get(path) for path in first}
    for file in store.root.iterdir():
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        file.chmod(0o640)
        with pytest.raises(OwnKeyUnavailable, match="chmod 600"):
            store.get(file.name)


# spec: ARBORA-IDENTITY-R056
@pytest.mark.spec("ARBORA-IDENTITY-R056")
def test_several_instances_get_the_same_keys(store: KeyFiles) -> None:
    seen: list[str] = []
    start = threading.Barrier(4)

    def boot() -> None:
        start.wait()
        make_own_keys(store=KeyFiles(store.root))
        seen.append(session_key(store) + _active(store)["active"]["kid"])

    instances = [threading.Thread(target=boot) for _ in range(4)]
    for instance in instances:
        instance.start()
    for instance in instances:
        instance.join()
    assert len(seen) == 4 and len(set(seen)) == 1


# spec: ARBORA-IDENTITY-R056
@pytest.mark.spec("ARBORA-IDENTITY-R056")
def test_a_lost_key_stops_and_only_the_operator_replaces_it(store: KeyFiles) -> None:
    make_own_keys(store=store)
    (store.root / "web-session-key").unlink()
    with pytest.raises(OwnKeyUnavailable, match="setup --new-keys"):
        make_own_keys(store=store)
    assert not (store.root / "web-session-key").exists()
    kept = _active(store)
    assert make_own_keys(store=store, again=True) == ["web-session-key"]
    assert _active(store) == kept


# spec: ARBORA-IDENTITY-R056
@pytest.mark.spec("ARBORA-IDENTITY-R056")
def test_a_key_that_can_not_be_read_is_not_replaced(
    store: KeyFiles, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_own_keys(store=store)
    kept = _active(store)
    # The vault answers nothing for a key that is not there and for a failed read.
    with monkeypatch.context() as failing:
        failing.setattr(store, "get", lambda _key: None)
        with pytest.raises(OwnKeyUnavailable, match="does not replace it"):
            make_own_keys(store=store, again=True)
    assert _active(store) == kept


# spec: ARBORA-IDENTITY-R013.9
@pytest.mark.spec("ARBORA-IDENTITY-R013.9")
def test_after_a_rotation_the_old_key_signs_nothing_and_ends(store: KeyFiles) -> None:
    make_own_keys(store=store)
    clock, old = Clock(), _active(store)["active"]
    before = _token(old)
    fresh = rotate_signing_key(store, OVERLAP_SECONDS, clock)
    ring = _active(store)
    assert ring["active"]["kid"] == fresh != old["kid"]
    assert not _PRIVATE & set(ring["previous"])

    during = published_keys(store, clock=clock)
    assert _accepted(before, during) and _accepted(_token(ring["active"]), during)
    assert all(not _PRIVATE & set(key) for key in during["keys"])
    with pytest.raises(RotationTooSoon):
        rotate_signing_key(store, OVERLAP_SECONDS, clock)

    clock.now += OVERLAP_SECONDS
    after = published_keys(store, clock=clock)
    assert not _accepted(before, after) and _accepted(_token(ring["active"]), after)


# spec: ARBORA-IDENTITY-R013.9
@pytest.mark.spec("ARBORA-IDENTITY-R013.9")
def test_nothing_made_with_a_stolen_key_is_accepted(store: KeyFiles) -> None:
    make_own_keys(store=store)
    old, cookie_key = _active(store)["active"], session_key(store)
    sealed_with = plan_seal_key(store)
    rotate_signing_key(store, OVERLAP_SECONDS)
    second = _active(store)["active"]
    replace_stolen_keys(store)
    now = published_keys(store)
    assert not _accepted(_token(old), now) and not _accepted(_token(second), now)
    assert _accepted(_token(_active(store)["active"]), now)
    assert session_key(store) != cookie_key
    assert plan_seal_key(store) != sealed_with


@pytest.mark.spec("ARBORA-IDENTITY-R056.1")
def test_the_key_of_held_calls_outlives_a_restart(store: KeyFiles) -> None:
    """A person can approve a call today that a run sends after a restart."""
    made = plan_seal_key(store)
    assert len(made) == 32 and plan_seal_key(KeyFiles(store.root)) == made
    (store.root / "plan-seal-key").unlink()
    with pytest.raises(OwnKeyUnavailable, match="setup --new-keys"):
        plan_seal_key(store)


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_arbora_and_the_provider_can_not_sign_for_each_other(store: KeyFiles) -> None:
    make_own_keys(store=store)
    ours, public = _active(store)["active"], published_keys(store)
    claims: dict[str, Any] = {"sub": "usr:1", "tenant_id": "tenant:one"}
    claims |= {"aud": PROFILE.audience, "iat": NOW, "exp": NOW + 60}

    def signed(issuer: str) -> str:
        header = {"alg": "RS256", "kid": ours["kid"]}
        return jwt.encode(header, {**claims, "iss": issuer}, RSAKey.import_key(ours))

    own_name = own_issuer(PROFILE.issuer)
    for token, code in (
        (signed(PROFILE.issuer), BearerRefusal.SIGNATURE_INVALID),
        (signed(own_name), BearerRefusal.SIGNATURE_INVALID),
        (mint(iss=own_name), BearerRefusal.ISSUER_UNKNOWN),
    ):
        with pytest.raises(BearerRefused) as refused:
            verify_bearer(token, PROFILE, NOW, keys=JWKS)
        assert refused.value.refusal is code
    assert _accepted(signed(own_name), public)
    assert not _accepted(mint(iss=own_name), public)


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_arbora_does_not_take_the_name_of_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_IDENTITY_ISSUER", PROFILE.issuer)
    with pytest.raises(SignInMisconfigured, match="ARBORA_IDENTITY_ISSUER"):
        own_issuer(PROFILE.issuer)


# spec: ARBORA-IDENTITY-R013.9
@pytest.mark.spec("ARBORA-IDENTITY-R013.9")
def test_a_damaged_key_is_named_and_not_replaced(store: KeyFiles) -> None:
    make_own_keys(store=store)
    store.set(ISSUER_KEY_RING_PATH, "{}")
    for use in (published_keys, lambda s: rotate_signing_key(s, OVERLAP_SECONDS)):
        with pytest.raises(OwnKeyUnavailable, match="is damaged"):
            use(store)
    assert store.get(ISSUER_KEY_RING_PATH) == "{}"


def test_the_published_keys_are_read_once_in_a_while(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Anybody may ask for them, and the store can be a vault."""
    from arbora.identity import own_keys, ports

    reads: list[Any] = []
    monkeypatch.setattr(own_keys, "own_key_store", lambda: None)

    def published(store: Any) -> dict[str, Any]:
        reads.append(store)
        return {"keys": []}

    monkeypatch.setattr(own_keys, "published_keys", published)
    now = SimpleNamespace(monotonic=lambda: 5_000_001.0)
    monkeypatch.setattr(ports, "time", now)
    assert [ports.issuer_public_keys() for _ in range(9)] == [{"keys": []}] * 9
    assert len(reads) == 1
    now.monotonic = lambda: 5_000_006.0
    ports.issuer_public_keys()
    assert len(reads) == 2
    ports._issuer_keys.cache_clear()
