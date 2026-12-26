"""Which local server command may start (ARBORA-FLEET-R101.33, R101.34).

A stdio server is a command that runs with the rights of arbora's own process, so the
check comes before the process starts, on every path. An entry of the operator's own fleet
file is the approval of exactly its command. A server that came any other way needs an
administrator's approval of exactly its command. A probe is no exception. A pending remote
server is probed without its declared credential and only on public addresses until its
endpoint is approved.
"""

from __future__ import annotations

import re
import shlex
import shutil
import sysconfig
from collections.abc import Iterable, Mapping
from importlib import metadata
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from scion_sdk.connector import installed_connectors
from scion_sdk.connector_identity import ConnectorIdentityError
from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.api.domain.fleet.admission_models import canonical_digest

if TYPE_CHECKING:
    from arbora.fleet.server_class import ConnectionPolicy
    from arbora.fleet.server_registry import ServerRegistration

__all__ = [
    "LaunchRefused",
    "admit_command",
    "admit_commands",
    "command_refusal",
    "endpoint_approved",
    "endpoint_digest",
    "endpoint_text",
    "launch_detail",
    "needs_endpoint_approval",
    "note_served",
    "probe_config",
    "stdio_off",
    "unpinned_image",
]

STDIO_PROHIBITED = "STDIO_PROHIBITED"
COMMAND_NOT_APPROVED = "COMMAND_NOT_APPROVED"
RECORDS_NOT_PROTECTED = "RECORDS_NOT_PROTECTED"
FLEET_FILE_WRITABLE = "FLEET_FILE_WRITABLE"
#: What an operator reads beside the code of a command that does not start.
_HELP = MappingProxyType(
    {
        STDIO_PROHIBITED: "This installation does not start this command. An operator "
        "allows approved commands with MCP_STDIO_PROHIBITED=false.",
        RECORDS_NOT_PROTECTED: "The engine does not protect the server records, so a "
        "stored approval proves nothing. Update the engine, or name the server in "
        "mcp_config.json.",
        FLEET_FILE_WRITABLE: "Others than the operator can write mcp_config.json, so its "
        "commands do not start. Give the file and its folder to root or to the account "
        "that runs arbora, take the write right from everybody else, and restart arbora.",
        COMMAND_NOT_APPROVED: "An administrator must approve exactly this command first.",
    }
)
_NO_LOGIN_HELP = (
    "Others than the operator can write mcp_config.json, so arbora sends no login and "
    "no declared header to the servers in it. Give the file and its folder to root or to "
    "the account that runs arbora, take the write right from everybody else, and restart "
    "arbora."
)
#: Environment names that make an installed command load other code.
_LOADER_NAMES = (
    "PATH",
    "PYTHON",
    "LD_",
    "DYLD_",
    "NODE_",
    "BASH_ENV",
    "GCONV_PATH",
)


#: Programs that run what an image holds, and an argument that names one by its content.
_CONTAINER_PROGRAMS = frozenset({"docker", "podman", "nerdctl"})
_PINNED_IMAGE = re.compile(r"[a-z0-9][\w./:-]*@sha256:[0-9a-f]{64}")


class LaunchRefused(ReleaseVerificationError):
    """A command that may not start; ``code`` is the stable reason."""


def endpoint_digest(registration: ServerRegistration) -> str:
    """The digest a person approves: what starts, or which address is reached.

    It covers the command, each argument (a package and its version are
    arguments), the environment, the declared credential and the private hosts.
    The environment and the credential hold references, never a secret value.
    """
    return canonical_digest(
        {
            "transport": registration.transport,
            "url": registration.url,
            "command": registration.command,
            "args": list(registration.args),
            "env": dict(sorted(registration.env.items())),
            "auth": registration.auth.model_dump(mode="json"),
            "allowed_private_hosts": sorted(registration.allowed_private_hosts),
            "shared_keys": [
                registration.listener_key_ref,
                registration.voucher_key_ref,
            ],
        }
    )


def _shared_keys(registration: ServerRegistration) -> str:
    """The references of the keys that arbora shares with this server."""
    held = (registration.listener_key_ref, registration.voucher_key_ref)
    return ", ".join(reference for reference in held if reference)


def endpoint_text(registration: ServerRegistration) -> str:
    """What a person reads before the approval, on one line.

    Every environment value is shown, because it can say where the command sends its
    data. A sensitive name holds a reference, so no secret is in this text.
    """
    names = [
        f"{name}={shlex.quote(value)}"
        for name, value in sorted(registration.env.items())
    ]
    parts = [
        shlex.join((registration.command, *registration.args))
        if registration.transport == "stdio"
        else registration.url,
        f"environment: {', '.join(names)}" if names else "",
        f"credential: {registration.auth.kind} {registration.auth.secret_ref or ''}".strip()
        if registration.auth.kind != "none"
        else "",
        f"shared keys: {_shared_keys(registration)}"
        if _shared_keys(registration)
        else "",
        f"private hosts: {', '.join(sorted(registration.allowed_private_hosts))}"
        if registration.allowed_private_hosts
        else "",
    ]
    return "; ".join(part for part in parts if part)


