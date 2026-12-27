"""The headers of a refusal, the same at every HTTP door."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: Seconds until a refused call is worth sending again.
RETRY_AFTER_S = 1


def refusal_headers(status: int, envelope: Mapping[str, Any]) -> dict[str, str]:
    """Never stored; a refusal for now says when to come back (ARBORA-OPS-R009.13)."""
    seconds = _seconds(status, envelope["error"])
    again = {"Retry-After": str(seconds)} if seconds else {}
    return {"Cache-Control": "no-store", **again}


def _seconds(status: int, error: Mapping[str, Any]) -> int:
    """The seconds that the refusal names, else one for a refusal for now, else none."""
    for_now = status in (429, 503) and error["retryable"]
    usual = for_now or error["code"] == "CAPACITY_THROTTLED"
    return int(error["details"].get("retry_after_s") or (RETRY_AFTER_S * bool(usual)))
