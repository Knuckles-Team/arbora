"""One registrar port for the declared native clients (ARBORA-IDENTITY-R031).

The reconciler registers clients through a :class:`ClientRegistrar`. Two adapters
implement it: the provider's realm admin REST API (``RealmAdmin`` in
``client_contract``) and :class:`DynamicRegistrationAdmin`, which speaks RFC 7591
(registration) and RFC 7592 (management) so any OIDC provider that publishes a
``registration_endpoint`` takes the same declaration. :func:`build_registrar` is
the only reader of ``ARBORA_CLIENT_REGISTRAR`` and :func:`realm_admin_base` is
the only builder of a realm admin path.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from arbora.core.environment import read_env

if TYPE_CHECKING:
    from arbora.identity.client_contract import ClientSpec, ContractConfig

#: Closed vocabulary of reconciliation failures (safe for unauthenticated readiness).
CONTRACT_FAILURE_CODES = frozenset(
    {
        "admin_credential_missing",
        "admin_refused",
        "admin_too_broad",
        "admin_unreachable",
        "client_drift",
        "client_missing",
        "CLIENT_REGISTRAR_UNKNOWN",
        "CLIENT_REGISTRATION_UNSUPPORTED",
        "CLIENT_SECRET_STORE_FAILED",
        "scope_missing",
    }
)
REGISTRAR_MODES = ("realm_admin", "dynamic_registration")


class ContractFailure(Exception):
    """A pass failure with a closed-vocabulary ``code`` and the affected items."""

    def __init__(self, code: str, items: Sequence[str] = ()) -> None:
        super().__init__(code)
        self.code = code if code in CONTRACT_FAILURE_CODES else "client_drift"
        self.items = tuple(items)


class RegistrarRefused(ContractFailure, ValueError):
    """A registrar the configuration or the provider cannot honour (a start refusal)."""


def realm_admin_base(realm: str) -> str:
    """The admin path root of one realm; the one place that spells it."""
    return f"/admin/realms/{realm}"


@runtime_checkable
class ClientRegistrar(Protocol):
    """Where the reconciler creates, reads, changes and removes clients."""

    #: The realm-admin scope adapter, or ``None`` when the provider holds no scopes.
    scope_admin: Any

    def list_clients(self, client_id: str) -> list[dict[str, Any]]: ...

    def create(self, representation: Mapping[str, Any]) -> Any: ...

    def update(self, registry_id: str, representation: Mapping[str, Any]) -> None: ...

    def delete(self, registry_id: str) -> None: ...

    def representation(self, spec: ClientSpec) -> dict[str, Any]: ...

    def differs(self, found: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool: ...

    def merged(
        self, found: Mapping[str, Any], wanted: Mapping[str, Any]
    ) -> dict[str, Any]: ...

    def registry_id(self, found: Mapping[str, Any]) -> str: ...


def registrar_mode() -> str:
    """The configured registrar; any other value refuses at start."""
    mode = str(read_env("ARBORA_CLIENT_REGISTRAR") or "realm_admin")
    if mode not in REGISTRAR_MODES:
        raise RegistrarRefused("CLIENT_REGISTRAR_UNKNOWN", (mode,))
    return mode


class RegistrationStore(Protocol):
    """Where the registration record and the client secret are kept."""

    def read(self, client_id: str) -> dict[str, Any] | None: ...

    def write(self, client_id: str, record: Mapping[str, Any]) -> None: ...

    def write_secret(self, client_id: str, secret: str) -> None: ...


class SecretsRegistrationStore:
    """Registration records and client secrets in arbora's secret store.

    The client secret lives at ``arbora/clients/<id>/secret`` (the path of
    ``client_enrollment.secret_path``) and the registration record, which holds
    the registration access token, at ``arbora/clients/<id>/registration``.
    Neither value is ever logged.
    """

    def __init__(self, client: Any) -> None:
        self._client = client

    @staticmethod
    def _path(client_id: str, leaf: str) -> str:
        return f"arbora/clients/{client_id}/{leaf}"

    def read(self, client_id: str) -> dict[str, Any] | None:
        raw = self._client.get(self._path(client_id, "registration"))
        return json.loads(raw) if raw else None

    def _put(self, path: str, value: str) -> None:
        try:
            self._client.set(path, value)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ContractFailure("CLIENT_SECRET_STORE_FAILED") from exc

    def write(self, client_id: str, record: Mapping[str, Any]) -> None:
        self._put(self._path(client_id, "registration"), json.dumps(dict(record)))

    def write_secret(self, client_id: str, secret: str) -> None:
        self._put(self._path(client_id, "secret"), secret)


def default_store() -> SecretsRegistrationStore:
    from arbora.security.secrets import create_secrets_client

    return SecretsRegistrationStore(create_secrets_client())


class DynamicRegistrationAdmin:
    """RFC 7591 registration and RFC 7592 management of the declared clients."""

    scope_admin: Any = None

    def __init__(
        self,
        endpoint: str,
        initial_token: str,
        store: RegistrationStore,
        client: Any,
    ) -> None:
        self.endpoint = endpoint
        self._initial = initial_token
        self._store = store
        self._client = client

    @staticmethod
    def _bearer(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def _send(self, method: str, url: str, token: str, body: Any = None) -> Any:
        import httpx

        try:
            reply = self._client.request(
                method, url, json=body, headers=self._bearer(token)
            )
        except httpx.HTTPError as exc:
            raise ContractFailure("admin_unreachable") from exc
        if reply.status_code in (401, 403):
            raise ContractFailure("admin_refused", (url,))
        return reply

    def _record(self, client_id: str) -> dict[str, Any] | None:
        return self._store.read(client_id)

    def list_clients(self, client_id: str) -> list[dict[str, Any]]:
        record = self._record(client_id)
        if record is None:
            return []
        reply = self._send(
            "GET",
            record["registration_client_uri"],
            record["registration_access_token"],
        )
        if reply.status_code == 404:
            return []
        if reply.status_code >= 400:
            raise ContractFailure("client_drift", (f"client:{client_id}",))
        return [{**reply.json(), "declared_id": client_id}]

    def create(self, representation: Mapping[str, Any]) -> Any:
        declared = str(representation["client_id"])
        body = {k: v for k, v in representation.items() if k != "client_id"}
        reply = self._send("POST", self.endpoint, self._initial, body)
        if reply.status_code >= 400:
            raise ContractFailure("client_drift", (f"client:{declared}",))
        issued = reply.json()
        self._store.write(
            declared,
            {
                "registration_client_uri": issued["registration_client_uri"],
                "registration_access_token": issued["registration_access_token"],
            },
        )
        if issued.get("client_secret"):
            self._store.write_secret(declared, issued["client_secret"])
        return {"declared_id": declared}

    def update(self, registry_id: str, representation: Mapping[str, Any]) -> None:
        record = self._record(registry_id)
        if record is None:
            raise ContractFailure("client_missing", (f"client:{registry_id}",))
        reply = self._send(
            "PUT",
            record["registration_client_uri"],
            record["registration_access_token"],
            {k: v for k, v in representation.items() if k != "declared_id"},
        )
        if reply.status_code >= 400:
            raise ContractFailure("client_drift", (f"client:{registry_id}",))

    def delete(self, registry_id: str) -> None:
        record = self._record(registry_id)
        if record is None:
            return
        self._send(
            "DELETE",
            record["registration_client_uri"],
            record["registration_access_token"],
        )

    def representation(self, spec: ClientSpec) -> dict[str, Any]:
        return {
            "client_id": spec.client_id,
            "client_name": spec.name,
            "application_type": "native" if spec.public else "web",
            "redirect_uris": list(spec.redirect_uris),
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": (
                "none" if spec.public else "client_secret_basic"
            ),
            "scope": " ".join(spec.default_scopes),
        }

    def differs(self, found: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
        for key, value in wanted.items():
            if key == "client_id":
                continue
            held = found.get(key)
            if key == "redirect_uris":
                if sorted(held or []) != sorted(value):
                    return True
            elif key == "scope":
                if set(str(held or "").split()) != set(str(value).split()):
                    return True
            elif held != value:
                return True
        return False

    def merged(
        self, found: Mapping[str, Any], wanted: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {**found, **wanted, "client_id": found["client_id"]}

    def registry_id(self, found: Mapping[str, Any]) -> str:
        return str(found["declared_id"])


def _registration_endpoint(config: ContractConfig, client: Any) -> str:
    import httpx

    base = (config.issuer_url or config.admin_url).rstrip("/")
    try:
        reply = client.get(f"{base}/.well-known/openid-configuration")
    except httpx.HTTPError as exc:
        raise ContractFailure("admin_unreachable") from exc
    endpoint = reply.json().get("registration_endpoint") if reply.is_success else None
    if not isinstance(endpoint, str) or not endpoint:
        raise RegistrarRefused("CLIENT_REGISTRATION_UNSUPPORTED", (base,))
    return endpoint


def build_registrar(
    config: ContractConfig,
    *,
    realm_admin: Callable[[], ClientRegistrar],
    resolve_secret: Callable[[str], str],
    store: RegistrationStore | None = None,
    http_client: Any = None,
) -> ClientRegistrar:
    """The registrar the configuration names; the only reader of the knob."""
    if registrar_mode() == "realm_admin":
        return realm_admin()
    import httpx

    token_ref = str(read_env("ARBORA_CLIENT_REGISTRATION_TOKEN_REF") or "")
    if not token_ref:
        raise ContractFailure("admin_credential_missing")
    try:
        token = resolve_secret(token_ref)
    except Exception as exc:
        raise ContractFailure("admin_credential_missing") from exc
    if not token:
        raise ContractFailure("admin_credential_missing")
    client = http_client or httpx.Client(verify=config.ca_bundle or True, timeout=20.0)
    return DynamicRegistrationAdmin(
        _registration_endpoint(config, client), token, store or default_store(), client
    )


__all__ = [
    "CONTRACT_FAILURE_CODES",
    "ClientRegistrar",
    "ContractFailure",
    "DynamicRegistrationAdmin",
    "SecretsRegistrationStore",
    "RegistrarRefused",
    "build_registrar",
    "default_store",
    "realm_admin_base",
    "registrar_mode",
]
