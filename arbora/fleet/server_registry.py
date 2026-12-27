"""The registry of record for fleet servers (ARBORA-FLEET-R101.10, R101.11).

One registration per server, kept in the engine as a ``FleetServerRegistration``
node under the id ``fleet-server:<name>``. A running arbora registers, updates,
disables, admits and removes a server through served operations; no file edit,
restart or redeploy is involved. ``mcp_config.json`` only seeds the registry:
:meth:`ServerRegistry.seed` uses the engine's create-if-absent write, so a seed
never overwrites a run-time change, and a removed server keeps a tombstone so
the seed cannot bring it back.

arbora holds no policy table. :class:`ServerRegistryView` is a read-through
copy of the engine records, refreshed from the engine on every write and every
onboarding pass; the engine stays the record.

Medulla 3.3.5 has no typed method for this record. The engine's ``RegisterServer``
holds only a name, URL, transport and desired state, so the declared auth, the
allowed private host, the command, the class and the approved definitions travel
in a generic node written with ``CreateNodeIfAbsent`` and changed with
``CompareAndSetNodeFields``. There is also no ``DeregisterServer`` method, so a
removal is a tombstone (``desired`` = ``removed``).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import Any, Literal
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
)

from arbora.api.domain.fleet.admission_models import canonical_digest
from arbora.core.settings import RuntimeConfig
from arbora.fleet.admission import Facts
from arbora.fleet.declared_addresses import (
    LOST_FIELDS,
    REFERENCE_HINT,
    declares,
    undeclared_inputs,
)
from arbora.fleet.reachable_address import ALLOW_HOST, resolved_fault
from arbora.security.own_secrets import names_own_secret
from arbora.security.service_addresses import bind_address_rule
from arbora.unique_records import create_record

logger = logging.getLogger("arbora.fleet.server_registry")

__all__ = [
    "RESERVED_SERVER_NAMES",
    "DeclaredAuth",
    "RegistryRefused",
    "ServerRegistration",
    "ServerRegistry",
    "ServerRegistryView",
    "install_registry_view",
    "note_record_refusal",
    "record_refusal",
    "registration_digest",
    "registration_node",
    "registry_view",
]

REGISTRATION_LABEL = "FleetServerRegistration"
EVENT_LABEL = "FleetServerRegistrationEvent"

#: Why a hold starts without a report of the connector.
HOLD_NEW_ENDPOINT = "endpoint changed"
HOLD_NEW_SERVER = "registered again"

Kind = Literal["connector", "external", "pending"]
Desired = Literal["enabled", "disabled", "removed"]

_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
#: The settings with which a connector decides whether an approval is real.
_APPROVAL_ENV = re.compile(r"(?i)CONNECTOR_APPROVAL_|SCION_ALLOW_DESTRUCTIVE$")
_REF = re.compile(r"^(?:env|vault|secret)://[A-Za-z0-9][A-Za-z0-9_./#-]{0,511}$")
_HEADER = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}$")
_HOST = re.compile(r"^[A-Za-z0-9.:\[\]-]{1,255}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_EFFECTS = frozenset({"read", "write", "destructive", "admin"})
_SENSITIVE = re.compile(
    r"(?i)(token|secret|password|passwd|credential|api[-_]?key|auth)"
)

#: Names no registration may take: they name arbora itself.
RESERVED_SERVER_NAMES = frozenset({"arbora", "mcp-multiplexer"})


class RegistryRefused(Exception):
    """A registry refusal carrying its closed code."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DeclaredAuth(_Closed):
    """What the operator declares arbora sends to this one server.

    ``none`` is valid and explicit. A header or OAuth declaration names a
    secret reference, never a secret value.
    """

    kind: Literal["none", "header", "oauth"] = "none"
    header: str | None = None
    secret_ref: str | None = None
    oauth_provider: dict[str, Any] | None = None

    def model_post_init(self, _context: Any, /) -> None:
        _AUTH_CHECKS[self.kind](self)


def _check_auth_none(auth: DeclaredAuth) -> None:
    if auth.header or auth.secret_ref or auth.oauth_provider:
        raise ValueError("auth none carries no header, reference or provider")


def _check_auth_header(auth: DeclaredAuth) -> None:
    named = auth.header and _HEADER.fullmatch(auth.header)
    referenced = auth.secret_ref and _REF.fullmatch(auth.secret_ref)
    if not (named and referenced):
        raise ValueError("header auth needs a header name and a secret reference")


def _check_auth_oauth(auth: DeclaredAuth) -> None:
    if not auth.oauth_provider:
        raise ValueError("oauth auth needs a provider declaration")


_AUTH_CHECKS: Mapping[str, Callable[[DeclaredAuth], None]] = MappingProxyType(
    {
        "none": _check_auth_none,
        "header": _check_auth_header,
        "oauth": _check_auth_oauth,
    }
)


def _login_of(auth: DeclaredAuth) -> dict[str, Any]:
    if auth.kind == "oauth":
        return {"oauth_provider": dict(auth.oauth_provider or {})}
    if auth.kind == "header" and auth.header and auth.secret_ref:
        return {"headers": {auth.header: auth.secret_ref}}
    return {}


