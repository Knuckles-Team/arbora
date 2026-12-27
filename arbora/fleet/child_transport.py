"""Child spawn, environment, remote validation and transport opening (ARBORA-HOST-R038.9)."""

from __future__ import annotations

import asyncio
import collections.abc as _collections_abc
import concurrent.futures
import contextlib
import contextvars
import logging
import os
import re
import tempfile
import typing as _typing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import mcp as _mcp
from mcp.client.session import ClientSession, IncomingMessage, MessageHandlerFnT

from arbora.core.environment import inherited_environment, read_reference
from arbora.core.settings import RuntimeConfig
from arbora.fleet.approval_voucher import new_key, with_child_key
from arbora.fleet.client_log import keep_messages_out_of_the_log
from arbora.fleet.listener_key import ListenerKeyAuth, names_key_refusal
from arbora.fleet.protocol_compat import mcp_types_module
from arbora.fleet.reachable_address import require_reachable, require_resolved
from arbora.fleet.withheld_tools import note_withheld_tools

if _typing.TYPE_CHECKING:
    from mcp_types import Tool as MCPTool
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.fleet.child_lists import list_all_tools
from arbora.fleet.child_outcome import running_call
from arbora.fleet.child_payload_bounds import (
    _MAX_DELEGATED_VALUE_BYTES,
    _bounded_tool_catalog,
)
from arbora.fleet.child_runtime_policy import (
    _ENV_TEMPLATE_RE,
    _PROVIDER_CHILD_ENV_KEYS,
    _RUNTIME_CHILD_POLICY_INTERNAL_KEY,
    _RUNTIME_REF_RE,
    _close_runtime_child_policy,
    _prepare_runtime_child_policy,
    _runtime_materialized,
    _selected_child_provider_profile,
    _sensitive_config_key,
)
from arbora.fleet.connected_account import AccountAuth, SignedIn
from arbora.fleet.connection_stack import connection_stack
from arbora.fleet.declared_addresses import REFERENCE_HINT, undeclared_inputs
from arbora.fleet.launch_gate import admit_command, probe_config, stdio_off
from arbora.fleet.oauth_brokers import answers_per_person, oauth_gated
from arbora.fleet.server_class import (
    ConnectionPolicy,
    ServerClass,
    closed_environment,
    policy_for,
)
from arbora.security.log_redaction import redact_for_log
from arbora.security.named_secrets import OPERATOR, read_named
from arbora.security.own_secrets import is_own_value, names_own_secret

logger = logging.getLogger("mcp_multiplexer")
keep_messages_out_of_the_log()

_CONNECTOR_POLICY = ConnectionPolicy(ServerClass.CONNECTOR)


def _without_service_credential(
    login: AccountAuth | None, policy: ConnectionPolicy
) -> bool:
    """Whether the connection carries no arbora service credential.

    An OAuth-gated child carries its own grant; an external or pending server
    never receives arbora's credential, on any request including the first.
    """
    return login is not None or not policy.sends_arbora_credentials


# The SOLE handle on the MCP protocol types in this module, for two reasons that
# both bite here. (1) MCP SDK v2 re-homed the whole `mcp.types` namespace into the
# standalone `mcp_types` distribution, so `import mcp.types` raises ImportError at
# module scope on an SDK v2 image — and this module is the fleet loader, so that
# takes every child server down with it. `mcp_types_module()` binds whichever the
# installed SDK ships. (2) `mcp` is also a common PARAMETER name in this file (see
# `_register_forwarder`), where it shadows the package outright; a `mcp_types.X`
# attribute chain there resolves against the parameter, not the SDK.
mcp_types = mcp_types_module()


# Public transport seams are kept as module attributes so tests and embedders can
# replace a transport without patching the third-party package globally.
StdioServerParameters = _mcp.StdioServerParameters


# release-gate: a name only; who calls it is an opener of its own
stdio_client = _mcp.stdio_client


_HTTP_TE_HEADER = "".join(("t", "e"))


#: The largest single SSE event arbora reads from a streamable-http child
#: (ARBORA-OPS-R020.6.8). One event carries one whole JSON-RPC result, whose
#: text content is the tool's JSON escaped once more, so the bound is twice the
#: delegated value bound. The MCP client default (1 MiB) is below arbora's own
#: value bound and failed every 50-record ServiceNow page.
_MAX_CHILD_SSE_EVENT_BYTES = 2 * _MAX_DELEGATED_VALUE_BYTES


_ENV_RUNTIME_REF_RE = re.compile(r"^env://([A-Z][A-Z0-9_]{0,127})$")


_STORE_RUNTIME_REF_RE = re.compile(
    r"^(?:vault|secret)://[A-Za-z0-9][A-Za-z0-9_./#-]{0,511}$"
)


_CHILD_ENV_ALLOWLIST = frozenset(
    {
        "ARBORA_CONFIG_DIR",
        "COMSPEC",
        "APPDATA",
        "HOME",
        "LANG",
        "LC_ALL",
        "LOCALAPPDATA",
        "NO_PROXY",
        "PATH",
        "PATHEXT",
        "REQUESTS_CA_BUNDLE",
        "SSL_CERT_DIR",
        "SSL_CERT_FILE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "UV_NATIVE_TLS",
        "WINDIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_RUNTIME_DIR",
        "XDG_STATE_HOME",
    }
)


_TASK_DELEGATION_CHANNEL_ENV = "ARBORA_MCP_TASK_CHANNEL_SECRET"


#: What a pending server is opened without (ARBORA-FLEET-R101.25).
_PENDING_WITHOUT = frozenset({"headers", "oauth_provider"})


def admitted_inputs(cfg: dict, server_class: ServerClass) -> dict:
    """``cfg`` as it may be opened now: only what the deployment gives this server.

    The check runs at each connection, so a record from before the rule and a record
    that the fleet file no longer covers open nothing. A pending server is opened
    without its header.
    """
    if server_class is ServerClass.PENDING:
        cfg = {key: value for key, value in cfg.items() if key not in _PENDING_WITHOUT}
    if undeclared_inputs(cfg):
        raise RuntimeError(f"SERVER_REFERENCE_UNDECLARED: {REFERENCE_HINT}")
    return cfg


def _foreign_value(reference: str, value: str, config: RuntimeConfig) -> str:
    """``value``, unless it is a secret of arbora itself (ARBORA-FLEET-R101.25)."""
    if names_own_secret(reference, config) or is_own_value(value, config):
        raise RuntimeError("OWN_SECRET_REFUSED: a secret of arbora itself")
    return value


def _resolve_fleet_runtime_reference(reference: str, config: RuntimeConfig) -> str:
    """The value of one fleet reference; never a secret of arbora itself."""
    return _foreign_value(reference, _read_fleet_reference(reference, config), config)