def unpinned_image(registration: ServerRegistration) -> bool:
    """Whether the command runs a container image that is not named by its digest.

    A tag can point to another image tomorrow, so an approval of it covers no content.
    """
    program = Path(registration.command).name.removesuffix(".exe").lower()
    return program in _CONTAINER_PROGRAMS and not any(
        map(_PINNED_IMAGE.fullmatch, registration.args)
    )


def endpoint_approved(registration: ServerRegistration | None) -> bool:
    """Whether a person approved exactly this endpoint; any change voids it."""
    return (
        registration is not None
        and bool(registration.endpoint_approved)
        and registration.endpoint_approved == endpoint_digest(registration)
    )


def needs_endpoint_approval(registration: ServerRegistration) -> bool:
    """Whether a person must approve this endpoint before arbora uses it in full."""
    if endpoint_approved(registration):
        return False
    if registration.transport == "stdio":
        return not _named_by_operator(registration)
    return registration.kind == "pending" and (
        registration.auth.kind != "none"
        or bool(_shared_keys(registration))
        or _leads_inside(registration)
    )


def _leads_inside(registration: ServerRegistration) -> bool:
    """Whether the server is reached only because a private host is named, here or for all."""
    from arbora.fleet.server_registry import registry_view

    settings = getattr(registry_view(), "settings", None)
    named = getattr(settings, "mcp_http_allowed_private_hosts", None) or ()
    host = (urlsplit(registration.url).hostname or "").lower()
    return bool(registration.allowed_private_hosts) or host in map(str.lower, named)


def _operator_entries() -> tuple[Mapping[str, ServerRegistration], bool]:
    """The entries of the fleet file, and whether only the operator writes it."""
    from arbora.core.settings import mcp_config_path
    from arbora.fleet.configured_fleet import ConfiguredView, configured_file
    from arbora.fleet.server_registry import registry_view

    view = registry_view()
    if isinstance(view, ConfiguredView):
        return view.configured, view.trusted
    try:
        return configured_file(mcp_config_path())
    except (OSError, ValueError):
        return {}, False


def _in_file(registration: ServerRegistration) -> tuple[bool, bool]:
    """Whether the fleet file holds exactly this command, and whether that counts."""
    entries, trusted = _operator_entries()
    entry = entries.get(registration.name)
    same = entry is not None and (
        entry.endpoint_fields() == registration.endpoint_fields()
    )
    return same, same and trusted


def _named_by_operator(registration: ServerRegistration) -> bool:
    return _in_file(registration)[1]


def _own_command(registration: ServerRegistration) -> bool:
    """Whether this is the script of an installed connector, with nothing loaded into it."""
    return not _loads_other_code(registration.env) and (
        _owner_of(registration.command) is not None
    )


def stdio_off(settings: Any) -> bool:
    """Whether this process starts no local command, approved or not."""
    return bool(getattr(settings, "mcp_stdio_prohibited", False))


def note_served(transport: str, settings: Any) -> None:
    """Keep that many people sign in to this process; it then starts fewer commands."""
    from arbora.security.request_identity import SERVED_TRANSPORTS

    settings.serves_people = (
        transport in SERVED_TRANSPORTS and settings.arbora_auth_mode != "none"
    )


def _kept_out(registration: ServerRegistration, settings: Any) -> bool:
    """Whether this installation does not start the command, approved or not."""
    if stdio_off(settings):
        return True
    undecided = getattr(settings, "mcp_stdio_prohibited", None) is None
    if not undecided or not getattr(settings, "serves_people", False):
        return False
    return not (_in_file(registration)[0] and _own_command(registration))


def _records_protected() -> bool:
    from arbora.fleet.server_registry import registry_view

    return bool(getattr(registry_view(), "protected", False))


def command_refusal(registration: ServerRegistration, settings: Any) -> str:
    """Why this command does not start, or ``""``."""
    if _kept_out(registration, settings):
        return STDIO_PROHIBITED
    in_file, counts = _in_file(registration)
    if counts:
        return ""
    if endpoint_approved(registration):
        return "" if _records_protected() else RECORDS_NOT_PROTECTED
    return FLEET_FILE_WRITABLE if in_file else COMMAND_NOT_APPROVED


def _login_detail(registration: ServerRegistration) -> dict[str, str]:
    """Why a remote server of the fleet file is called without a login; or nothing."""
    entries, trusted = _operator_entries()
    if registration.name not in entries or trusted:
        return {}
    return {"no_login": FLEET_FILE_WRITABLE, "no_login_help": _NO_LOGIN_HELP}


