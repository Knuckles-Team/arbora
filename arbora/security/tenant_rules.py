"""Ordered, configured tenant resolution from identity-provider claims (ARBORA-IDENTITY-R033.1).

A rule list reads the tenant from a claim (a name or a JSON pointer), from a
group name with a prefix removed, or from one capture group of a group name.
The first rule that yields a value wins. A later rule that yields a different
value refuses ``TENANT_AMBIGUOUS``; none yields ``TENANT_UNRESOLVED``. With no
configured list the fixed claim keys apply and an absent tenant stays empty.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

_VALUE = re.compile(r"[A-Za-z0-9._:-]{1,128}")
DEFAULT_CLAIM_KEYS = ("tenant_id", "tenant", "org_id", "tid", "org")
_KINDS = ("claim", "group_prefix", "group_regex")
_GROUP_KEYS = ("groups", "group")


class TenantRefused(PermissionError):
    """A tenant refusal carrying the admission code."""

    def __init__(self, code: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass(frozen=True, slots=True)
class TenantRule:
    kind: Literal["claim", "group_prefix", "group_regex"]
    value: str

    def __post_init__(self) -> None:
        if self.kind not in _KINDS or not isinstance(self.value, str) or not self.value:
            raise TenantRefused("TENANT_RULE_INVALID", kind=str(self.kind))
        if self.kind == "group_regex":
            try:
                compiled = re.compile(self.value)
            except re.error as exc:
                raise TenantRefused("TENANT_RULE_INVALID", kind=self.kind) from exc
            if compiled.groups != 1:
                raise TenantRefused("TENANT_RULE_INVALID", kind=self.kind)


DEFAULT_RULES = tuple(TenantRule("claim", key) for key in DEFAULT_CLAIM_KEYS)


def parse_rules(text: str | None) -> tuple[TenantRule, ...]:
    """The configured list, or the default list when none is configured."""
    if text is None or not text.strip():
        return DEFAULT_RULES
    try:
        rows = json.loads(text)
    except ValueError as exc:
        raise TenantRefused("TENANT_RULE_INVALID", reason="not JSON") from exc
    if not isinstance(rows, list) or not rows:
        raise TenantRefused("TENANT_RULE_INVALID", reason="not a list")
    rules: list[TenantRule] = []
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {"kind", "value"}:
            raise TenantRefused("TENANT_RULE_INVALID", reason="bad rule")
        rules.append(TenantRule(row["kind"], row["value"]))  # type: ignore[arg-type]
    return tuple(rules)


def _pointer(claims: Mapping[str, Any], path: str) -> Any:
    if not path.startswith("/"):
        return claims.get(path)
    node: Any = claims
    for part in path[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, Mapping) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def _groups(claims: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    for key in _GROUP_KEYS:
        value = claims.get(key)
        items = value if isinstance(value, list | tuple) else [value]
        found.extend(str(item) for item in items if isinstance(item, str) and item)
    return found


def _candidate(claims: Mapping[str, Any], rule: TenantRule) -> str:
    if rule.kind == "claim":
        value = _pointer(claims, rule.value)
        return str(value).strip() if isinstance(value, str | int) and value else ""
    for group in _groups(claims):
        if rule.kind == "group_prefix" and group.startswith(rule.value):
            return group[len(rule.value) :]
        if rule.kind == "group_regex":
            match = re.search(rule.value, group)
            if match:
                return match.group(1) or ""
    return ""


def resolve_tenant(
    claims: Mapping[str, Any],
    rules: Sequence[TenantRule],
    *,
    required: bool = True,
) -> str:
    """The tenant the rules yield, or a typed refusal."""
    found: list[str] = []
    for rule in rules:
        value = _candidate(claims, rule)
        if not value:
            continue
        if not _VALUE.fullmatch(value):
            raise TenantRefused("TENANT_INVALID")
        if value not in found:
            found.append(value)
    if len(found) > 1:
        raise TenantRefused("TENANT_AMBIGUOUS", candidates=len(found))
    if found:
        return found[0]
    if required:
        raise TenantRefused("TENANT_UNRESOLVED")
    return ""


def configured_rules() -> tuple[TenantRule, ...] | None:
    """The rules ``ARBORA_TENANT_RULES`` names, ``None`` when unset; invalid refuses."""
    from arbora.core.environment import read_env

    text = read_env("ARBORA_TENANT_RULES")
    if not (isinstance(text, str) and text.strip()):
        return None
    return parse_rules(text)


def tenant_for(claims: Mapping[str, Any]) -> str:
    """The tenant of validated claims under the configured rules (ARBORA-IDENTITY-R033.2).

    ``ARBORA_TENANT_RULES`` unset keeps the fixed claim keys and an absent
    tenant empty, first key winning. A configured list is strict: no match
    refuses and two disagreeing matches refuse.
    """
    rules = configured_rules()
    if rules is None:
        return next((str(claims[k]) for k in DEFAULT_CLAIM_KEYS if claims.get(k)), "")
    return resolve_tenant(claims, rules)


__all__ = [
    "DEFAULT_RULES",
    "TenantRefused",
    "TenantRule",
    "configured_rules",
    "parse_rules",
    "resolve_tenant",
    "tenant_for",
]