def _read_fleet_reference(reference: str, config: RuntimeConfig) -> str:
    """Resolve one fleet reference with direct aliases taking precedence.

    ``env://ALIAS`` first reads the live environment projection, which includes
    the runtime-secrets source. Only an unavailable direct alias consults the
    validated ``AgentConfig.mcp_fleet_secret_refs`` mapping. Store references
    resolve through the central runtime secret resolver. No resolved value is
    retained in the catalog or configuration model.
    """

    env_match = _ENV_RUNTIME_REF_RE.fullmatch(reference)
    if env_match is not None:
        alias = env_match.group(1)
        direct = read_reference(alias, None)
        if direct not in (None, ""):
            return str(direct)

        mappings = getattr(config, "mcp_fleet_secret_refs", None)
        if not isinstance(mappings, dict):
            raise RuntimeError("MCP fleet secret alias mapping is invalid")
        mapped_reference = mappings.get(alias)
        if mapped_reference in (None, ""):
            raise RuntimeError("MCP child runtime reference is unavailable")
        reference = str(mapped_reference)
    elif _STORE_RUNTIME_REF_RE.fullmatch(reference) is None:
        raise RuntimeError("MCP child runtime reference is invalid")

    from scion_sdk.credentials.runtime_references import (
        resolve_runtime_secret_reference,
    )

    try:
        return read_named(reference, OPERATOR, resolve_runtime_secret_reference)
    except Exception:
        logger.warning("_resolve_fleet_runtime_reference failed", exc_info=True)
        raise RuntimeError("MCP child runtime reference is unavailable") from None


def resolve_runtime_value(
    value: _typing.Any,
    *,
    sensitive: bool,
    config: RuntimeConfig,
    materialized: bool = False,
) -> str:
    """Resolve externalized catalog values without ever expanding the whole file."""
    rendered = str(value or "")
    if _RUNTIME_REF_RE.fullmatch(rendered):
        rendered = _resolve_fleet_runtime_reference(rendered, config)
    elif rendered.startswith(("env://", "vault://", "secret://")):
        raise RuntimeError("MCP child runtime reference is invalid")
    else:
        had_template = bool(_ENV_TEMPLATE_RE.search(rendered))

        def replace(match: re.Match[str]) -> str:

            variable = match.group(1)
            if not sensitive and _sensitive_config_key(variable):
                raise RuntimeError(
                    "Sensitive MCP runtime values require a credential field"
                )
            resolved = read_reference(variable, None)
            if resolved in (None, ""):
                raise RuntimeError("MCP child environment reference is unavailable")
            return _foreign_value(f"env://{variable}", str(resolved), config)

        rendered = _ENV_TEMPLATE_RE.sub(replace, rendered)
        if sensitive and not (materialized or had_template):
            raise RuntimeError("MCP child credentials must use runtime references")
    if "\x00" in rendered or "\r" in rendered or "\n" in rendered:
        raise RuntimeError("MCP child runtime value is invalid")
    return rendered


def _child_transport_values(
    cfg: dict, command: _typing.Any, config: RuntimeConfig
) -> tuple[_typing.Any, str, str, bool | None]:
    """Resolve child transport fields; ``None`` marks an invalid declaration."""
    url = resolve_runtime_value(cfg.get("url", ""), sensitive=False, config=config)
    explicit_transport = str(cfg.get("transport", "")).lower()
    invalid = (
        explicit_transport not in {"", "streamable-http", "sse"}
        or bool(command) == bool(url)
        or (explicit_transport and not url)
    )
    if invalid:
        return command, url, explicit_transport, None
    is_remote = bool(url) or explicit_transport in ("streamable-http", "sse")
    return command, url, explicit_transport, is_remote


# ---------------------------------------------------------------------------
# The account of a person at a server (ARBORA-IDENTITY-R059).
#
# A catalog entry declares the provider of its server in an ``oauth_provider`` block
# (``arbora.fleet.remote_oauth_tokens.ProviderDescriptor``). An administrator writes it, a
# caller never does. Such a server is kept out of the shared sessions (``_start_child``) and
# out of the shared probe results (``_probe_cache_hit``, ``_cache_probe``). Each call opens a
# session of its own (``_open_one_session``) with the token of the person who calls.
# ---------------------------------------------------------------------------
#: The instructions that a server gave during one probe, apart from all others.
_PROBED_INSTRUCTIONS: contextvars.ContextVar[dict[str, str] | None] = (
    contextvars.ContextVar("mcp_probed_instructions", default=None)
)
_CURRENT_DISCOVERY_BINDING: contextvars.ContextVar[_typing.Any | None] = (
    contextvars.ContextVar("current_discovery_binding", default=None)
)


#: The bound of one release admission (recording reads the package index).
RELEASE_ADMISSION_TIMEOUT_S = 120.0