def launch_detail(registration: ServerRegistration) -> dict[str, str]:
    """Why the command of this server does not start, with a sentence; or nothing."""
    from arbora.fleet.server_registry import registry_view

    if registration.transport != "stdio":
        return _login_detail(registration)
    code = command_refusal(registration, getattr(registry_view(), "settings", None))
    return {"not_started": code, "not_started_help": _HELP[code]} if code else {}


def probe_config(
    policy: ConnectionPolicy, config: dict[str, Any], settings: Any
) -> tuple[dict[str, Any], Any]:
    """The declaration and settings one remote connection may use.

    The first look at a server nobody approved carries no credential and stays
    on public addresses, also where the process permits private hosts.
    """
    if policy.callable or endpoint_approved(policy.registration):
        return config, settings
    bare = {k: v for k, v in config.items() if k in ("name", "url", "transport")}
    return bare, SimpleNamespace(mcp_http_allowed_private_hosts=[])


def _is_registered(registration: ServerRegistration, config: Mapping[str, Any]) -> bool:
    """Whether the process about to start is the one the registration describes."""
    return (*_command_of(config), dict(config.get("env") or {})) == (
        registration.command,
        registration.args,
        dict(registration.env),
    )


def _described(
    server: str, config: Mapping[str, Any], policy: ConnectionPolicy
) -> ServerRegistration | None:
    """The registration of the process about to start; ``None`` when none describes it."""
    from arbora.fleet.server_registry import registry_view

    if policy.registration is not None:
        known = policy.registration
        return known if _is_registered(known, config) else None
    if registry_view() is not None:
        return None
    # A process without a registry, such as the command line: the file is all there is.
    entry = _operator_entries()[0].get(server)
    names = set(config.get("env") or {})
    same = entry is not None and (
        (entry.command, entry.args) == _command_of(config)
        and names <= {*entry.env, *(n.removeprefix("env:") for n in entry.refused)}
    )
    return entry if same else None


def _command_of(config: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    return str(config.get("command") or ""), tuple(config.get("args") or ())


def admit_command(
    server: str, config: Mapping[str, Any], policy: ConnectionPolicy, *, settings: Any
) -> None:
    """Admit one command, or raise before any process starts."""
    registration = _described(server, config, policy)
    if registration is None:
        raise LaunchRefused(
            STDIO_PROHIBITED if stdio_off(settings) else COMMAND_NOT_APPROVED
        )
    code = command_refusal(registration, settings)
    if code:
        raise LaunchRefused(code)


def admit_commands(target: Any, *, settings: Any) -> None:
    """Admit each command a client target would start.

    ``target`` is an HTTP(S) URL, an ``mcpServers`` mapping or an in-process server.
    Anything else, such as a path to a script or a ready transport, is a command that
    nobody approved.
    """
    from arbora.fleet.server_class import policy_for

    if not isinstance(target, Mapping) and not _starts_nothing(target):
        raise LaunchRefused(COMMAND_NOT_APPROVED)
    for server, entry in _declared_commands(target).items():
        admit_command(server, entry, policy_for(server), settings=settings)


def _starts_nothing(target: Any) -> bool:
    """Whether opening a client on ``target`` starts no process."""
    from fastmcp import FastMCP

    if isinstance(target, str):
        return target.lower().startswith(("http://", "https://"))
    return isinstance(target, FastMCP)


def _declared_commands(target: Any) -> dict[str, Mapping[str, Any]]:
    """The entries of an ``mcpServers`` mapping that start a command."""
    if not isinstance(target, Mapping):
        return {}
    servers = target.get("mcpServers", target)
    return {
        str(name): entry
        for name, entry in servers.items()
        if isinstance(entry, Mapping) and entry.get("command")
    }


def _loads_other_code(env: Iterable[str]) -> bool:
    return any(str(name).upper().startswith(_LOADER_NAMES) for name in env)


def _owner_of(command: str) -> str | None:
    """The installed connector that owns ``command`` as its script beside this interpreter."""
    found = shutil.which(command)
    scripts = Path(sysconfig.get_path("scripts"))
    if found is None or Path(found).parent != scripts:
        return None
    return _connector_scripts().get(Path(found).name)


def _connector_scripts() -> dict[str, str]:
    """Each script an installed connector owns alone, with its distribution.

    Only a connector's own command qualifies: another installed tool can have a
    published release and still run any code its arguments name.
    """
    try:
        connectors = {_normal(c.distribution) for c in installed_connectors()}
    except ConnectorIdentityError:
        return {}
    owners: dict[str, set[str]] = {}
    for point in metadata.entry_points(group="console_scripts"):
        if point.dist is not None:
            owners.setdefault(point.name, set()).add(point.dist.name)
    return {
        script: next(iter(names))
        for script, names in owners.items()
        if len(names) == 1 and {_normal(name) for name in names} <= connectors
    }


def _normal(distribution: str) -> str:
    return distribution.replace("_", "-").replace(".", "-").lower()
