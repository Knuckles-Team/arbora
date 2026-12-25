"""The keys that arbora makes for itself, in one place (ARBORA-IDENTITY-R056).

Three keys belong to an installation: the ring that signs arbora's own tokens for
connectors, the key that seals the browser's sign-in cookie, and the key that seals the
arguments of a call that waits for a person. They lie in the vault when one is
configured, and otherwise in files that only arbora's user can read. ``arbora-identity
setup`` or the first start makes them once, and ``arbora-identity rotate`` replaces the
signing key. A key that is gone stops with a sentence and is never replaced in silence.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import stat
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any, Protocol

from arbora.core.environment import read_env

from .engine import IdentityUnavailable
from .issuer import ISSUER_KEY_RING_PATH

__all__ = [
    "OVERLAP_SECONDS",
    "PLAN_SEAL_KEY_PATH",
    "SESSION_KEY_PATH",
    "KeyFiles",
    "KeyStore",
    "OwnKeyUnavailable",
    "RotationTooSoon",
    "make_own_keys",
    "own_key_store",
    "plan_seal_key",
    "public_part",
    "published_keys",
    "replace_stolen_keys",
    "rotate_signing_key",
    "session_key",
    "signing_key_name",
]

SESSION_KEY_PATH = "arbora/identity/web-session-key"
#: Kept, because a restart must not lose a call that a person has approved.
PLAN_SEAL_KEY_PATH = "arbora/identity/plan-seal-key"
_PRIVATE_MEMBERS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})
#: How long the key before the present one still checks tokens. They live 300 seconds; the
#: rest is for a connector that keeps the public keys for a while.
OVERLAP_SECONDS = 600
_UNREADABLE = "The key issuer-signing-keys in {place} is damaged."
_GONE = (
    "The key {name} of this installation is missing or can not be read. Bring it back from the backup of "
    "{place}, or run arbora-identity setup --new-keys: then everybody signs in again and "
    "connectors fetch the new public key."
)
_HIDDEN = (
    "The key {name} exists in {place}, but it can not be read, so arbora does not replace it. "
    "Check the access to it. If somebody deleted it there, remove the entry with all its "
    "versions and run the command again."
)


class OwnKeyUnavailable(IdentityUnavailable):
    """One of arbora's own keys cannot be used; the text says what to do."""


class RotationTooSoon(RuntimeError):
    """The key before the present one is still accepted."""


class KeyStore(Protocol):
    """What the vault backend and the files have in common."""

    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...

    def set_if_absent(self, key: str, value: str) -> bool: ...