class ChildTransport:
    """Opens one child session: the launch environment, remote-url and header validation, TLS trust, and the stdio or remote transport."""

    def __init__(
        self,
        *,
        child_catalog_fingerprints: _typing.Any,
        child_policy_admitted_tools: _typing.Any,
        fleet: _typing.Any,
        list_changed_tasks: _typing.Any,
        probe_cache: _typing.Any,
        publish_live_tools: _typing.Any,
    ) -> None:
        self._child_catalog_fingerprints = child_catalog_fingerprints
        self._child_policy_admitted_tools = child_policy_admitted_tools
        self._fleet = fleet
        self._list_changed_tasks = list_changed_tasks
        self._probe_cache = probe_cache
        self._publish_live_tools = publish_live_tools
        # Called once per completed child handshake (ARBORA-FLEET-R041.7).
        self._handshake_listener: _typing.Callable[..., None] | None = None
        #: The typed refusal code of each child the gate last refused.
        self.release_refusals: dict[str, str] = {}
        self._instructions: dict[str, str] = {}

    def _admit_runtime_policy_tools(
        self,
        server_name: str,
        policy: _typing.Any,
        tools: list[MCPTool],
        *,
        record_state: bool = True,
    ) -> list[MCPTool]:
        """Apply live catalog admission and fingerprinting fail closed."""

        catalog = [
            {
                "annotations": getattr(tool, "annotations", None),
                "inputSchema": tool.input_schema,
                "name": tool.name,
            }
            for tool in tools
        ]
        try:
            fingerprint = policy.fingerprint_catalog(catalog)
            if not isinstance(fingerprint, str) or not re.fullmatch(
                r"[0-9a-f]{64}", fingerprint
            ):
                raise RuntimeError("invalid fingerprint")
            admitted = [
                tool
                for tool in tools
                if policy.allows_tool(tool.name, getattr(tool, "annotations", None))
            ]
        except Exception:
            logger.warning("_admit_runtime_policy_tools failed", exc_info=True)
            raise RuntimeError(
                "MCP child runtime policy rejected live catalog"
            ) from None
        if record_state:
            self._child_catalog_fingerprints[server_name] = fingerprint
            self._child_policy_admitted_tools[server_name] = frozenset(
                tool.name for tool in admitted
            )
        return admitted

    def _resolve_transport_kind_for_child(
        self, server_name: str, cfg: dict
    ) -> tuple[str, str, str, bool]:
        """``(command, url, explicit_transport, is_remote)``.

        ``command`` is ``""`` exactly when ``is_remote`` — the guard below
        refuses a local child with no command, so a non-remote result always
        carries a real one. Returning ``""`` rather than ``None`` for the
        remote case states that in the type: the sole caller passes ``command``
        only into the local branch.
        """
        command, url, explicit_transport, is_remote = _child_transport_values(
            cfg, self._child_command(cfg), self._fleet.config
        )
        if is_remote is None:
            raise RuntimeError("MCP child transport declaration is invalid")
        if not command and not is_remote:
            raise RuntimeError("MCP child requires a command or URL")
        if not is_remote:
            if stdio_off(self._fleet.config):
                raise RuntimeError(
                    "stdio transport is not permitted in this process "
                    f"(server={server_name!r}): an operator allows it with "
                    "MCP_STDIO_PROHIBITED=false"
                )
        return command, url, explicit_transport, is_remote

    @staticmethod
    def _child_command(cfg: dict) -> str:
        """The configured stdio command, or ``""`` for a URL-only child."""
        return str(cfg.get("command") or "")

    @staticmethod
    def _resolve_child_initialization_timeout(cfg: dict) -> float:
        try:
            initialization_timeout = float(
                cfg.get("initialization_timeout", cfg.get("timeout", 300.0))
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError("MCP child initialization timeout is invalid") from exc
        if not 0.001 <= initialization_timeout <= 3_600.0:
            raise RuntimeError("MCP child initialization timeout is invalid")
        return initialization_timeout

    @staticmethod
    def _runtime_policy_environment(runtime_policy: _typing.Any) -> dict[str, str]:
        try:
            policy_environment = runtime_policy.child_environment()
        except Exception:
            logger.warning("_runtime_policy_environment failed", exc_info=True)
            raise RuntimeError(
                "MCP child runtime policy environment is unavailable"
            ) from None
        if (
            not isinstance(policy_environment, _collections_abc.Mapping)
            or len(policy_environment) > 256
        ):
            raise RuntimeError("MCP child runtime policy environment is invalid")
        provider_environment: dict[str, str] = {}
        for raw_key, raw_value in policy_environment.items():
            key = str(raw_key)
            if (
                not isinstance(raw_key, str)
                or not isinstance(raw_value, str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key)
                or len(raw_value.encode("utf-8")) > 65_536
                or "\x00" in raw_value
            ):
                raise RuntimeError("MCP child runtime policy environment is invalid")
            provider_environment[key] = raw_value
        return provider_environment

    @staticmethod
    async def _resolve_provider_profile_environment(
        provider_profile: _typing.Any,
        stack: contextlib.AsyncExitStack,
        initialization_timeout: float,
    ) -> dict[str, str]:
        """Refuse a child that selects a provider profile.

        Arbora serves no provider runtime profiles, so a child that names one
        fails closed before its process starts.
        """
        del stack, initialization_timeout
        raise RuntimeError(
            f"MCP child provider profile {provider_profile!r} is not served by this host"
        )

    async def _resolve_child_provider_environment(
        self,
        cfg: dict,
        is_remote: bool,
        stack: contextlib.AsyncExitStack,
        initialization_timeout: float,
    ) -> tuple[dict[str, str], _typing.Any]:
        """Returns (provider_environment, runtime_policy). ``provider_environment``
        is populated from the runtime policy, then REPLACED (not merged) by the
        provider profile's environment if a profile is also configured — matching
        the original code's exact (possibly surprising) precedence."""
        provider_profile = _selected_child_provider_profile(cfg, is_remote=is_remote)
        runtime_policy = cfg.get(_RUNTIME_CHILD_POLICY_INTERNAL_KEY)
        provider_environment: dict[str, str] = {}
        if runtime_policy is not None:
            provider_environment = self._runtime_policy_environment(runtime_policy)
        if provider_profile is not None:
            provider_environment = await self._resolve_provider_profile_environment(
                provider_profile, stack, initialization_timeout
            )
        return provider_environment, runtime_policy

    @staticmethod
    def _validate_remote_child_url(url: str) -> _typing.Any:
        parsed_url = urlsplit(url)
        if (
            parsed_url.scheme.lower() not in {"http", "https"}
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.fragment
            or parsed_url.query
            or len(url) > 8_192
        ):
            raise RuntimeError("Remote MCP child URL is invalid")
        return parsed_url

    @staticmethod
    def _resolve_remote_allowed_private_hosts(
        cfg: dict, parsed_url: _typing.Any, url: str, config: RuntimeConfig
    ) -> list[str]:
        # Computed here (not just at the transport-pinning site below) so the
        # scheme gate consults the SAME allowlist as the actual DNS-pinned
        # egress: MCP_HTTP_ALLOWED_PRIVATE_HOSTS was already a config field
        # for exactly this (mirroring OIDC_HTTP_ALLOWED_PRIVATE_HOSTS /
        # MODEL_HTTP_ALLOWED_PRIVATE_HOSTS), but this gate never read it —
        # so a deployment that legitimately reaches its MCP fleet over
        # plain HTTP behind a TLS-terminating ingress (MCP_TLS_TERMINATED)
        # could never declare that trust; it always hard-failed here first.
        child_private_hosts = cfg.get("allowed_private_hosts", [])
        if not isinstance(child_private_hosts, list):
            raise RuntimeError("Remote MCP child private-host policy is invalid")
        allowed_private_hosts = [
            *config.mcp_http_allowed_private_hosts,
            *(str(value) for value in child_private_hosts),
        ]
        # The MCP library would hide the refusal of the outbound client until a timeout.
        require_reachable(url, allowed_private_hosts)
        return allowed_private_hosts

    @staticmethod
    def _validate_one_remote_header(
        name: str, value: str, materialized: set[str], config: RuntimeConfig
    ) -> str:
        lowered = name.lower()
        if lowered in {
            "connection",
            "content-length",
            "host",
            "proxy-connection",
            _HTTP_TE_HEADER,
            "trailer",
            "transfer-encoding",
            "upgrade",
        }:
            raise RuntimeError("Remote MCP child headers are invalid")
        rendered = resolve_runtime_value(
            value,
            sensitive=_sensitive_config_key(name),
            materialized=name in materialized,
            config=config,
        )
        if (
            not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}", name)
            or len(rendered) > 16_384
            or "\r" in rendered
            or "\n" in rendered
        ):
            raise RuntimeError("Remote MCP child headers are invalid")
        return rendered

    @staticmethod
    def _validate_remote_child_headers(
        cfg: dict, config: RuntimeConfig
    ) -> dict[str, str] | None:
        headers = cfg.get("headers")
        if not headers:
            return headers
        if not isinstance(headers, dict) or len(headers) > 64:
            raise RuntimeError("Remote MCP child headers are invalid")
        materialized = (
            set(cfg.get("_runtime_materialized_secret_keys") or [])
            if _runtime_materialized(cfg)
            else set()
        )
        validated_headers: dict[str, str] = {}
        for key, value in headers.items():
            name = str(key)
            validated_headers[name] = ChildTransport._validate_one_remote_header(
                name, value, materialized, config
            )
        return validated_headers

    async def _resolve_actor_exchange_bearer(self, cfg: dict) -> dict[str, str] | None:
        """The one exchange call site of delegated identity (ARBORA-IDENTITY-R028.3).

        An actor-required tool (``requires_actor`` from ``tools/list`` ``_meta``) gets an
        exchanged bearer for the verified acting user; a refusal makes no connector call
        and a process credential never stands in.
        """
        from arbora.access.delegation import resolve_actor_exchange_bearer
        from arbora.security.actor_context import current_actor
        from arbora.security.session import current_session

        needs = cfg.get("requires_actor") is True
        if not needs:
            return None
        session = current_session()
        actor = current_actor() if session is not None else None
        caller = None
        claims = None
        if actor is not None and session is not None:
            caller = SimpleNamespace(
                principal=actor.actor_id,
                tenant=actor.tenant_id,
                principal_kind="user"
                if actor.actor_type.value == "human"
                else "service",
                authenticated=actor.authenticated,
                effective_scopes=frozenset(getattr(session, "scopes", ()) or ()),
                request_id="",
            )
            claims = getattr(self._fleet, "actor_claims", lambda _a: None)(actor)
        return await resolve_actor_exchange_bearer(
            str(cfg.get("name", "")),
            str(cfg.get("tool", "")),
            needs_actor=needs,
            caller=caller,
            claims=claims,
            connector_client_id=str(cfg.get("client_id") or cfg.get("name") or ""),
            issuer=getattr(self._fleet, "actor_issuer", None),
            emit=getattr(self._fleet, "actor_audit", lambda _event: None),
        )

    def _with_forward(
        self, headers: dict[str, str] | None, cfg: dict
    ) -> dict[str, str] | None:
        forward = self._forward_credential_headers(cfg, self._fleet.config)
        return {**(headers or {}), **forward} if forward else headers

    @staticmethod
    def _forward_credential_headers(
        cfg: dict, config: _typing.Any = None
    ) -> dict[str, str]:
        """The bearer bound to this child's audience, for a child that opts in.

        A child declaring ``forward_credential: true`` receives a short-lived
        credential whose audience is its own server name; a call with no
        verified actor refuses before any connection (ARBORA-IDENTITY-R032.2).
        """
        from types import SimpleNamespace

        from arbora.security.forward_credential import (
            attach_forward_credential,
            current_actor_or_none,
            mint_forward_credential,
        )

        if cfg.get("forward_credential") is not True:
            return {}
        credential = mint_forward_credential(
            current_actor_or_none(), str(cfg.get("name", "")), config=config
        )
        carrier = SimpleNamespace(transport=SimpleNamespace(headers={}))
        attach_forward_credential(carrier, credential)
        return dict(carrier.transport.headers)

    async def _reused_account(
        self, cfg: dict, url: str, refused_revision: str | None
    ) -> SignedIn:
        """The one production caller of scoped credential reuse (ARBORA-IDENTITY-R023.2).

        The verified caller reuses the declared owner's account only under an engine grant
        for this agent, connector and purpose; a refusal opens no session.
        """
        from arbora.fleet.remote_oauth_tokens import ProviderDescriptor
        from arbora.security.actor_context import current_actor

        actor = current_actor()
        caller = SimpleNamespace(
            tenant=actor.tenant_id, principal=actor.actor_id, client=actor.actor_id
        )
        descriptor = ProviderDescriptor(**cfg["oauth_provider"])
        found = await self._fleet.credentials.account(
            caller, cfg, url, descriptor, refused_revision=refused_revision
        )
        return SignedIn(found["headers"], found["revision"])

    async def _own_account(
        self, cfg: dict, url: str, refused_revision: str | None
    ) -> SignedIn:
        """The account of the caller; the secret store is asked in a thread.

        It raises when there is none that can be used: no shared credential stands in.
        """
        headers, binding = await asyncio.to_thread(
            partial(
                self._fleet.oauth_brokers.grant,
                cfg,
                url,
                refused_revision=refused_revision,
            )
        )
        _CURRENT_DISCOVERY_BINDING.set(binding)
        return SignedIn(headers, binding.grant_revision)

    async def _sign_in(self, cfg: dict, url: str, *, reuses: bool) -> AccountAuth:
        """What signs the requests of this one call in, with a token that is good now."""
        account = {True: self._reused_account, False: self._own_account}[reuses]
        renew = partial(account, cfg, url)
        first = await renew(None)
        return AccountAuth(str(cfg.get("name", "")), first, renew, running_call())

    async def _apply_remote_child_oauth_grant(
        self,
        cfg: dict,
        url: str,
        headers: dict[str, str] | None,
        policy: ConnectionPolicy = _CONNECTOR_POLICY,
    ) -> tuple[dict[str, str] | None, AccountAuth | None]:
        """The login of the server's class: a connector's, or what an external one declares."""
        grant = {
            True: self._apply_connector_oauth_grant,
            False: self._apply_declared_oauth_grant,
        }[policy.sends_arbora_credentials]
        return await grant(cfg, url, headers, policy)

    async def _apply_connector_oauth_grant(
        self,
        cfg: dict,
        url: str,
        headers: dict[str, str] | None,
        _policy: ConnectionPolicy,
    ) -> tuple[dict[str, str] | None, AccountAuth | None]:
        """A reused account of a declared owner, else the caller's own."""
        if not (cfg.get("credential_owner") and oauth_gated(cfg)):
            return await self._apply_caller_oauth_grant(cfg, url, headers)
        return headers, await self._sign_in(cfg, url, reuses=True)

    async def _apply_declared_oauth_grant(
        self,
        cfg: dict,
        url: str,
        headers: dict[str, str] | None,
        policy: ConnectionPolicy,
    ) -> tuple[dict[str, str] | None, AccountAuth | None]:
        """The one credential an external server may get: the caller's account there.

        A pending server gets none. No actor exchange, forward credential or
        reused owner credential is minted: those are arbora credentials.
        """
        if policy.server_class is not ServerClass.EXTERNAL or not oauth_gated(cfg):
            return headers, None
        return headers, await self._sign_in(cfg, url, reuses=False)

    async def _apply_caller_oauth_grant(
        self, cfg: dict, url: str, headers: dict[str, str] | None
    ) -> tuple[dict[str, str] | None, AccountAuth | None]:
        """What a connector gets of the caller, and the caller's account where it has one."""
        actor_headers = await self._resolve_actor_exchange_bearer(cfg)
        if actor_headers is not None:
            headers = {**(headers or {}), **actor_headers}
        headers = self._with_forward(headers, cfg)
        if not oauth_gated(cfg):
            return headers, None
        return headers, await self._sign_in(cfg, url, reuses=False)

    @staticmethod
    def _resolve_remote_child_tls_trust(
        cfg: dict, stack: contextlib.AsyncExitStack, config: RuntimeConfig
    ) -> _typing.Any:
        from arbora.core.transport import (
            resolve_configured_tls_profile,
        )

        profile_name = str(cfg.get("tls_profile") or "").strip() or None
        profile_ref = str(cfg.get("tls_profile_ref") or "").strip() or None
        trust = resolve_configured_tls_profile(
            "MCP_CHILD",
            profile_name=profile_name,
            profile_ref=profile_ref,
            config=config,
        )
        stack.callback(trust.cleanup)
        if trust.proxy_url:
            raise RuntimeError("Remote MCP child cannot use an inline proxy")
        return trust

    async def _open_remote_child_transport(
        self,
        url: str,
        explicit_transport: str,
        headers: dict[str, str] | None,
        login: AccountAuth | None,
        trust: _typing.Any,
        allowed_private_hosts: list[str],
        stack: contextlib.AsyncExitStack,
        policy: ConnectionPolicy = _CONNECTOR_POLICY,
    ) -> tuple[_typing.Any, _typing.Any]:
        from arbora.core.transport import create_async_http_client

        await require_resolved(url, allowed_private_hosts)

        # release-gate: covered by arbora.fleet.child_transport.ChildTransport._open_one_session

        def _secure_httpx_factory(
            headers: dict[str, str] | None = None,
            timeout: _typing.Any = None,
            auth: _typing.Any = None,
        ):
            return create_async_http_client(
                timeout=timeout or 30.0,
                verify=trust.ssl_context,
                headers=headers,
                auth=auth,
                trust_env=False,
                follow_redirects=False,
                pin_egress=True,
                allowed_private_hosts=allowed_private_hosts,
            )

        # A0 (CONCEPT:MERISTEM-OS.identity.so-jwt-protected-children): authenticate jwt-protected children with the
        # multiplexer's service-account bearer. Opt-in via
        # MCP_CLIENT_AUTH=oidc-client-credentials; never overrides a child's
        # own Authorization header; a mint failure aborts the connection.
        # Use a per-request httpx.Auth (not a frozen header): the child's
        # pooled session is long-lived, so a baked-in short-lived token would
        # expire mid-session and wedge calls on a 401 (CONCEPT:MERISTEM-OS.identity.so-jwt-protected-children).
        #
        # NE-008: an oauth-gated child's authorization model IS the
        # caller's own account at its provider (``login``) -- Arbora's own service-to-child credential
        # is deliberately NOT also computed for it, so the two credential
        # lifetimes (service <-> child, and user <-> provider) are never
        # merged onto the same outbound request.
        _svc_auth: _typing.Any = login
        if not _without_service_credential(login, policy):
            from arbora.security.client_credentials import child_auth

            _svc_auth = child_auth(headers, self._fleet.config)
        # The key goes also to a server without arbora's login (ARBORA-FLEET-R101.48).
        _svc_auth = ListenerKeyAuth(_svc_auth, self._fleet.config)
        use_sse = explicit_transport == "sse" or url.rstrip("/").endswith("/sse")
        if use_sse:
            # D-MTT-1: `_svc_auth` is a local `httpx.Auth` (see
            # `child_auth`'s docstring); `sse_client`'s `auth` param is
            # typed `httpx2.Auth | None` (fastmcp's vendored SDK v2 HTTP
            # client, a distinct package from this repo's own `httpx` —
            # see `arbora/core/httpx_boundary/py`). Coerce at
            # this boundary rather than passing the foreign-typed object
            # straight through.
            from arbora.core.httpx_boundary import coerce_httpx2_auth

            transport = sse_client(
                url,
                headers=headers,
                auth=coerce_httpx2_auth(_svc_auth),
                httpx_client_factory=_secure_httpx_factory,
            )
        else:
            # MCP SDK v2 takes the already-built client instead of
            # headers/auth/httpx_client_factory, so the security-hardened
            # client (pinned TLS trust, DNS-pinned egress, no ambient
            # proxy, no redirects) is constructed here and handed over.
            # It is entered on the stack BEFORE the transport so teardown
            # closes the transport first and the client second; the SDK
            # deliberately does not close a caller-provided client.
            http_client = _secure_httpx_factory(headers=headers, auth=_svc_auth)
            await stack.enter_async_context(http_client)
            transport = streamable_http_client(
                url,
                http_client=http_client,
                max_sse_event_size=_MAX_CHILD_SSE_EVENT_BYTES,
            )
        # streamable-http and sse both yield (read, write); SDK v2 dropped
        # streamable-http's third `get_session_id` element. Take the first
        # two streams either way.
        streams = await stack.enter_async_context(transport)
        return streams[0], streams[1]

    async def _open_remote_child_session_streams(
        self,
        cfg: dict,
        url: str,
        explicit_transport: str,
        stack: contextlib.AsyncExitStack,
        policy: ConnectionPolicy = _CONNECTOR_POLICY,
    ) -> tuple[_typing.Any, _typing.Any]:
        parsed_url = self._validate_remote_child_url(url)
        cfg, settings = probe_config(policy, cfg, self._fleet.config)
        allowed_private_hosts = self._resolve_remote_allowed_private_hosts(
            cfg, parsed_url, url, settings
        )
        headers = self._validate_remote_child_headers(cfg, self._fleet.config)
        headers, login = await self._apply_remote_child_oauth_grant(
            cfg, url, headers, policy
        )
        trust = self._resolve_remote_child_tls_trust(cfg, stack, self._fleet.config)
        return await self._open_remote_child_transport(
            url,
            explicit_transport,
            headers,
            login,
            trust,
            allowed_private_hosts,
            stack,
            policy,
        )

    @staticmethod
    def _local_child_process_config_valid(
        command: str, args: list, configured_env: dict
    ) -> bool:
        return not (
            not 1 <= len(command) <= 4_096
            or "\x00" in command
            or not isinstance(args, list)
            or len(args) > 128
            or not all(
                isinstance(value, str) and len(value) <= 8_192 and "\x00" not in value
                for value in args
            )
            or not isinstance(configured_env, dict)
            or len(configured_env) > 256
        )

    @staticmethod
    def _validate_local_child_command_and_args(
        command: str, cfg: dict, config: RuntimeConfig
    ) -> tuple[str, list, dict]:
        # `command` is guaranteed set here: the earlier guard raises unless
        # `command` or `is_remote` is truthy, and this is the `not is_remote`
        # branch.
        assert command, "unreachable: non-remote server must have a 'command'"
        command = resolve_runtime_value(command, sensitive=False, config=config)
        raw_args = cfg.get("args", [])
        args = (
            [
                resolve_runtime_value(value, sensitive=False, config=config)
                for value in raw_args
            ]
            if isinstance(raw_args, list)
            else raw_args
        )
        configured_env = cfg.get("env") or {}
        if not ChildTransport._local_child_process_config_valid(
            command, args, configured_env
        ):
            raise RuntimeError("Local MCP child process configuration is invalid")
        return command, args, configured_env

    @staticmethod
    def _apply_one_configured_env_var(
        merged_env: dict[str, str],
        raw_key: _typing.Any,
        raw_value: _typing.Any,
        provider_controlled_keys: set[str],
        materialized: set[str],
        config: RuntimeConfig,
    ) -> None:
        key = str(raw_key)
        if key.upper() in (
            _PROVIDER_CHILD_ENV_KEYS
            | provider_controlled_keys
            | {_TASK_DELEGATION_CHANNEL_ENV}
        ):
            raise RuntimeError("MCP child provider environment is parent-controlled")
        value = resolve_runtime_value(
            raw_value,
            sensitive=_sensitive_config_key(key),
            materialized=key in materialized,
            config=config,
        )
        if (
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key)
            or len(value) > 65_536
            or "\x00" in value
        ):
            raise RuntimeError("Local MCP child environment is invalid")
        merged_env[key] = value

    @staticmethod
    def _apply_generation_secret(
        merged_env: dict[str, str], generation_secret: str | None
    ) -> None:
        if generation_secret is not None:
            if not 32 <= len(generation_secret) <= 512:
                raise RuntimeError("Local MCP task channel secret is invalid")
            merged_env[_TASK_DELEGATION_CHANNEL_ENV] = generation_secret

    @staticmethod
    def _build_local_child_environment(
        cfg: dict,
        provider_environment: dict[str, str],
        configured_env: dict,
        generation_secret: str | None,
        config: RuntimeConfig,
    ) -> dict[str, str]:
        # A child receives only execution/runtime trust variables plus the
        # variables explicitly delegated in its own catalog entry. Copying
        # the entire parent environment leaks unrelated fleet credentials.
        provider_controlled_keys = {key.upper() for key in provider_environment}
        merged_env = {
            key: value
            for key, value in inherited_environment().items()
            if key.upper() in _CHILD_ENV_ALLOWLIST
            and key.upper() not in provider_controlled_keys
        }
        merged_env.update(provider_environment)
        materialized = (
            set(cfg.get("_runtime_materialized_secret_keys") or [])
            if _runtime_materialized(cfg)
            else set()
        )
        for raw_key, raw_value in configured_env.items():
            ChildTransport._apply_one_configured_env_var(
                merged_env,
                raw_key,
                raw_value,
                provider_controlled_keys,
                materialized,
                config,
            )
        ChildTransport._apply_generation_secret(merged_env, generation_secret)
        return merged_env

    def _build_class_environment(
        self,
        policy: ConnectionPolicy,
        cfg: dict,
        provider_environment: _typing.Any,
        configured_env: dict,
        generation_secret: str | None,
        stack: contextlib.AsyncExitStack,
    ) -> dict[str, str]:
        """The environment of the server's class: a connector's, or the closed one.

        A child inherits arbora's current folder. No Python child loads a module from it,
        also not one that is started with ``-m`` (ARBORA-FLEET-R101.44).
        """
        build = {
            True: lambda: self._build_local_child_environment(
                cfg,
                provider_environment,
                configured_env,
                generation_secret,
                self._fleet.config,
            ),
            False: lambda: self._build_external_environment(
                cfg, configured_env, stack, self._fleet.config
            ),
        }[policy.server_class is ServerClass.CONNECTOR]
        return build() | {"PYTHONSAFEPATH": "1"}

    @staticmethod
    def _build_external_environment(
        cfg: dict,
        configured_env: dict,
        stack: contextlib.AsyncExitStack,
        config: RuntimeConfig,
    ) -> dict[str, str]:
        """The closed environment of an external stdio server.

        Only the variables its registration declares, a private empty home and
        state tree, and ``PATH``. No allowlisted parent variable, no arbora
        configuration directory, no provider variable and no task-channel
        secret reaches it.
        """
        declared: dict[str, str] = {}
        materialized = (
            set(cfg.get("_runtime_materialized_secret_keys") or [])
            if _runtime_materialized(cfg)
            else set()
        )
        for raw_key, raw_value in configured_env.items():
            ChildTransport._apply_one_configured_env_var(
                declared, raw_key, raw_value, set(), materialized, config
            )
        path = str(inherited_environment().get("PATH") or os.defpath)
        return closed_environment(
            declared, _provider_child_sandbox_environment(stack), path
        )

    @staticmethod
    def _verify_child_runtime_policy_before_spawn(runtime_policy: _typing.Any) -> None:
        if runtime_policy is not None:
            try:
                runtime_policy.verify_before_spawn()
            except Exception:
                logger.warning(
                    "_verify_child_runtime_policy_before_spawn failed", exc_info=True
                )
                raise RuntimeError(
                    "MCP child runtime policy pre-spawn verification failed"
                ) from None

    @staticmethod
    async def _open_stdio_child_transport(
        server_params: _mcp.StdioServerParameters, stack: contextlib.AsyncExitStack
    ) -> tuple[_typing.Any, _typing.Any]:
        # The MCP SDK otherwise forwards a child's raw stderr to the parent
        # process. Import and native-loader failures routinely contain
        # interpreter, checkout, and trust-material locations. The parent
        # already emits bounded transport/error codes, so discard that raw
        # channel and keep the sink alive for the complete child generation.
        child_error_sink = stack.enter_context(
            Path(os.devnull).open("w", encoding="utf-8")
        )
        # release-gate: covered by arbora.fleet.child_transport.ChildTransport._open_one_session
        read_stream, write_stream = await stack.enter_async_context(
            stdio_client(server_params, errlog=child_error_sink)
        )
        return read_stream, write_stream

    async def _open_local_child_session_streams(
        self,
        cfg: dict,
        command: str,
        provider_environment: dict[str, str],
        runtime_policy: _typing.Any,
        generation_secret: str | None,
        stack: contextlib.AsyncExitStack,
        policy: ConnectionPolicy = _CONNECTOR_POLICY,
        voucher_key: str = "",
    ) -> tuple[_typing.Any, _typing.Any]:
        self._admit_command(cfg, policy, runtime_policy)
        command, args, configured_env = self._validate_local_child_command_and_args(
            command, cfg, self._fleet.config
        )
        merged_env = self._build_class_environment(
            policy,
            cfg,
            provider_environment,
            configured_env,
            generation_secret,
            stack,
        )
        server_params = StdioServerParameters(
            command=command,
            args=args,
            env=with_child_key(merged_env, policy, voucher_key),
        )
        self._verify_child_runtime_policy_before_spawn(runtime_policy)
        return await self._open_stdio_child_transport(server_params, stack)

    def _admit_command(
        self, cfg: dict, policy: ConnectionPolicy, runtime_policy: _typing.Any
    ) -> None:
        """No command starts before it is approved (ARBORA-FLEET-R101.33)."""
        if runtime_policy is not None:
            return  # it verifies its own command right before the spawn
        server_name = str(cfg.get("name") or "")
        try:
            admit_command(server_name, cfg, policy, settings=self._fleet.config)
        except ReleaseVerificationError as refusal:
            self.release_refusals[server_name] = refusal.code
            logger.warning(
                "the command of %s was not started: %s", server_name, refusal.code
            )
            raise

    async def _admit_release(
        self,
        server_name: str,
        session: _typing.Any,
        policy: ConnectionPolicy = _CONNECTOR_POLICY,
    ) -> None:
        """Record then verify the release this child serves; a refusal stops the launch.

        A server of another class passes the claim check instead and never
        gains the connector class (ARBORA-FLEET-R101.1).

        The one gate of every child launch and attach (ARBORA-HOST-R037.3): the
        pool, the catalog probe, the proxied and OAuth-gated calls and the fleet
        probe all open their session through :meth:`_open_one_session`.
        """
        from arbora.fleet.release_gate import admit_connection

        try:
            async with asyncio.timeout(RELEASE_ADMISSION_TIMEOUT_S):
                await admit_connection(session, server_name, policy)
        except ReleaseVerificationError as refusal:
            self.release_refusals[server_name] = refusal.code
            logger.warning("MCP child refused by the release gate: %s", refusal.code)
            raise
        self.release_refusals.pop(server_name, None)

    def _note_instructions(self, server_name: str, initialized: _typing.Any) -> None:
        """Keep the instructions a server named in its ``initialize`` result."""
        self._instructions_now()[server_name] = str(
            getattr(initialized, "instructions", None) or ""
        )

    def _instructions_now(self) -> dict[str, str]:
        apart = _PROBED_INSTRUCTIONS.get()
        return self._instructions if apart is None else apart

    @contextlib.contextmanager
    def instructions_apart(self) -> _typing.Iterator[None]:
        """Keep what a server says about itself during one probe with that probe."""
        token = _PROBED_INSTRUCTIONS.set({})
        try:
            yield
        finally:
            _PROBED_INSTRUCTIONS.reset(token)

    def instruction_fields(self, server_name: str) -> dict[str, str]:
        """``{"instructions": text}`` for a server that gave some; empty otherwise.

        The text is never composed into a prompt. It exists so its digest can
        hold the server when it changes (ARBORA-FLEET-R101.3).
        """
        text = self._instructions_now().get(server_name, "")
        return {"instructions": text} if text else {}

    def set_handshake_listener(
        self, listener: _typing.Callable[..., None] | None
    ) -> None:
        """Install the callback that schedules onboarding after a handshake."""
        self._handshake_listener = listener

    async def _announce_handshake(
        self,
        server_name: str,
        session: _typing.Any,
        tools: list[_typing.Any],
        reason: str = "handshake",
    ) -> None:
        """Tell the listener a child handshake completed; never raises.

        Runs after ``initialize`` or ``server/discover`` and ``tools/list``.
        The change signal is a content digest of the served tool, prompt and
        resource lists and of ``connector://resources``, never the serverInfo
        version (ARBORA-FLEET-R041.8). The listener only schedules work off
        this path, so serving is never delayed or failed by onboarding
        (ARBORA-FLEET-R041.7, R041.9).
        """
        await note_withheld_tools(server_name, session)
        listener = self._handshake_listener
        if listener is None:
            return
        try:
            from arbora.fleet.onboarding_service import served_catalog_digest

            # ``server_info`` is set by both an initialize and a discover
            # session; ``initialize_result`` is empty on a discover session.
            info = getattr(session, "server_info", None)
            listener(
                server_name,
                server_version=str(getattr(info, "version", "") or ""),
                digest=await served_catalog_digest(session, tools),
                reason=reason,
            )
        except Exception as exc:
            logger.warning(
                "handshake onboarding not scheduled: %s",
                redact_for_log(exc),
                exc_info=True,
            )

    def _child_message_handler(
        self, server_name: str, holder: list[_typing.Any]
    ) -> MessageHandlerFnT:
        """Re-capture a child whose lists change (ARBORA-FLEET-R041.8).

        A server that advertises ``listChanged`` sends tool, prompt or resource
        list-changed notifications; each one re-digests the child and asks the
        one onboarding pass to run again. A server that sends none is covered
        by the next handshake.
        """
        changed = (
            mcp_types.ToolListChangedNotification,
            mcp_types.PromptListChangedNotification,
            mcp_types.ResourceListChangedNotification,
        )

        async def refresh() -> None:
            session = holder[0] if holder else None
            if session is None:
                return
            try:
                tools = await list_all_tools(session)
                _bounded_tool_catalog(tools)
            except Exception as exc:
                logger.warning(
                    "list_changed refresh of %s failed: %s",
                    server_name,
                    redact_for_log(exc),
                    exc_info=True,
                )
                return
            # ARBORA-FLEET-R070: the new list replaces the served one now,
            # without a restart; the next catalog read re-probes the child.
            self._probe_cache.pop(server_name, None)
            await self._publish_live_tools(server_name, tools)
            await self._announce_handshake(server_name, session, tools, "list_changed")

        async def handler(message: IncomingMessage) -> None:
            if isinstance(message, changed):
                task = asyncio.ensure_future(refresh())
                self._list_changed_tasks.add(task)
                task.add_done_callback(self._list_changed_tasks.discard)

        return handler

    @contextlib.asynccontextmanager
    async def own_session(
        self, server_name: str, cfg: dict, generation_secret: str | None = None
    ) -> _typing.AsyncIterator[ClientSession]:
        """One connection of the caller alone, closed afterwards (ARBORA-FLEET-R021.4)."""
        runtime_cfg, runtime_policy = _prepare_runtime_child_policy(
            cfg, self._fleet.config
        )
        try:
            async with connection_stack(server_name) as stack:
                yield await self._open_one_session(
                    server_name, runtime_cfg, stack, generation_secret
                )
        finally:
            if runtime_policy is not None:
                _close_runtime_child_policy(runtime_policy)

    @names_key_refusal
    async def _open_one_session(
        self,
        server_name: str,
        cfg: dict,
        stack: contextlib.AsyncExitStack,
        generation_secret: str | None = None,
    ) -> ClientSession:
        """Open + initialize ONE ``ClientSession`` for a child (stdio or remote),
        entering its transports on ``stack``. Raises on failure. Shared by
        :meth:`_start_child` (session pool) and :meth:`probe_server` (catalog
        probe) so the transport-construction logic lives in one place."""
        # The class is decided from the registry BEFORE any connection opens,
        # so the credential below is chosen from it (ARBORA-FLEET-R101.5).
        policy = policy_for(server_name)
        of_the_caller = answers_per_person(cfg)
        cfg = admitted_inputs(cfg, policy.server_class)
        command, url, explicit_transport, is_remote = (
            self._resolve_transport_kind_for_child(server_name, cfg)
        )
        initialization_timeout = self._resolve_child_initialization_timeout(cfg)

        (
            provider_environment,
            runtime_policy,
        ) = await self._resolve_child_provider_environment(
            cfg, is_remote, stack, initialization_timeout
        )

        voucher_key = ""
        if is_remote:
            read_stream, write_stream = await self._open_remote_child_session_streams(
                {"name": server_name, **cfg},
                url,
                explicit_transport,
                stack,
                policy,
            )
        else:
            voucher_key = new_key()
            read_stream, write_stream = await self._open_local_child_session_streams(
                {**cfg, "name": server_name},
                command,
                provider_environment,
                runtime_policy,
                generation_secret,
                stack,
                policy,
                voucher_key,
            )

        holder: list[_typing.Any] = []
        session = await stack.enter_async_context(
            ClientSession(
                read_stream,
                write_stream,
                message_handler=self._child_message_handler(server_name, holder),
                # ARBORA-FLEET-R015.2: confirm only a plan-confirmed armed call.
                elicitation_callback=self._fleet.confirmations.answer_elicitation,
            )
        )
        # What a list-changed notice brings is served to everybody, so the connection of
        # one person brings none.
        holder.extend({True: [], False: [session]}[of_the_caller])
        # Cold starts can legitimately exceed 30 seconds on constrained hosts
        # (for example, a Python MCP child importing from a WSL-mounted volume).
        # Keep the handshake bounded, but honor the same per-child connect
        # budget rather than imposing a second, hidden fixed ceiling.
        self._note_instructions(
            server_name,
            await asyncio.wait_for(
                session.initialize(), timeout=initialization_timeout
            ),
        )
        # Before any tool list or call: a connector passes the release gate; any
        # other server must not claim to be one.
        await self._admit_release(server_name, session, policy)
        self._fleet.voucher_keys.keep(session, policy, voucher_key, self._fleet.config)
        # Production capability state is read directly from the live
        # _child_resilience.ChildRuntime session pool. A retired runtime can finish a late
        # reconnect after a catalog epoch changes, so this transport-open path
        # mutates no shared handshake record.
        return session


