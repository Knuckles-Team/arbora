"""The trusted certificates of this process, read once (ARBORA-HOST-R053.4)."""

from __future__ import annotations

import functools
import os
import ssl

__all__ = ["trusted_certificates"]


def _changed_at(path: str | None) -> tuple[str, int]:
    try:
        return str(path), os.stat(str(path)).st_mtime_ns
    except OSError:
        return "", 0


def trusted_certificates() -> ssl.SSLContext:
    """The trusted certificates; reading them costs more than a request."""
    paths = ssl.get_default_verify_paths()
    return _trust_of(_changed_at(paths.cafile), _changed_at(paths.capath))


@functools.lru_cache(maxsize=1)
def _trust_of(*_store: tuple[str, int]) -> ssl.SSLContext:
    """One for all connections, until the store of the certificates changes."""
    import httpx2

    return httpx2.create_ssl_context()
