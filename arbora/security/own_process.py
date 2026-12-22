"""Refuse arbora's own outbound credential at arbora's own doors (ARBORA-IDENTITY-R017.9).

The service credential is for outbound calls. Every door refuses a token of arbora's own
client or subject, whatever its audience.

arbora calls its own door too. Such a call carries a second header, a short-lived MAC
over the token, the method and the path under the client's secret, which no connector
holds. The header goes only
to arbora's advertised hosts or, in a pod check, to the loopback listener.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.core.settings import RuntimeConfig

__all__ = [
    "NO_REQUEST",
    "OwnCredentialRefused",
    "OwnProcess",
    "PROOF_HEADER",
    "own_process",
    "refuse_own_credential",
]

PROOF_HEADER = "x-arbora-own-call"
PROOF_LIFETIME_SECONDS = 60
#: A token that no request presented; nothing proves an own call.
NO_REQUEST: Mapping[str, Any] = MappingProxyType({})
_CONTEXT = b"arbora-own-call-v1\n"
_SERVICE_ACCOUNT_PREFIX = "service-account-"

logger = logging.getLogger(__name__)


class OwnCredentialRefused(PermissionError):
    """arbora's own outbound credential came back without the proof of an own call."""


def _text(claims: Mapping[str, Any], name: str) -> str:
    value = claims.get(name)
    return value.strip() if isinstance(value, str) else ""


def _client_of(claims: Mapping[str, Any]) -> str:
    return _text(claims, "client_id") or _text(claims, "azp")


def _is_person(claims: Mapping[str, Any]) -> bool:
    """A person's token names an address and carries no mark of a service account."""
    service = (
        _text(claims, "principal_kind") == "service"
        or _text(claims, "sub") == _client_of(claims)
        or _text(claims, "preferred_username").startswith(_SERVICE_ACCOUNT_PREFIX)
    )
    return bool(_text(claims, "email")) and not service


class OwnProcess:
    """The credentials one host process holds, and the proof of its own calls."""

    def __init__(self, config: RuntimeConfig) -> None:
        self._config = config
        self._lock = threading.Lock()
        self._subjects: set[tuple[str, str]] = set()

    def note(self, claims: Mapping[str, Any]) -> None:
        """Remember the subject of a token this process obtained for itself."""
        subject = _text(claims, "sub")
        if subject:
            with self._lock:
                self._subjects.add((_text(claims, "iss"), subject))

    def holds(self, claims: Mapping[str, Any]) -> bool:
        """Whether ``claims`` are those of this process's own credential."""
        with self._lock:
            noted = (_text(claims, "iss"), _text(claims, "sub")) in self._subjects
        return noted or (
            _client_of(claims) in self._secrets() and not _is_person(claims)
        )

    def proof(self, client: str, token: str, method: str, path: str) -> str:
        """The header value that marks one own call of ``method`` and ``path``."""
        expires = str(int(time.time()) + PROOF_LIFETIME_SECONDS)
        return f"{expires}.{self._mac(client, (token, method, path), expires)}"

    def proves(
        self, claims: Mapping[str, Any], call: tuple[str, str, str], proof: str
    ) -> bool:
        """Whether ``proof`` is current and made for ``call``: token, method, path."""
        client = _client_of(claims)
        expires, _, mac = proof.partition(".")
        if client not in self._secrets() or not _is_current(expires):
            return False
        try:
            expected = self._mac(client, call, expires)
        except Exception:  # an unreadable secret proves nothing
            logger.warning("the own-call secret is unreadable", exc_info=True)
            return False
        return hmac.compare_digest(expected.encode(), mac.encode("utf-8", "replace"))

    def _mac(self, client: str, call: tuple[str, str, str], expires: str) -> str:
        secret = self._secrets()[client]()
        if not secret:
            raise RuntimeError("the own-call secret is unavailable")
        token, method, path = call
        digest = hashlib.sha256(token.encode()).hexdigest()
        fields = [client, expires, digest, method.upper(), path]
        message = _CONTEXT + json.dumps(fields).encode()
        return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()

    def _secrets(self) -> dict[str, Callable[[], str]]:
        """Each configured own client and how to read its secret."""
        from arbora.security.client_credentials import outbound_client
        from arbora.security.settings import security_settings

        process = security_settings(self._config).kg_identity_oauth2 or {}
        reference = process.get("client_secret_ref") or process.get("client_secret")
        found = {
            str(process.get("client_id") or ""): lambda: _resolved(str(reference or ""))
        }
        client, read_secret = outbound_client()
        found[client] = read_secret
        found.pop("", None)
        return found


def _resolved(reference: str) -> str:
    from scion_sdk.credentials.runtime_references import (
        resolve_runtime_secret_reference,
    )

    return resolve_runtime_secret_reference(reference) if reference else ""


def _is_current(expires: str) -> bool:
    if not (expires.isascii() and expires.isdigit() and len(expires) <= 12):
        return False
    remaining = int(expires) - time.time()
    return 0 < remaining <= PROOF_LIFETIME_SECONDS


def own_process(config: RuntimeConfig) -> OwnProcess:
    """The one record of this host's own credentials."""
    return config.owned("own_process", lambda: OwnProcess(config))


def refuse_own_credential(
    config: RuntimeConfig,
    claims: Mapping[str, Any],
    token: str,
    scope: Mapping[str, Any] = NO_REQUEST,
) -> None:
    """Refuse arbora's own credential unless the request proves an own call.

    Raises:
        OwnCredentialRefused: the credential is arbora's own and no single valid
            proof came with it.
    """
    process = own_process(config)
    if not process.holds(claims):
        return
    name = PROOF_HEADER.encode()
    headers = scope.get("headers", ())
    proofs = [value for key, value in headers if key.lower() == name]
    call = (token, str(scope.get("method", "")), str(scope.get("path", "")))
    if len(proofs) == 1 and process.proves(
        claims, call, proofs[0].decode("latin-1", "replace")
    ):
        return
    logger.warning(
        "refused arbora's own service credential at a door: no proof of an own call"
    )
    raise OwnCredentialRefused("arbora's own credential is not accepted here")
