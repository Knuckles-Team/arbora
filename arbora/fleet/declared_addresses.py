"""What the deployment's fleet file declares: addresses and secret references.

A served process binds :func:`declares` as its address rule before it opens the fleet
(ARBORA-FLEET-R101.21). :func:`undeclared_inputs` names the secret references and the
login provider of a server that the file does not give to it (ARBORA-FLEET-R101.25).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from posixpath import normpath
from socket import inet_aton, inet_ntoa
from types import MappingProxyType
from typing import Any
from urllib.parse import unquote, urlsplit

from arbora.core.answer_json import answer_default
from arbora.fleet.mcp_catalog import parse_mcp_servers
from arbora.fleet.operator_file import written_by_operator
from arbora.security.service_addresses import bind_address_rule

#: Where a declaration names the fields that its record had from the fleet file and that
#: no entry gives now.
LOST_FIELDS = "_lost_fields"

__all__ = [
    "LOST_FIELDS",
    "REFERENCE_HINT",
    "bind_launch_addresses",
    "declares",
    "same_place",
    "same_server",
    "undeclared_inputs",
]

logger = logging.getLogger(__name__)

_DEFAULT_PORTS = MappingProxyType({"http": 80, "https": 443})
_SSE = "/sse"
_REFERENCE = re.compile(r"^(?:env|vault|secret)://.+$", re.DOTALL)
_TEMPLATE = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}")
#: The parts of a declaration that arbora expands.
_EXPANDED = (
    "url",
    "command",
    "args",
    "headers",
    "env",
    "listener_key_ref",
    "voucher_key_ref",
)

#: What an operator changes when a server needs a secret.
REFERENCE_HINT = (
    "a secret reference and a login provider are taken only from the deployment: "
    "declare them for this server under mcpServers in mcp_config.json"
)

Address = tuple[str, str, int | None, str]


def _address(url: str) -> Address | None:
    """Scheme, host, port and path; ``None`` for a URL that names no server."""
    try:
        parts = urlsplit(url)
        port = parts.port or _DEFAULT_PORTS.get(parts.scheme)
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    return (parts.scheme, parts.hostname.lower(), port, parts.path.rstrip("/"))


@lru_cache(maxsize=4)
def _addresses(path: str, _changed_ns: int, _size: int) -> frozenset[Address]:
    """The addresses of one version of the fleet file."""
    urls = (
        str(server.get("url") or "") for server in _servers(path, _changed_ns, _size)
    )
    return frozenset(found for found in map(_address, urls) if found is not None)


@lru_cache(maxsize=4)
def _servers(path: str, _changed_ns: int, _size: int) -> tuple[Mapping[str, Any], ...]:
    """The entries of one version of the fleet file."""
    servers = parse_mcp_servers(Path(path).read_bytes()).values()
    return tuple(server for server in servers if isinstance(server, dict))


def _from_the_operator(path: Path, read: Any) -> Iterable[Any]:
    """Whoever else can write the file decides no address and no secret reference."""
    state = path.stat()
    if not written_by_operator(path):
        return ()
    return read(str(path), state.st_mtime_ns, state.st_size)


def _deployment(read: Any) -> Iterable[Any]:
    """What ``read`` takes from the current fleet file; nothing from an unreadable one."""
    from arbora.core.settings import mcp_config_path

    try:
        return _from_the_operator(mcp_config_path(), read)
    except (OSError, ValueError):
        logger.warning("the deployment's fleet file is unreadable", exc_info=True)
        return ()


def _same_stream(address: Address, named: Address) -> bool:
    """Whether ``address`` is a message path of the event stream ``named``.

    An event-stream server names its message path in the stream, on the same origin.
    """
    if not named[3].endswith(_SSE) or address[:3] != named[:3]:
        return False
    return address[3].startswith(named[3].removesuffix(_SSE) + "/")


def same_server(url: str, registered: str) -> bool:
    """Whether ``url`` is the registered address or a message path of its event stream."""
    address, named = _address(url), _address(registered)
    if address is None or named is None:
        return False
    return address == named or _same_stream(address, named)


def _this_computer(host: str) -> bool:
    """Whether ``host`` is a name or an address of the loopback."""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        found = ip_address(inet_ntoa(inet_aton(host)) if ":" not in host else host)
    except (OSError, ValueError):
        return False
    return (getattr(found, "ipv4_mapped", None) or found).is_loopback


def _place(url: str) -> Address | None:
    """The address of ``url`` in one spelling, without its query."""
    address = _address(url)
    if address is None:
        return None
    scheme, name, port, path = address
    host = name.rstrip(".")
    here = "localhost" if _this_computer(host) else host
    return (scheme, here, port, normpath("/" + unquote(path).lstrip("/")))


def same_place(url: str, registered: str) -> bool:
    """Whether both name one server, however they spell it; it grants nothing.

    A rule for the registered server holds for ``url`` then. What only the exact address
    may have, such as a credential, asks :func:`same_server` or the text itself.
    """
    place = _place(url)
    return place is not None and place == _place(registered)


def declares(url: str) -> bool:
    """Whether the fleet file names the address of ``url``."""
    address = _address(url)
    if address is None:
        return False
    named = _deployment(_addresses)
    return address in named or any(_same_stream(address, item) for item in named)


def bind_launch_addresses(urls: Iterable[str]) -> None:
    """Set the rule of a one-shot process: the fleet file and the addresses it got."""
    launched = frozenset(filter(None, map(_address, urls)))
    bind_address_rule(lambda url: _address(url) in launched or declares(url))


def _texts(value: Any) -> Iterable[str]:
    """Every text in a declared value, at any depth."""
    if isinstance(value, Mapping):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _texts(item)]
    return [str(value or "")]


def _expansions(declaration: Mapping[str, Any]) -> frozenset[str]:
    """The secret references and environment names a declaration makes arbora read."""
    found: set[str] = set()
    for part in _EXPANDED:
        for text in _texts(declaration.get(part)):
            found.update({text} if _REFERENCE.match(text) else _TEMPLATE.findall(text))
    return frozenset(found)


def _target(declaration: Mapping[str, Any]) -> tuple[Any, ...]:
    """What a declaration connects to: an address, or a command with its arguments."""
    url = str(declaration.get("url") or "")
    if url:
        return ("remote", _address(url) or url)
    args = tuple(str(item) for item in declaration.get("args") or ())
    return ("local", str(declaration.get("command") or ""), args)


def _provider(declaration: Mapping[str, Any]) -> str:
    """The login provider of a declaration in one spelling; empty for none."""
    provider = declaration.get("oauth_provider")
    return (
        json.dumps(provider, sort_keys=True, default=answer_default) if provider else ""
    )


def _owner(declaration: Mapping[str, Any]) -> str:
    return str(declaration.get("credential_owner") or "")


def _foreign_logins(
    declaration: Mapping[str, Any], entries: list[Mapping[str, Any]]
) -> tuple[str, ...]:
    """The login provider and the owner of an account that no entry gives this target."""
    logins = {
        "oauth_provider": _provider(declaration) in {"", *map(_provider, entries)},
        "credential_owner": _owner(declaration) in {"", *map(_owner, entries)},
    }
    return tuple(name for name, named in logins.items() if not named)


def undeclared_inputs(declaration: Mapping[str, Any]) -> tuple[str, ...]:
    """The references, and a login, that the deployment does not give this server.

    The fleet file gives them to one target: the same address, or the same command with
    the same arguments. Another target gets none of them, whatever its name is.
    """
    lost = tuple(declaration.get(LOST_FIELDS, ()))
    asked = _expansions(declaration)
    if not any((asked, _provider(declaration), _owner(declaration))):
        return lost
    target = _target(declaration)
    entries = [item for item in _deployment(_servers) if _target(item) == target]
    given = frozenset().union(*map(_expansions, entries))
    return (*sorted(asked - given), *_foreign_logins(declaration, entries), *lost)