class ServerRegistration(_Closed):
    """One server as the engine records it."""

    name: str
    transport: Literal["streamable-http", "sse", "stdio"] = "streamable-http"
    url: str = ""
    command: str = ""
    args: tuple[str, ...] = ()
    #: Environment names to values; a sensitive name must hold a reference.
    env: dict[str, str] = Field(default_factory=dict)
    auth: DeclaredAuth = Field(default_factory=DeclaredAuth)
    #: The setting with the key that the server asks of every caller, as a reference
    #: (ARBORA-FLEET-R101.48).
    listener_key_ref: str = ""
    #: The setting with the key that signs the approvals of its calls, as a reference
    #: (ARBORA-FLEET-R103.5). A child process gets a new key at each start instead.
    voucher_key_ref: str = ""
    #: The private hosts this one server may reach; empty keeps the protection.
    allowed_private_hosts: tuple[str, ...] = ()
    kind: Kind = "pending"
    #: Approved effect of each external tool; a tool not named is a write.
    effects: dict[str, str] = Field(default_factory=dict)
    #: Approved definition digests by item key (``tool:<name>``).
    approved: dict[str, str] = Field(default_factory=dict)
    #: The definitions that an administrator confirmed for everybody, of a server that
    #: tells its tools only to one person at a time (ARBORA-IDENTITY-R059.8).
    definitions: tuple[dict[str, Any], ...] = ()
    #: The external tools an operator allows in unattended runs.
    unattended: tuple[str, ...] = ()
    desired: Desired = "enabled"
    revision: int = 1
    approved_by: str = ""
    #: The digest of the endpoint a person approved: the command that may start, or
    #: the private address a pending server may be probed at (ARBORA-FLEET-R101.33).
    endpoint_approved: str = Field(default="", max_length=128)
    endpoint_approved_by: str = Field(default="", max_length=512)
    #: Seed inputs that were not taken because they held a literal secret
    #: (``env:NAME`` or ``header:NAME``). Names only, never a value.
    refused: tuple[str, ...] = ()
    #: Who last decided this record: the seed at boot, or a person. A record with no
    #: origin is doubtful, so the seed treats it like a person's (ARBORA-FLEET-R101.17).
    origin: Literal["", "seed", "operator"] = ""
    #: The package a connector of the seed must serve its release evidence for.
    package: str = ""
    #: Whether the fleet file named this server when the record was written. Such a
    #: record gives no rights once its entry is gone (ARBORA-FLEET-R101.32).
    configured: bool = False
    #: Whether a proven pack of this connector was imported; ``effects`` holds its tools.
    has_pack: bool = False
    #: The scopes that pack asks of a caller. None: not recorded, so the connector is
    #: not served until the engine catalog is read (ARBORA-FLEET-R101.27).
    pack_scopes: tuple[str, ...] | None = None
    #: The release that this pack came from, as the digest of its evidence, and the digest
    #: of the pack in the engine. Empty unless both were read back together with the
    #: effects; the next start then asks for the release first (ARBORA-FLEET-R101.30.2).
    pack_release: str = Field(default="", max_length=128)
    pack_digest: str = Field(default="", max_length=128)
    #: Who may read the records of this server's sources, as somebody set it. Empty: the
    #: default holds (ARBORA-OPS-R020.6.11).
    readers: tuple[str, ...] = ()
    #: Who may change something there, where arbora uses one login for everybody. Empty:
    #: the default holds (ARBORA-IDENTITY-R047).
    writers: tuple[str, ...] = ()
    #: Whose system it works at, as an administrator set it for this address. Empty: the
    #: declaration of the connector says it (ARBORA-FLEET-R101.58).
    system: Literal["", "own", "outside"] = ""
    #: Why the release of this connector does not fit, as the last check at this address
    #: found (ARBORA-FLEET-R101.42). No process serves it until a new check or a person
    #: ends that.
    proof_failed: str = Field(default="", max_length=128)
    #: The person who connected this server. A record from before names nobody.
    connected_by: str = Field(default="", max_length=512)
    #: The connection fields that the fleet file named when the record was written, so a
    #: start without that entry does not run the server without them (R101.60).
    settings: tuple[str, ...] = ()
    #: Their values. Only the fleet file gives them: no record holds them, and no request
    #: can name them.
    _connection: dict[str, Any] | None = PrivateAttr(default=None)

    @field_validator("readers", "writers")
    @classmethod
    def _readers_valid(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        from arbora.api.domain.ingest.source_readers import checked_readers

        return checked_readers(value) if value else ()

    #: Why no call of this connector is judged by the connector (ARBORA-OPS-R867.6):
    #: the tool and the effect it reported without the approval it needed, a new
    #: endpoint, or a new server under the name. A person releases it.
    by_call_hold: str = Field(default="", max_length=512)

    @field_validator("name")
    @classmethod
    def _name_valid(cls, value: str) -> str:
        if not _NAME.fullmatch(value):
            raise ValueError("server name is invalid")
        return value

    def model_post_init(self, _context: Any, /) -> None:
        for check in (
            _check_endpoint,
            _check_bounds,
            _check_hosts,
            _check_env,
            _check_effects,
            _check_named_keys,
        ):
            check(self)

    def facts(self) -> Facts:
        """What this record says about the use of the server."""
        return Facts(
            removed=self.desired == "removed",
            switched_off=self.desired == "disabled",
            release=self.proof_failed,
            missing=undeclared_inputs(self.child_config()),
        )

    @property
    def wanted(self) -> bool:
        """Whether arbora connects to the server at all, also to check its release."""
        return self.desired == "enabled"

    def with_connection(self, given: Mapping[str, Any]) -> ServerRegistration:
        """The same server with the connection fields of its entry in the fleet file."""
        found = self.model_copy(update={"settings": tuple(sorted(given))})
        found._connection = dict(given)
        return found

    def connected_as(self, named: ServerRegistration) -> ServerRegistration:
        """The same server with what the fleet file says about its connection now."""
        found = self.model_copy()
        found._connection = named._connection
        return found

    def _connection_fields(self) -> dict[str, Any]:
        """What the fleet file gives the connection, or the names of what is lost."""
        if self._connection is not None:
            return self._connection
        return {LOST_FIELDS: list(self.settings)} if self.settings else {}

    @property
    def holds_secrets(self) -> bool:
        """Whether the fleet file says so; a word that was lost with its entry still counts."""
        fields = self._connection_fields()
        lost = fields.get(LOST_FIELDS, ())
        return fields.get("holds_secrets") is True or "holds_secrets" in lost

    def child_config(self) -> dict[str, Any]:
        """The declaration the child transport opens; it holds no secret value."""
        cfg: dict[str, Any] = {**self._connection_fields(), "name": self.name}
        if self.transport == "stdio":
            cfg["command"] = self.command
            cfg["args"] = list(self.args)
            if self.env:
                cfg["env"] = dict(self.env)
        else:
            cfg["url"] = self.url
            cfg["transport"] = self.transport
            if self.allowed_private_hosts:
                cfg["allowed_private_hosts"] = list(self.allowed_private_hosts)
            cfg |= _named_keys(self)
            cfg |= _login_of(self.auth)
        if not self.wanted:
            cfg["disabled"] = True
        return cfg

    def endpoint_fields(self) -> tuple[Any, ...]:
        """The fields whose change voids an external approval."""
        return (
            self.transport,
            self.url,
            self.command,
            self.args,
            tuple(sorted(self.env.items())),
            # The record holds sorted names, the fleet file those of its author.
            json.dumps(self.auth.model_dump(mode="json"), sort_keys=True),
            self.allowed_private_hosts,
            self.listener_key_ref,
            self.voucher_key_ref,
        )


#: The keys that a server with a url shares with arbora, each named by a reference.
_KEY_FIELDS = ("listener_key_ref", "voucher_key_ref")


def _named_keys(registration: ServerRegistration) -> dict[str, str]:
    named = {field: str(getattr(registration, field)) for field in _KEY_FIELDS}
    return {field: reference for field, reference in named.items() if reference}


def _check_named_keys(registration: ServerRegistration) -> None:
    for field, named in _named_keys(registration).items():
        if not (registration.url and _REF.fullmatch(named)):
            raise ValueError(f"{field} is a reference, for a server with a url")


def _after_new_endpoint(current: ServerRegistration) -> dict[str, Any]:
    """What a changed endpoint, command or auth ends."""
    unapproved = {"endpoint_approved": "", "endpoint_approved_by": ""}
    if current.kind == "external":
        return {
            "kind": "pending",
            "approved": {},
            "effects": {},
            "definitions": (),
            **unapproved,
        }
    return unapproved


def _hold(current: ServerRegistration, kind: Kind, reason: str) -> str:
    """The hold of a connector that changed; the first reason stays."""
    return current.by_call_hold or (reason if kind == "connector" else "")


def _check_endpoint(registration: ServerRegistration) -> None:
    if registration.transport == "stdio":
        if not registration.command or registration.url:
            raise ValueError("a stdio server needs a command and no url")
    elif not registration.url or registration.command or registration.args:
        raise ValueError("a remote server needs a url and no command")


def _check_bounds(registration: ServerRegistration) -> None:
    if len(registration.command) > 4096 or len(registration.args) > 128:
        raise ValueError("command or arguments exceed their bounds")


def _check_hosts(registration: ServerRegistration) -> None:
    for host in registration.allowed_private_hosts:
        if not _HOST.fullmatch(host) or "*" in host:
            raise ValueError("an allowed private host must be one exact host")


def _check_approval_env(registration: ServerRegistration) -> None:
    """How a connector checks an approval is set in the fleet file, by no operation."""
    if any(map(_APPROVAL_ENV.match, registration.env)):
        raise RegistryRefused(
            "REGISTRATION_INVALID", "only the deployment sets approval settings"
        )


def _check_env(registration: ServerRegistration) -> None:
    for key, value in registration.env.items():
        if not _ENV_NAME.fullmatch(key):
            raise ValueError("environment name is invalid")
        if _SENSITIVE.search(key) and not _REF.fullmatch(value):
            raise ValueError(
                f"{key}: a sensitive environment value must be a reference"
            )


def _check_effects(registration: ServerRegistration) -> None:
    if any(effect not in _EFFECTS for effect in registration.effects.values()):
        raise ValueError("effect is invalid")


#: What ``update`` never changes: a person's approval has its own operation.
_NOT_UPDATABLE = frozenset(
    {"name", "kind", "revision", "endpoint_approved", "endpoint_approved_by"}
)
_KEPT_WHEN_SET = frozenset(
    {"endpoint_approved", "endpoint_approved_by", "by_call_hold"}
)


def _record_fields(registration: ServerRegistration) -> dict[str, Any]:
    """The stored fields; an endpoint approval or a hold only while there is one."""
    fields = registration.model_dump(mode="json")
    for name in _empty(_KEPT_WHEN_SET, fields):
        del fields[name]
    return fields


def _empty(names: Collection[str], fields: Mapping[str, Any]) -> list[str]:
    return [name for name in names if not fields[name]]


def registration_digest(registration: ServerRegistration) -> str:
    return canonical_digest(_record_fields(registration))


def registration_node(name: str) -> str:
    """The engine's id of the registration of one server."""
    return f"fleet-server:{name}"


def _encode(registration: ServerRegistration) -> str:
    return json.dumps(_record_fields(registration), sort_keys=True)


def _content(body: Any) -> str:
    if not isinstance(body, str):
        raise ValueError("a server record has no content")
    return body


def _decode(body: str) -> ServerRegistration:
    return ServerRegistration.model_validate(json.loads(body))


def _given(**fields: Any) -> dict[str, Any]:
    """The fields that somebody stated."""
    return {name: value for name, value in fields.items() if value is not None}


class ServerRegistryView:
    """A read-through copy of the engine records, by server name.

    Held in memory so the transport can pick a credential before it connects.
    It is replaced whole from the engine and updated by every registry write.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_name: dict[str, ServerRegistration] = {}
        self.loaded = False
        #: Whether the engine takes these records from arbora's own process only. Without
        #: that a stored approval proves nothing (ARBORA-FLEET-R101.33).
        self.protected = False
        #: The settings of the host that reads the records, for what the status says.
        self.settings: RuntimeConfig | None = None
        #: What keeps the fleet from its full state, by source, for the operator
        #: (ARBORA-FLEET-R101.18). Readiness and ``fleet.status`` report it.
        self.faults: dict[str, str] = {}
        #: The servers whose listener key is refused or missing, with the code.
        self.listener_keys: dict[str, str] = {}
        #: Why the release of a server can not be recorded, in words (ARBORA-HOST-R037.7).
        self.record_refused: dict[str, str] = {}
        #: The pending servers that answered nothing without a sign-in (R101.61).
        self.asks_for_a_sign_in: set[str] = set()
        #: The digest of each refused key, to notice when it was replaced.
        self.refused_keys: dict[str, bytes] = {}
        #: The tools that a connector says it does not serve, and why (R101.50).
        self.withheld: dict[str, str] = {}
        #: The private hosts that the deployment lets arbora reach; ``None``: not known,
        #: so no address is judged before the connection (ARBORA-FLEET-R101.49).
        self.private_hosts: tuple[str, ...] | None = None
        #: The servers whose name led to a private address when arbora looked last, each
        #: with the address and the named hosts that this counts for (R101.49).
        self.leads_inside: dict[str, tuple[str, tuple[str, ...]]] = {}
        #: The package whose release each server proved, in the form of the package index.
        self.proven_packages: dict[str, str] = {}
        #: The recorded servers of the fleet file that it names no longer.
        self.gone: frozenset[str] = frozenset()
        #: What the connectors declare, for the marks that come from it (R101.58).
        self.declarations: Any = None

    def replace(self, registrations: tuple[ServerRegistration, ...]) -> None:
        with self._lock:
            self._by_name = {r.name: self._same_or(r) for r in registrations}
            self.loaded = True

    def _same_or(self, registration: ServerRegistration) -> ServerRegistration:
        """The kept record when it is equal in every field, else the new one.

        What is made from a record is kept as long as the record is the same object
        (ARBORA-HOST-R053.5). Called with the lock held.
        """
        kept = self._by_name.get(registration.name)
        return kept if kept == registration else registration

    def take(self, name: str, stored: ServerRegistration | None) -> None:
        """Follow the engine's record of one server; ``None`` when it holds none."""
        with self._lock:
            if stored is None:
                self._by_name.pop(name, None)
            else:
                self._by_name[name] = self._same_or(stored)

    def put(self, registration: ServerRegistration) -> None:
        """Take a new record; its server may be tried again with its key."""
        self.listener_keys.pop(registration.name, None)
        self.asks_for_a_sign_in.discard(registration.name)
        self.withheld.pop(registration.name, None)
        self.record_refused.pop(registration.name, None)
        with self._lock:
            self._by_name[registration.name] = registration

    def get(self, name: str) -> ServerRegistration | None:
        with self._lock:
            found = self._by_name.get(name)
        return None if found is None or found.desired == "removed" else found

    def drop_unnamed(self, raw_catalog: dict[str, Any]) -> None:
        """Take a server out of the engine's catalog that a person removed."""
        with self._lock:
            records = tuple(self._by_name.values())
        for name in (r.name for r in records if r.desired == "removed"):
            raw_catalog.pop(name, None)

    def snapshot(self) -> tuple[ServerRegistration, ...]:
        with self._lock:
            return tuple(
                r for _, r in sorted(self._by_name.items()) if r.desired != "removed"
            )


_installed: ServerRegistryView | None = None


def install_registry_view(view: ServerRegistryView | None) -> None:
    """Install the process's registry view; ``None`` removes it.

    It sets the rule of ARBORA-FLEET-R101.21 too, for a process that bound none.
    """
    global _installed
    bind_address_rule(declares)
    _installed = view


def registry_view() -> ServerRegistryView | None:
    """The process's registry view, or ``None`` when no registry is bound."""
    return _installed


def note_record_refusal(server: str, why: str = "") -> None:
    """Keep for the status why the release of a server can not be recorded; empty: it can."""
    view = registry_view()
    if view is None:
        return
    view.record_refused.pop(server, None)
    if why:
        view.record_refused[server] = why


def note_proven_package(server: str, package: str) -> None:
    """Keep which package a server is, once its release has been verified."""
    view = registry_view()
    if view is not None:
        view.proven_packages[server] = _package_name(package)


def server_of_package(package: str) -> str | None:
    """The server that proved to be ``package``; ``None`` when none did.

    A name alone proves nothing, so a server that only carries the name does not count.
    The first name counts where two servers serve one package.
    """
    view = registry_view()
    if view is None:
        return None
    wanted = _package_name(package)
    known = {item.name for item in view.snapshot()}
    proven = sorted(
        name for name, made in dict(view.proven_packages).items() if made == wanted
    )
    return next((name for name in proven if name in known), None)


def package_of_server(server: str) -> str:
    """The package that ``server`` proved to be, or its own name while none is proven."""
    view = registry_view()
    proven = {} if view is None else view.proven_packages
    return proven.get(server, server)


def packages_of(servers: Iterable[str]) -> set[str]:
    """The packages of ``servers``: a use case names a package, a server can differ."""
    return set(map(package_of_server, servers))


def by_package(of_servers: Mapping[str, Any]) -> dict[str, Any]:
    """``of_servers`` with the package of each server as its key."""
    return {package_of_server(name): value for name, value in of_servers.items()}


def record_refusal(server: str) -> dict[str, str]:
    """The field ``record_refused`` for the status of a server; empty without a refusal."""
    view = registry_view()
    why = view.record_refused.get(server, "") if view is not None else ""
    return {"record_refused": why} if why else {}


def registered_names() -> frozenset[str]:
    """Every server that the registry knows, also one that is switched off."""
    view = registry_view()
    return frozenset(item.name for item in view.snapshot()) if view else frozenset()


class ServerRegistry:
    """The engine-backed registry: every write is a create or a compare-and-set."""

    def __init__(
        self,
        engine: Any,
        view: ServerRegistryView,
        *,
        config: RuntimeConfig,
        reserved: Callable[[], frozenset[str]] = lambda: frozenset(),
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._engine = engine
        self._view = view
        view.settings = config
        self._config = config
        self._reserved = reserved
        self._clock = clock

    # -- reads ---------------------------------------------------------

    def _rows(self, name: str | None = None) -> list[Mapping[str, Any]]:
        """The records that arbora's own process wrote, all or of one server.

        The engine marks a node with its owner when anybody but its System identity
        creates it. Such a record is none of arbora's: it is not read, whatever it says.
        """
        where = "" if name is None else " {name: $name}"
        rows = self._engine.query_cypher(
            f"MATCH (n:{REGISTRATION_LABEL}{where}) RETURN n.id AS id, n.name AS name, "
            "n.body_json AS body, n._owner AS owner, n._owner_id AS owner_id",
            {} if name is None else {"name": name},
        )
        found = [row for row in rows or () if isinstance(row, Mapping)]
        # Without a sign-in there is one user, who owns every record.
        one_user = self._config.arbora_auth_mode == "none"
        return found if one_user else _without_foreign(found)

    def _read_protection(self) -> None:
        if not self._view.protected:
            self._view.protected = self._engine.protects_records(REGISTRATION_LABEL)

    def load(self) -> tuple[ServerRegistration, ...]:
        """Read every record from the engine and refresh the view."""
        self._read_protection()
        found: list[ServerRegistration] = []
        for row in self._rows():
            body = row.get("body")
            if not isinstance(body, str):
                continue
            try:
                found.append(_decode(body))
            except (ValueError, ValidationError):
                continue  # one unreadable record never hides the others
        self._view.replace(tuple(found))
        return self._view.snapshot()

    def get(self, name: str) -> ServerRegistration | None:
        """The registration of one server, as the engine records it now.

        A record that another process deleted is not found, and its server ends here.
        """
        self._view.take(name, self._stored(name))
        return self._view.get(name)

    def _stored(self, name: str) -> ServerRegistration | None:
        """The record alone, as the engine holds it.

        Raises:
            ValueError: there is a record and nobody can read it.
        """
        rows = self._rows(name)
        return _decode(_content(rows[0]["body"])) if rows else None

    # -- writes --------------------------------------------------------

    def register(
        self, registration: ServerRegistration, *, actor: str
    ) -> ServerRegistration:
        """Create a registration, or revive a removed one; an existing one refuses."""
        self._check_name(registration.name)
        _check_references(registration, self._config)
        _check_address(registration, self._config)
        existing = self._record(registration.name)
        fresh = registration.model_copy(
            update={
                "revision": 1,
                "desired": "enabled",
                "origin": "operator",
                "connected_by": actor,
            }
        )
        if existing is None:
            if not create_record(
                self._engine,
                registration_node(fresh.name),
                REGISTRATION_LABEL,
                self._props(fresh, actor),
            ):
                raise RegistryRefused("SERVER_EXISTS", fresh.name)
        elif existing.desired != "removed":
            raise RegistryRefused("SERVER_EXISTS", fresh.name)
        else:
            # A name that is registered again can stand for another server.
            fresh = fresh.model_copy(
                update={
                    "revision": existing.revision + 1,
                    "by_call_hold": _hold(existing, fresh.kind, HOLD_NEW_SERVER),
                }
            )
            self._swap(existing, fresh, actor)
        return self._finish("register", fresh, actor)

    def update(
        self, name: str, changes: Mapping[str, Any], *, actor: str
    ) -> ServerRegistration:
        """Change a registration; a new endpoint or auth voids the trust in the old one."""
        current = self._require(name)
        fixed = sorted(_NOT_UPDATABLE.intersection(changes))
        if fixed:
            raise RegistryRefused("FIELD_NOT_UPDATABLE", ", ".join(fixed))
        merged = {**current.model_dump(), **{k: v for k, v in changes.items()}}
        merged["refused"] = _still_refused(current, changes)
        try:
            candidate = ServerRegistration.model_validate(merged)
        except (ValueError, ValidationError) as exc:
            raise RegistryRefused("REGISTRATION_INVALID", str(exc)[:200]) from exc
        _check_references(candidate, self._config)
        _check_moved(candidate, current, self._config)
        candidate = _without_old_words(candidate, current)
        nxt = candidate.model_copy(
            update={"revision": current.revision + 1, "origin": "operator"}
        )
        self._swap(current, nxt, actor)
        return self._finish("update", nxt, actor)

    def set_desired(
        self, name: str, desired: Desired, *, actor: str
    ) -> ServerRegistration:
        current = self._require(name)
        nxt = current.model_copy(
            update={
                "desired": desired,
                "revision": current.revision + 1,
                "origin": "operator",
                "proof_failed": _left_failure(current, desired),
            }
        )
        self._swap(current, nxt, actor)
        action = {"enabled": "enable", "disabled": "disable", "removed": "remove"}[
            desired
        ]
        return self._finish(action, nxt, actor)

    def set_readers(
        self,
        name: str,
        readers: tuple[str, ...],
        *,
        revision: int,
        actor: str,
        writers: tuple[str, ...] | None = None,
    ) -> ServerRegistration:
        """Change only who reads and, when they are given, who changes something there.

        ``revision`` is the record whose owner and readers the caller checked.
        """
        lists = _given(readers=readers, writers=writers)
        return self._set("readers", lists, self._at(name, revision), actor)

    def set_system(
        self, name: str, system: str, *, revision: int, actor: str
    ) -> ServerRegistration:
        """Change only whose system the server works at (ARBORA-FLEET-R101.58)."""
        value = {"system": system}
        return self._set("system", value, self._at(name, revision), actor)

    def _set(
        self,
        action: str,
        fields: Mapping[str, Any],
        current: ServerRegistration,
        actor: str,
    ) -> ServerRegistration:
        """Write some fields of a record. Validated again: ``model_copy`` checks nothing."""
        changed = {**fields, "revision": current.revision + 1}
        nxt = ServerRegistration.model_validate({**current.model_dump(), **changed})
        self._swap(current, nxt, actor)
        return self._finish(action, nxt, actor)

    def approve_endpoint(
        self, name: str, digest: str, *, actor: str
    ) -> ServerRegistration:
        """Record a person's approval of exactly the endpoint they saw."""
        from arbora.fleet.launch_gate import endpoint_digest

        current = self._require(name)
        if digest != endpoint_digest(current):
            raise RegistryRefused("ENDPOINT_CHANGED", name)
        nxt = current.model_copy(
            update={
                "endpoint_approved": digest,
                "endpoint_approved_by": actor,
                "revision": current.revision + 1,
            }
        )
        self._swap(current, nxt, actor)
        return self._finish("approve_endpoint", nxt, actor)

    def set_by_call_hold(
        self, name: str, reason: str, *, actor: str
    ) -> ServerRegistration:
        """Hold a connector's judgement of its own calls, or release the hold with ``""``."""
        current = self._require(name)
        if bool(current.by_call_hold) == bool(reason):
            # The first reason stays until a person releases the hold. Another
            # process may have written it, so this process takes it over here.
            self._view.put(current)
            return current
        nxt = current.model_copy(
            update={
                "by_call_hold": reason[:512],
                "revision": current.revision + 1,
            }
        )
        self._swap(current, nxt, actor)
        action = "effect_hold" if reason else "effect_hold_released"
        return self._finish(action, nxt, actor)

    def admit_external(
        self,
        name: str,
        *,
        approved: Mapping[str, str],
        effects: Mapping[str, str],
        unattended: tuple[str, ...],
        actor: str,
        definitions: tuple[dict[str, Any], ...] = (),
    ) -> ServerRegistration:
        """Record the operator's approval of one server as external.

        A server registered as a connector never becomes external:
        ``SERVER_CLASS_CONFLICT``.
        """
        current = self._require(name)
        if current.kind == "connector":
            raise RegistryRefused("SERVER_CLASS_CONFLICT", name)
        nxt = current.model_copy(
            update={
                "kind": "external",
                "approved": dict(approved),
                "effects": dict(effects),
                "definitions": definitions,
                "unattended": unattended,
                "approved_by": actor,
                "origin": "operator",
                "revision": current.revision + 1,
            }
        )
        self._swap(current, nxt, actor)
        return self._finish("admit", nxt, actor)

    def confirm_connector(
        self,
        name: str,
        *,
        approved: Mapping[str, str],
        effects: Mapping[str, str],
        actor: str,
        definitions: tuple[dict[str, Any], ...] = (),
    ) -> ServerRegistration:
        """Record the tools and effects a person confirmed for a connector without a pack."""
        current = self._require(name)
        if current.kind != "connector" or current.has_pack:
            raise RegistryRefused("SERVER_CLASS_CONFLICT", name)
        nxt = current.model_copy(
            update={
                "approved": dict(approved),
                "effects": dict(effects),
                "definitions": definitions,
                "approved_by": actor,
                "origin": "operator",
                "revision": current.revision + 1,
            }
        )
        self._swap(current, nxt, actor)
        return self._finish("confirm", nxt, actor)

    def seed(
        self,
        entries: Mapping[str, Any],
        *,
        connectors: frozenset[str],
        packages: Mapping[str, str] | None = None,
        actor: str = "seed",
    ) -> tuple[str, ...]:
        """Create a registration for each file entry the registry lacks.

        An entry is a connector when the caller knows it as one (``connectors``), or
        when ``packages``, the manifest's package of each server, names the same
        package as the entry's own ``package`` key. Any other entry is pending.

        An existing record is never overwritten, with one exception: a pending record
        that only a seed wrote becomes the connector the manifest now names
        (ARBORA-FLEET-R101.17). A person's record and a removed one stay.
        """
        changed = [
            registration.name
            for registration in _file_registrations(entries, connectors, packages or {})
            if self._seed_one(registration, actor)
        ]
        if changed:
            self.load()
        return tuple(changed)

    def _seed_one(self, fresh: ServerRegistration, actor: str) -> bool:
        """Create the record, or correct what a former seed could not know.

        The record is read first. The engine keeps the key of the first create, and a
        second create of the same node with a new time is a conflict, not a no-op.
        """
        current = self._record(fresh.name)
        if current is None:
            created = create_record(
                self._engine,
                registration_node(fresh.name),
                REGISTRATION_LABEL,
                self._props(fresh, actor),
            )
            if created:
                self._event("seed", fresh, actor)
                _log_refused(fresh)
            return created
        if not fresh.package or (current.kind, current.origin) != ("pending", "seed"):
            return False
        nxt = fresh.model_copy(update={"revision": current.revision + 1})
        self._swap(current, nxt, actor)
        self._event("seed", nxt, actor)
        return True

    # -- internals -----------------------------------------------------

    def recorded(self, name: str) -> ServerRegistration | None:
        """The record the engine holds now, without a refresh of the view."""
        return self._record(name)

    def _check_name(self, name: str) -> None:
        if name in RESERVED_SERVER_NAMES or name in self._reserved():
            raise RegistryRefused("SERVER_NAME_RESERVED", name)

    def _record(self, name: str) -> ServerRegistration | None:
        for row in self._rows(name):
            body = row.get("body") if isinstance(row, Mapping) else None
            if isinstance(body, str):
                return _decode(body)
        return None

    def _require(self, name: str) -> ServerRegistration:
        found = self._record(name)
        if found is None or found.desired == "removed":
            raise RegistryRefused("SERVER_UNKNOWN", name)
        return found

    def _at(self, name: str, revision: int) -> ServerRegistration:
        """The record of ``name``, only if it is still the one the caller checked."""
        found = self._require(name)
        if found.revision != revision:
            raise RegistryRefused("REGISTRATION_CONFLICT", name)
        return found

    def _props(self, registration: ServerRegistration, actor: str) -> dict[str, Any]:
        return {
            "name": registration.name,
            "kind": registration.kind,
            "desired": registration.desired,
            "revision": registration.revision,
            "body_json": _encode(registration),
            "updated_by": actor,
            "updated_at": self._clock(),
        }

    def _swap(
        self, old: ServerRegistration, new: ServerRegistration, actor: str
    ) -> None:
        props = self._props(new, actor)
        applied = self._engine.compare_and_set_node(
            registration_node(new.name),
            {"revision": old.revision},
            {k: v for k, v in props.items() if k != "name"},
            # Two writers of one revision have two keys, so the engine compares them.
            idempotency_key=f"arbora:fleet-server:{new.name}:{new.revision}:{uuid4().hex}",
        )
        if not applied:
            raise RegistryRefused("REGISTRATION_CONFLICT", new.name)

    def _finish(
        self, action: str, registration: ServerRegistration, actor: str
    ) -> ServerRegistration:
        self._view.put(registration)
        self._event(action, registration, actor)
        return registration

    def _event(self, action: str, registration: ServerRegistration, actor: str) -> None:
        node_id, row = self._event_row(action, registration, actor)
        create_record(self._engine, node_id, EVENT_LABEL, row)

    def _event_row(
        self, action: str, registration: ServerRegistration, actor: str
    ) -> tuple[str, dict[str, Any]]:
        return (
            f"fleet-server-event:{registration.name}:{registration.revision}:{action}",
            {
                "server": registration.name,
                "action": action,
                "revision": registration.revision,
                "actor": actor,
                "registration_digest": registration_digest(registration),
                "at": self._clock(),
            },
        )


def _without_foreign(rows: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The records without an owner; the engine leaves arbora's own without one."""
    own = [row for row in rows if not (row.get("owner") or row.get("owner_id"))]
    if len(own) < len(rows):
        logger.error(
            "%d server records were not written by arbora and are not used",
            len(rows) - len(own),
        )
    return own


def registry_faults() -> dict[str, str]:
    """What keeps the installed registry from its full state, by source, with its cause."""
    view = registry_view()
    return {} if view is None else dict(view.faults)


def _with_removed(entry: dict[str, Any]) -> dict[str, Any]:
    """Add how many servers left the fleet file; ``fleet.status`` names them."""
    gone = len(removed_servers())
    if gone:
        entry = {"status": "ok"} | entry | {"removed_from_configuration": gone}
    return {"fleet": entry} if entry else {}


def removed_servers() -> tuple[str, ...]:
    """The servers with a record of the fleet file that the file names no longer."""
    view = registry_view()
    return () if view is None else tuple(sorted(view.gone))


def fleet_readiness() -> dict[str, Any]:
    """The readiness entry of a faulted registry, empty while it is whole.

    Reported, never gating (ARBORA-FLEET-R101.18): the other operations serve. Names
    only, because the route is unauthenticated.
    """
    faults = registry_faults()
    entry = {"status": "unhealthy", "faults": sorted(faults)} if faults else {}
    return _with_removed(entry)


def _check_references(registration: ServerRegistration, config: RuntimeConfig) -> None:
    """Refuse a secret that the deployment does not give this server, or arbora's own."""
    _check_approval_env(registration)
    declaration = registration.child_config()
    if undeclared_inputs(declaration):
        raise RegistryRefused("REGISTRATION_INVALID", REFERENCE_HINT)
    values = (registration.auth.secret_ref, *registration.env.values())
    if any(names_own_secret(value, config) for value in values if value):
        raise RegistryRefused("REGISTRATION_INVALID", "a secret of arbora itself")


def _without_old_words(
    changed: ServerRegistration, current: ServerRegistration
) -> ServerRegistration:
    """What a person said about a server counts for its address, not for the next one."""
    if changed.endpoint_fields() == current.endpoint_fields():
        return changed
    # Nobody has seen yet whether the server at the new address judges its own calls.
    hold = _hold(current, current.kind, HOLD_NEW_ENDPOINT)
    void = {"system": "", "by_call_hold": hold, **_after_new_endpoint(current)}
    return changed.model_copy(update=void)


def _check_moved(
    changed: ServerRegistration, current: ServerRegistration, config: RuntimeConfig
) -> None:
    """Judge the address only when the change moves the server."""
    if changed.endpoint_fields() != current.endpoint_fields():
        _check_address(changed, config)


def _check_address(registration: ServerRegistration, config: RuntimeConfig) -> None:
    """Refuse an address that arbora may not reach, with the setting that opens it."""
    hosts = (
        *config.mcp_http_allowed_private_hosts,
        *registration.allowed_private_hosts,
    )
    code = resolved_fault(registration.url, hosts)
    if code:
        raise RegistryRefused(code, ALLOW_HOST)


def _left_failure(current: ServerRegistration, desired: Desired) -> str:
    """A person who enables a connector has its release checked again."""
    return "" if desired == "enabled" else current.proof_failed


def _still_refused(
    current: ServerRegistration, changes: Mapping[str, Any]
) -> tuple[str, ...]:
    """A new env or auth declaration answers the seed's refused inputs."""
    return () if {"env", "auth"} & set(changes) else current.refused


def _log_refused(registration: ServerRegistration) -> None:
    """Say which seed inputs were refused and how to give them; never a value."""
    if registration.refused:
        logger.warning(
            "server %s: %s held a literal secret and was not taken; give it as a "
            "reference (env://NAME, vault://PATH or secret://NAME) with fleet.server.update",
            registration.name,
            ", ".join(registration.refused),
        )


def _package_name(name: str) -> str:
    """A package name in the normal form of the package index."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def same_package(one: str, other: str) -> bool:
    """Whether two names are one package of the package index."""
    return _package_name(one) == _package_name(other)


def _agreed_package(entry: Mapping[str, Any], manifest: str) -> str:
    """The package both the file entry and the manifest name, else an empty string.

    A server name alone proves nothing: any server can carry a connector's name.
    """
    declared = entry.get("package")
    if not manifest or not isinstance(declared, str):
        return ""
    return _package_name(manifest) if same_package(declared, manifest) else ""


def _file_registrations(
    entries: Mapping[str, Any], connectors: frozenset[str], packages: Mapping[str, str]
) -> Iterator[ServerRegistration]:
    """The registration that each valid entry of the fleet file asks for."""
    for name, entry in entries.items():
        if not isinstance(entry, Mapping) or not _NAME.fullmatch(str(name)):
            continue
        package = _agreed_package(entry, packages.get(str(name), ""))
        known = connectors | {str(name)} if package else connectors
        registration = _from_file_entry(str(name), entry, known, package)
        if registration is not None:
            yield registration


def _from_file_entry(
    name: str, entry: Mapping[str, Any], connectors: frozenset[str], package: str = ""
) -> ServerRegistration | None:
    """One ``mcpServers`` entry as a registration; an unusable entry yields ``None``."""
    transport = _entry_transport(entry)
    if transport is None:
        return None
    try:
        return ServerRegistration.model_validate(
            {
                **_entry_endpoint(entry, transport),
                "name": name,
                "env": _entry_env(entry),
                "auth": _entry_auth(entry),
                **_entry_keys(entry),
                "allowed_private_hosts": _entry_hosts(entry),
                "refused": _entry_refused(entry),
                "kind": "connector" if name in connectors else "pending",
                "desired": "disabled" if entry.get("disabled") else "enabled",
                "origin": "seed",
                "package": package,
            }
        )
    except (ValueError, ValidationError):
        return None


def _entry_endpoint(entry: Mapping[str, Any], transport: str) -> dict[str, Any]:
    """The transport fields of a file entry: a url for a remote server, a command for stdio."""
    stdio = transport == "stdio"
    return {
        "transport": transport,
        "url": "" if stdio else str(entry.get("url") or ""),
        "command": str(entry.get("command") or "") if stdio else "",
        "args": _entry_args(entry, stdio),
    }


def _entry_hosts(entry: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(
        str(h) for h in (entry.get("allowed_private_hosts") or ()) if isinstance(h, str)
    )


def _entry_transport(entry: Mapping[str, Any]) -> str | None:
    """The transport a file entry names; a bare URL is streamable HTTP, a command stdio."""
    transport = str(entry.get("transport") or entry.get("type") or "").replace("_", "-")
    named_http = transport in ("", "http")
    inferred = "streamable-http" if entry.get("url") else "stdio"
    resolved = {True: inferred, False: transport}[named_http]
    return resolved if resolved in ("streamable-http", "sse", "stdio") else None


def _entry_args(entry: Mapping[str, Any], stdio: bool) -> tuple[str, ...]:
    return tuple(str(a) for a in (entry.get("args") or ())) if stdio else ()


def _entry_auth(entry: Mapping[str, Any]) -> DeclaredAuth:
    """The provider where people connect an account, else the one header of the entry."""
    provider, headers = entry.get("oauth_provider"), entry.get("headers")
    if not provider:
        return _entry_header(headers or {})
    if headers:
        raise ValueError(
            "a server takes a header or an account of the person, not both"
        )
    return DeclaredAuth(kind="oauth", oauth_provider=_usable_provider(provider))


def _usable_provider(provider: Any) -> Any:
    """``provider`` as it was written; only its form is judged here."""
    from arbora.fleet.remote_oauth_tokens import ProviderDescriptor

    ProviderDescriptor.model_validate(provider)
    return provider


def _entry_header(headers: Any) -> DeclaredAuth:
    """A header whose value is already a secret reference is declared; any other header is not."""
    if not (isinstance(headers, Mapping) and len(headers) == 1):
        return DeclaredAuth()
    header, value = next(iter(headers.items()))
    if isinstance(value, str) and _REF.fullmatch(value):
        return DeclaredAuth(kind="header", header=str(header), secret_ref=value)
    return DeclaredAuth()


def _entry_keys(entry: Mapping[str, Any]) -> dict[str, str]:
    """The named settings of a server with a url; a literal key is not taken."""
    named = {field: entry.get(field) for field in _KEY_FIELDS if entry.get("url")}
    return {field: str(ref) for field, ref in named.items() if _is_reference(ref)}


def _refused_key(entry: Mapping[str, Any]) -> list[str]:
    return sorted(_given_keys(entry) - _entry_keys(entry).keys())


def _given_keys(entry: Mapping[str, Any]) -> set[str]:
    return {field for field in _KEY_FIELDS if entry.get(field)}


def _entry_refused(entry: Mapping[str, Any]) -> tuple[str, ...]:
    """The names of the secret-bearing inputs a file entry gave as literals.

    A literal secret is never taken. Its name is kept so the server row and the
    log can say what to give as a reference instead.
    """
    return tuple(
        sorted((*_refused_env(entry), *_refused_headers(entry), *_refused_key(entry)))
    )


def _is_reference(value: Any) -> bool:
    return isinstance(value, str) and bool(_REF.fullmatch(value))


def _refused_env(entry: Mapping[str, Any]) -> list[str]:
    raw = entry.get("env") or {}
    pairs = raw.items() if isinstance(raw, Mapping) else ()
    return [
        f"env:{k}"
        for k, v in pairs
        if _SENSITIVE.search(str(k)) and not _is_reference(v)
    ]


def _refused_headers(entry: Mapping[str, Any]) -> list[str]:
    raw = entry.get("headers") or {}
    pairs = raw.items() if isinstance(raw, Mapping) else ()
    return [f"header:{k}" for k, v in pairs if not _is_reference(v)]


def _entry_env(entry: Mapping[str, Any]) -> dict[str, str]:
    """The environment of a file entry; a sensitive value that is not a reference is dropped."""
    raw = entry.get("env") or {}
    pairs = raw.items() if isinstance(raw, Mapping) else ()
    return {
        str(k): str(v)
        for k, v in pairs
        if isinstance(v, str)
        and _ENV_NAME.fullmatch(str(k))
        and (not _SENSITIVE.search(str(k)) or _REF.fullmatch(v))
    }