def _child_transport_is_remote(cfg: dict, config: RuntimeConfig) -> bool | None:
    """Whether one child speaks HTTP; ``None`` when its declaration is invalid.

    A child is remote (HTTP) when it declares a ``url`` or an http/sse
    ``transport``; otherwise it is a local stdio subprocess run via
    ``command``. Either kind loads transparently from the same config.
    """

    command, _, _, is_remote = _child_transport_values(cfg, cfg.get("command"), config)
    if is_remote is None:
        logger.error("MCP child transport declaration is invalid")
        return None
    if not command and not is_remote:
        logger.warning("MCP child has neither command nor URL; skipping")
        return None
    return is_remote


def _child_timeout_admissible(cfg: dict) -> bool:
    """Whether one child's declared call timeout is inside the safety boundary."""

    try:
        timeout = float(cfg.get("timeout", 300.0))
    except (TypeError, ValueError):
        timeout = 0.0
    if not 0.001 <= timeout <= 3_600.0:
        logger.error("MCP child timeout is outside the safety boundary")
        return False
    return True


def _child_pool_size(cfg: dict, is_remote: bool, config: RuntimeConfig) -> int | None:
    """Session-pool sizing (CONCEPT:MERISTEM-ECO.mcp.profile-differences-from-client).

    Remote children may hold N independent connections for parallel in-flight
    calls; stdio children are single-pipe and always keep exactly one session.
    ``None`` means the declaration is outside the safety boundary.
    """

    if not is_remote:
        return 1
    try:
        pool_size = int(cfg.get("pool_size") or config.mcp_child_pool_size)
    except (TypeError, ValueError):
        pool_size = 0
    if not 1 <= pool_size <= 64:
        logger.error("MCP child pool size is outside the safety boundary")
        return None
    return pool_size


