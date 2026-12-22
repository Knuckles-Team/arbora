"""The headers of a refusal, the same at every HTTP door."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: Seconds until a refused call is worth sending again.
RETRY_AFTER_S = 1


def refusal_headers(status: int, envelope: Mapping[str, Any]) -> dict[str, str]:
    """Never stored; a refusal for now says when to come back (ARBORA-OPS-R009.13)."""
    headers = {"Cache-Control": "no-store"}
    error = envelope["error"]
    for_now = status in (429, 503) and error["retryable"]
    if for_now or error["code"] == "CAPACITY_THROTTLED":
        headers["Retry-After"] = str(RETRY_AFTER_S)
    return headers