class KeyFiles:
    """Keys as files of mode 0600; all instances on one volume see the same ones."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / key.rsplit("/", 1)[-1]

    def get(self, key: str) -> str | None:
        path = self._path(key)
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
            if mode & 0o077:
                raise OwnKeyUnavailable(
                    f"{path} is open to other users (mode {mode:04o}). Run chmod 600 on it."
                )
            return path.read_text(encoding="ascii")
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise OwnKeyUnavailable(
                f"{path} can not be read ({type(error).__name__}). It must belong to the "
                "user that runs arbora."
            ) from None

    def _part(self, key: str, value: str) -> Path:
        path = self._path(key)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        part = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
        handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="ascii") as file:
            file.write(value)
            file.flush()
            os.fsync(file.fileno())
        return part

    def set(self, key: str, value: str) -> None:
        self._part(key, value).replace(self._path(key))

    def set_if_absent(self, key: str, value: str) -> bool:
        """The first of several writers wins; a reader never sees half a key."""
        part = self._part(key, value)
        try:
            os.link(part, self._path(key))
        except FileExistsError:
            return False
        finally:
            with suppress(FileNotFoundError):
                part.unlink()
        return True


def own_key_store() -> KeyStore:
    """The vault where ``SECRETS_VAULT_URL`` names one, else the files of this volume."""
    if str(read_env("SECRETS_VAULT_URL") or "").strip():
        from arbora.security.secrets import create_secrets_client

        return create_secrets_client().backend
    from arbora.core.settings import data_dir

    return KeyFiles(data_dir() / "identity" / "keys")


def _place(store: KeyStore) -> str:
    return str(store.root) if isinstance(store, KeyFiles) else "the vault"


def _new_signing_key() -> dict[str, Any]:
    from joserfc.jwk import RSAKey

    made = RSAKey.generate_key(
        2048, parameters={"use": "sig", "alg": "RS256"}, auto_kid=True
    )
    return dict(made.as_dict(private=True))


def public_part(key: Mapping[str, Any]) -> dict[str, Any]:
    """The key without anything that could sign."""
    return {name: value for name, value in key.items() if name not in _PRIVATE_MEMBERS}


def _marker() -> Path:
    from arbora.core.settings import data_dir

    return data_dir() / "identity" / "keys-made.json"


def _noted(marker: Path) -> set[str]:
    try:
        text = marker.read_text(encoding="ascii")
    except FileNotFoundError:
        return set()
    return {str(name) for name in json.loads(text)}


def _made_before(marker: Path) -> set[str]:
    """The keys this installation made before; none only when nothing was noted yet.

    Raises:
        OwnKeyUnavailable: there is a note and it can not be read, so a missing key may
            be a lost one.
    """
    try:
        return _noted(marker)
    except (OSError, TypeError, ValueError) as error:
        raise OwnKeyUnavailable(
            f"{marker} can not be read ({type(error).__name__}), so arbora can not tell "
            "whether its keys were made before. Bring the file back or repair its rights."
        ) from None


def _new_key(path: str) -> str:
    if path == ISSUER_KEY_RING_PATH:
        return json.dumps({"active": _new_signing_key()})
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def make_own_keys(
    paths: Iterable[str] = (ISSUER_KEY_RING_PATH, SESSION_KEY_PATH, PLAN_SEAL_KEY_PATH),
    *,
    store: KeyStore | None = None,
    again: bool = False,
) -> list[str]:
    """Make the keys that this installation never had; answer the names of the new ones.

    The setup and the starting service both call this, in any order and on any number of
    hosts: the first writer wins. A key that was made before and is gone now is lost, and
    only ``again``, the operator's word, makes another one.

    Raises:
        OwnKeyUnavailable: a key was lost, or the place can not be read or written.
    """
    store, marker = store or own_key_store(), _marker()
    before, made = _made_before(marker), []
    for path in paths:
        if (again or path not in before) and _made(store, path, again):
            made.append(path)
        _required(store, path)
    if made or not before.issuperset(paths):
        marker.parent.mkdir(parents=True, exist_ok=True)
        part = marker.with_name(f".{marker.name}.{secrets.token_hex(8)}")
        part.write_text(json.dumps(sorted(before.union(paths))), encoding="ascii")
        part.replace(marker)
    return [path.rsplit("/", 1)[-1] for path in made]


def _is_empty(store: KeyStore, path: str) -> bool:
    """Whether the place exists and holds nothing; a key that can not be read stays.

    Raises:
        OwnKeyUnavailable: something is there, and nobody can say what.
    """
    held = store.get(path)
    if held is None:
        name = path.rsplit("/", 1)[-1]
        raise OwnKeyUnavailable(_HIDDEN.format(name=name, place=_place(store)))
    return not held.strip()


def _made(store: KeyStore, path: str, again: bool) -> bool:
    """Whether this call made the key: at a free place, or ``again`` in an empty entry."""
    if _make(store, path):
        return True
    if not again or not _is_empty(store, path):
        return False
    store.set(path, _new_key(path))
    return True


def _make(store: KeyStore, path: str) -> bool:
    try:
        return store.set_if_absent(path, _new_key(path))
    except OwnKeyUnavailable:
        raise
    except (OSError, RuntimeError) as error:
        raise OwnKeyUnavailable(
            f"The keys of this installation can not be written to {_place(store)} "
            f"({type(error).__name__})."
        ) from None


def _required(store: KeyStore, path: str) -> str:
    held = store.get(path)
    if not held:
        name = path.rsplit("/", 1)[-1]
        raise OwnKeyUnavailable(_GONE.format(name=name, place=_place(store)))
    return held


def _of_32_bytes(store: KeyStore, path: str) -> str:
    held = _required(store, path).strip()
    name = path.rsplit("/", 1)[-1]
    unfit = f"The key {name} in {_place(store)} is not a key of 32 bytes."
    try:
        size = len(base64.urlsafe_b64decode(held))
    except ValueError:
        raise OwnKeyUnavailable(unfit) from None
    if size != 32:
        raise OwnKeyUnavailable(unfit)
    return held


def session_key(store: KeyStore) -> str:
    """The key that seals the browser's sign-in cookie.

    Raises:
        OwnKeyUnavailable: it is missing or no key of 32 bytes.
    """
    return _of_32_bytes(store, SESSION_KEY_PATH)


def plan_seal_key(store: KeyStore | None = None) -> bytes:
    """The key that seals the arguments of a held call; made at the first use.

    Raises:
        OwnKeyUnavailable: it was lost, is no key of 32 bytes, or can not be written.
    """
    store = store or own_key_store()
    make_own_keys((PLAN_SEAL_KEY_PATH,), store=store)
    return base64.urlsafe_b64decode(_of_32_bytes(store, PLAN_SEAL_KEY_PATH))


def published_keys(
    store: KeyStore,
    overlap_seconds: int = OVERLAP_SECONDS,
    clock: Callable[[], float] = time.time,
) -> dict[str, Any]:
    """The public keys that check arbora's own tokens now: the active one, and the one
    before it until its overlap ends."""
    held = _required(store, ISSUER_KEY_RING_PATH)
    try:
        ring = json.loads(held)
        keys = [public_part(ring["active"])]
        before = ring.get("previous")
        if before is not None:
            if clock() * 1000 < int(before["retired_at_ms"]) + overlap_seconds * 1000:
                keys.append(public_part(before))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise OwnKeyUnavailable(_UNREADABLE.format(place=_place(store))) from None
    return {"keys": keys}


def signing_key_name(store: KeyStore) -> str:
    """The name under which the engine's record of a mode change knows the active key.

    The engine takes only lower-case identifiers, so it is a digest of the key's id.
    """
    kid = str(published_keys(store)["keys"][0]["kid"])
    return "key-" + hashlib.sha256(kid.encode()).hexdigest()


def rotate_signing_key(
    store: KeyStore, overlap_seconds: int, clock: Callable[[], float] = time.time
) -> str:
    """Put a new signing key in force and answer its id.

    Of the old one only the public part stays, for tokens that it signed before. It is
    published for ``overlap_seconds`` and then no longer.
    """
    stored = _required(store, ISSUER_KEY_RING_PATH)
    now_ms = int(clock() * 1000)
    try:
        ring = json.loads(stored)
        retired = int((ring.get("previous") or {}).get("retired_at_ms") or 0)
        before = public_part(ring["active"])
    except (AttributeError, KeyError, TypeError, ValueError):
        raise OwnKeyUnavailable(_UNREADABLE.format(place=_place(store))) from None
    if retired and now_ms < retired + overlap_seconds * 1000:
        raise RotationTooSoon
    fresh = _new_signing_key()
    previous = {**before, "retired_at_ms": now_ms}
    store.set(ISSUER_KEY_RING_PATH, json.dumps({"active": fresh, "previous": previous}))
    return str(fresh["kid"])


def replace_stolen_keys(store: KeyStore) -> str:
    """Put new keys in force at once and answer the id of the signing key.

    Nothing of the old ones stays, so no token and no sign-in cookie made with them is
    accepted any more, and a held call has to be sent again with its arguments. A damaged
    or missing key is replaced as well.
    """
    fresh = _new_signing_key()
    store.set(ISSUER_KEY_RING_PATH, json.dumps({"active": fresh}))
    store.set(SESSION_KEY_PATH, _new_key(SESSION_KEY_PATH))
    store.set(PLAN_SEAL_KEY_PATH, _new_key(PLAN_SEAL_KEY_PATH))
    return str(fresh["kid"])
