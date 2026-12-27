"""What a person reads of a step that did not happen (ARBORA-ACP-R001.10.3).

A tool answers the model with a code for the reason. A person reads one sentence instead:
that they said no, that the place is outside of the folder, or that a rule is in the way.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

__all__ = [
    "PROGRAM",
    "own_refusal",
    "refusal_of",
    "said_of_kept",
    "said_to_person",
    "state_of",
]

#: The tool in which a model writes a program.
PROGRAM = "run_code"

_WORDS: Mapping[str, str] = MappingProxyType(
    {
        "person_refused": "You said no.",
        "APPROVAL_DENIED": "You said no, so nothing was sent.",
        "outside_folder": "This is outside of the folder of this conversation.",
        "permission_denied": "A rule of Arbora does not allow this.",
        "permission_required": "The question was closed without an answer.",
        "not_allowed": "Arbora does not allow work in your folder now.",
        "not_recorded": "It was not done, because it could not be recorded.",
        "client_disconnected": "The connection to the folder was away.",
        "capability_not_declared": "This program can not do that.",
        "not_found": "There is no such file.",
        "not_text": "This is no text file.",
        "file_changed": "The file changed meanwhile.",
        "outcome_unknown": "Nobody knows whether it happened.",
        "request_limit": "It is over a limit.",
        "timeout": "It took too long.",
        "invalid_response": "The answer of this program could not be used.",
        "transport_error": "The way to the folder broke.",
        "authority_unavailable": "It was refused without a known reason.",
    }
)
#: The reasons that somebody or something said no, and not that something went wrong.
_REFUSED = frozenset({"person_refused", "outside_folder", "permission_denied"})


def _error_in(text: str) -> Mapping[str, Any]:
    """The answer when it tells of an error, else nothing."""
    if not text.startswith(('{"error"', '{"ok"')):
        return {}
    try:
        told = json.loads(text)
    except ValueError:
        return {}
    return told if isinstance(told, dict) and told.get("error") else {}


def refusal_of(text: str) -> str:
    """Why a step in the folder did nothing; empty when it did its work."""
    return str(_error_in(text).get("reason") or "")


def own_refusal(tool: str, text: str) -> str:
    """The same for a call of ``tool``.

    A program that hands on the refusal of a call inside of it did its own work.
    """
    return "" if tool == PROGRAM else refusal_of(text)


def state_of(refusal: str) -> str:
    """How a step with this refusal ended."""
    if not refusal:
        return "done"
    return "refused" if refusal in _REFUSED else "failed"


def said_of_kept(text: str) -> str:
    """The same for the history, which keeps only the code of a refusal."""
    return _WORDS.get(text) or said_to_person(text)


def said_to_person(text: str) -> str:
    """``text`` as it is, or one sentence in the place of an error."""
    told = _error_in(text)
    if not told:
        return text
    error = told["error"]
    if isinstance(error, Mapping):
        return _WORDS.get(str(error.get("code")), str(error.get("message") or text))
    reason, limit = str(told.get("reason") or ""), told.get("limit")
    words = _WORDS.get(reason, reason) or text
    return f"{words} The setting {limit} decides that." if limit else words
