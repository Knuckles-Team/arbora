"""The error text of a connector, made fit for the caller (ARBORA-FLEET-R015.1)."""

from __future__ import annotations

import re

__all__ = ["FLEET_DETAIL_MAX", "fleet_detail"]

#: Credential-shaped substrings a child error text may echo back.
_DETAIL_REDACTIONS = (
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?"),
    re.compile(
        r"(?i)\b([A-Za-z0-9_-]*(?:token|secret|password|passwd|api[_-]?key|authorization)[A-Za-z0-9_-]*)"
        r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
    ),
)
FLEET_DETAIL_MAX = 240


def fleet_detail(text: object) -> str | None:
    """A child's error text fit for its authorized caller: redacted, one line, bounded."""

    if not isinstance(text, str):
        return None
    out = " ".join(text.split())
    out = _DETAIL_REDACTIONS[0].sub(lambda m: f"{m.group(1)} [redacted]", out)
    out = _DETAIL_REDACTIONS[1].sub("[redacted]", out)
    out = _DETAIL_REDACTIONS[2].sub(
        lambda m: f"{m.group(1)}{m.group(2)}[redacted]", out
    )
    if len(out) > FLEET_DETAIL_MAX:
        out = out[: FLEET_DETAIL_MAX - 1] + "\u2026"
    return out or None
