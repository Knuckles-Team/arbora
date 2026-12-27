"""Whether this host runs in production."""

from __future__ import annotations

from arbora.core.environment import read_env

_PRODUCTION_PROFILES = frozenset({"prod", "production"})


def is_production_profile(profile: str | None = None) -> bool:
    """True when ``profile`` (default ``APP_PROFILE``) names production."""
    value = read_env("APP_PROFILE", "") if profile is None else profile
    return str(value or "").strip().lower() in _PRODUCTION_PROFILES
