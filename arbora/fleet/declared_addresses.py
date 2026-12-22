"""The addresses that the deployment's fleet file names (ARBORA-FLEET-R101.21).

The server registry binds :func:`declares` as the rule of the process, together with
its view, so there is no registry without the rule.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from arbora.fleet.mcp_catalog import parse_mcp_servers

__all__ = ["declares"]

logger = logging.getLogger(__name__)

_DEFAULT_PORTS = {"http": 80, "https": 443}
_SSE = "/sse"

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
    servers = parse_mcp_servers(Path(path).read_bytes()).values()
    urls = (str(s.get("url") or "") for s in servers if isinstance(s, dict))
    return frozenset(found for found in map(_address, urls) if found is not None)


def _deployment_addresses() -> frozenset[Address]:
    from arbora.core.settings import mcp_config_path

    path = mcp_config_path()
    try:
        state = path.stat()
        return _addresses(str(path), state.st_mtime_ns, state.st_size)
    except (OSError, ValueError):  # an unreadable file names no address
        logger.warning("the deployment's fleet file is unreadable", exc_info=True)
        return frozenset()


def _same_stream(address: Address, named: Address) -> bool:
    """Whether ``address`` is a message path of the event stream ``named``.

    An event-stream server names its message path in the stream, on the same origin.
    """
    if not named[3].endswith(_SSE) or address[:3] != named[:3]:
        return False
    return address[3].startswith(named[3].removesuffix(_SSE) + "/")


def declares(url: str) -> bool:
    """Whether the fleet file names the address of ``url``."""
    address = _address(url)
    if address is None:
        return False
    named = _deployment_addresses()
    return address in named or any(_same_stream(address, item) for item in named)
