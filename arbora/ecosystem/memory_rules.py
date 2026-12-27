"""What may be remembered of a run and of its person (ARBORA-FLEET-R170.7).

The sources of the run decide first, by a closed list: what is not on it is never kept.
The text is checked after that. The words here find what is plainly a secret or speaks of
money, health or a place. They can miss one, so the sources come first and the notice to
the person says it.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable

from scion_sdk.privacy_rules import PATTERNS, field_name, is_secret_field

from arbora.core.kept_text import DELETED
from arbora.core.run_sources import CONNECTOR
from arbora.security.run_limits import RUN_STEPS

__all__ = ["NOTICE", "foreign_sources", "text_refusal"]

NOTICE = f"""\
About the memory. Nothing of this has been kept yet; from your next message on it can be.
- Kept is what you state or ask to keep, and a short result of a finished run.
- Your own runs read it. Other people do not. An administrator of the store can.
- Secrets, files, and what is about money, health or places are not kept. Arbora decides \
this by the source and by words, and it can miss a word.
- `memories.list` shows all of it, `memories.correct` and `memories.delete` change it. {DELETED}
- `memories.switch` with `enabled: false` switches it off."""

#: What a run reads for itself: names, its own state and the memory.
_HARMLESS = RUN_STEPS | {
    "memories.correct",
    "memories.delete",
    "memories.keep",
    "memories.list",
    "memories.recall",
    "memories.record",
    "memories.switch",
}
_SECRET_KINDS = frozenset(
    {"api_token", "bearer_token", "credit_card", "iban", "ssn", "tax_id"}
)
_KEY = re.compile(r"-----BEGIN |\b(?:AKIA|xox[abp]-|glpat-|eyJ)[A-Za-z0-9_-]{10,}")
#: ``name: value``, ``name = value`` and ``name is value``, with up to three words as name.
_NAMED = re.compile(
    r"((?:[A-Za-z]\w*[ _-]){0,2}[A-Za-z]\w*)\s*(?::|=|\b(?:is|ist|lautet)\b)\s*\S"
)
_SECRET_WORDS = frozenset({"kennwort", "passwort", "pin", "puk", "pw", "tan", "pass"})
_PLACE = re.compile(r"-?\d{1,3}\.\d{3,}\s*[,;]\s*-?\d{1,3}\.\d{3,}")
_TOPICS = re.compile(
    r"\b(?:"
    # Money.
    r"salar(?:y|ies)|income|mortgages?|loans?|debts?|bank ?account|account number"
    r"|credit card|tax(?:es)?|invoices?|pension|invest(?:ments?|ed)|portfolio|net worth"
    r"|gehalt|einkommen|kredit\w*|schulden|kontonummer|bankkonto|steuer\w*|rechnung(?:en)?"
    r"|rente|depot|vermögen"
    # Health.
    r"|health|diagnos\w+|disease|illness|sick|ill|medications?|medicine|prescriptions?"
    r"|therap(?:y|ies|ist)|doctor|hospital|surgery|pregnan\w+|allerg\w+|diabet\w+|cancer"
    r"|depress\w+|disabilit(?:y|ies)|gesundheit\w*|krank\w*|medikament\w*|arzt|ärztin"
    r"|klinik|schwanger\w*|behinderung"
    # Places.
    r"|address|lives? (?:in|at|on)|located|location|gps|coordinates|whereabouts"
    r"|adresse|anschrift|wohn(?:t|e|haft|ort)|standort|aufenthaltsort"
    r")\b",
    re.IGNORECASE,
)


def _names_a_secret(name: str) -> bool:
    field = field_name(name.replace(" ", "_").replace("-", "_"))
    return is_secret_field(field) or field.split("_")[-1] in _SECRET_WORDS


def _has_secret(text: str) -> bool:
    if _KEY.search(text):
        return True
    if any(rule.search(text) for kind, rule in PATTERNS if kind in _SECRET_KINDS):
        return True
    return any(_names_a_secret(found[1]) for found in _NAMED.finditer(text))


def text_refusal(text: str) -> str:
    """Why ``text`` is not kept; empty when nothing speaks against it."""
    if _has_secret(text):
        return "The text looks like a secret. Leave that part out."
    if _TOPICS.search(text) or _PLACE.search(text):
        return "The text speaks of money, health or a place. Leave that part out."
    return ""


def foreign_sources(names: Iterable[str], connectors: Collection[str]) -> list[str]:
    """The sources of a run whose content may not be kept.

    ``connectors`` are those that the operator named; none is without that.
    """
    allowed = _HARMLESS | {f"{CONNECTOR}{name}" for name in connectors}
    return sorted(set(names) - allowed)
