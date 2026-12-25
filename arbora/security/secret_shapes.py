"""The forms of access keys that are secret wherever they stand (ARBORA-OPS-R042.7).

This is the one list of arbora. Each form has a fixed beginning that its issuer chose so that
a scan finds it. Text without such a beginning, for example a commit hash, a UUID or the
bytes of a picture, never matches.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["SECRET_SHAPES"]

#: Words of ordinary sentences about sign-in, all of eight letters or more: a shorter word
#: is never taken for a key.
_BEARER_WORDS: Final = (
    "authentication",
    "authorization",
    "challenge",
    "credential",
    "credentials",
    "identity",
    "required",
    "validation",
    "verification",
)

SECRET_SHAPES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    ),
    # Only these words after "bearer" are no key; any other word is masked.
    re.compile(
        r"\bBearer\s+(?!(?:" + "|".join(_BEARER_WORDS) + r")\.?(?![A-Za-z0-9._~+/=-]))"
        r"[A-Za-z0-9._~+/=-]{8,}",
        re.IGNORECASE,
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    # GitHub: personal, OAuth, user, server and refresh keys, and the fine-grained ones.
    re.compile(r"\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{20,}"),
    # GitLab: personal, deploy, runner, trigger, job, feed, mail, agent and SCIM keys.
    re.compile(
        r"\bgl(?:pat|dt|rt|rtr|ptt|cbt|ft|imt|agent|soat|oas|ffct)-[A-Za-z0-9_.-]{20,}"
    ),
    # Slack: bot, user, app and refresh keys, and an address whose path is the key.
    re.compile(r"\b(?:xox[a-z](?:\.xox[a-z])?|xapp)-[A-Za-z0-9-]{10,}"),
    re.compile(
        r"(?<=hooks\.slack\.com/)(?:services|workflows|triggers)/[A-Za-z0-9/_-]{20,}"
    ),
)