def _child_launch_shape(cfg: dict, config: RuntimeConfig) -> tuple[bool, int] | None:
    """``(is_remote, pool_size)`` for one child, or ``None`` when any part of its
    declaration is outside a safety boundary (already logged by the gate that
    rejected it)."""

    is_remote = _child_transport_is_remote(cfg, config)
    if is_remote is None or not _child_timeout_admissible(cfg):
        return None
    pool_size = _child_pool_size(cfg, is_remote, config)
    if pool_size is None:
        return None
    return is_remote, pool_size


def _close_abandoned_provider_projection(
    task: concurrent.futures.Future[_typing.Any],
) -> None:
    """Erase a provider projection that completed after its caller left."""

    if task.cancelled():
        return
    try:
        projection = task.result()
    except Exception:
        logger.debug("Abandoned provider projection failed", exc_info=True)
        return
    projection.close()


def _provider_child_sandbox_environment(
    stack: contextlib.AsyncExitStack,
) -> dict[str, str]:
    """Return a private empty home/XDG tree for one provider child."""

    sandbox = tempfile.TemporaryDirectory(prefix="agent-provider-child-")
    stack.callback(sandbox.cleanup)
    root = Path(sandbox.name)
    roots = {
        "config": root / "config",
        "data": root / "data",
        "state": root / "state",
        "cache": root / "cache",
        "runtime": root / "runtime",
        "temp": root / "temp",
    }
    for path in (root, *roots.values()):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            path.chmod(0o700)
        except OSError:
            logger.debug("Provider sandbox permission update failed", exc_info=True)
    return {
        "HOME": str(root),
        "USERPROFILE": str(root),
        "APPDATA": str(roots["config"]),
        "LOCALAPPDATA": str(roots["data"]),
        "XDG_CONFIG_HOME": str(roots["config"]),
        "XDG_DATA_HOME": str(roots["data"]),
        "XDG_STATE_HOME": str(roots["state"]),
        "XDG_CACHE_HOME": str(roots["cache"]),
        "XDG_RUNTIME_DIR": str(roots["runtime"]),
        "ARBORA_CONFIG_DIR": str(roots["config"]),
        "ARBORA_DATA_DIR": str(roots["data"]),
        "ARBORA_CACHE_DIR": str(roots["cache"]),
        "TEMP": str(roots["temp"]),
        "TMP": str(roots["temp"]),
    }
