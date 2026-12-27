"""The fields that a server of the fleet file can have: one list for every reader.

The fleet file is the word of the deployment. A field that arbora does not know, or that
has a value which it can not use, stops that one entry and is named at the start: a rule
that is dropped without a word would run a server without it (ARBORA-FLEET-R101.60).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

__all__ = [
    "CONNECTION_FIELDS",
    "ENTRY_FIELDS",
    "GIVEN_TO_A_CONNECTOR",
    "connection_of",
    "entry_fault",
]


def _is_flag(value: Any) -> bool:
    return isinstance(value, bool)


def _is_number(value: Any) -> bool:
    """A limit: neither negative, nor endless, nor NaN."""
    number = isinstance(value, int | float) and not isinstance(value, bool)
    return number and 0 <= value < math.inf


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_names(value: Any) -> bool:
    return isinstance(value, list) and all(map(_is_text, value))


def _is_table(value: Any) -> bool:
    return isinstance(value, dict) and bool(value)


def _is_texts(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_settings(value: Any) -> bool:
    return isinstance(value, dict) and _is_texts(list(value.values()))


def _is_one_header(value: Any) -> bool:
    return _is_settings(value) and len(value) <= 1


def _is_transport(value: Any) -> bool:
    known = {"http", "streamable-http", "sse", "stdio"}
    return isinstance(value, str) and value.replace("_", "-") in known


def _fault_of_a_list(value: Any) -> str:
    """Why this is no list of people, roles and groups; empty for one that is."""
    from arbora.api.domain.ingest.source_readers import checked_readers

    if not _is_texts(value):
        return "is no list of texts"
    try:
        checked_readers(value)
    except ValueError as error:
        return str(error)
    return ""


def _is_readers(value: Any) -> bool:
    return not _fault_of_a_list(value)


def _wrong_lists(entry: Mapping[str, Any]) -> str:
    """What is wrong with the readers and the writers, with the entry that is wrong."""
    named = [name for name in ("readers", "writers") if name in entry]
    faults = {name: _fault_of_a_list(entry[name]) for name in named}
    return "; ".join(f"{name}: {fault}" for name, fault in faults.items() if fault)


def _is_kind(value: Any) -> bool:
    return value in ("connector", "external")


#: What a server's connection takes beyond its address and its login, with the test of a
#: value. The registry holds no copy: it comes from the fleet file at each start.
CONNECTION_FIELDS: Mapping[str, Callable[[Any], bool]] = MappingProxyType(
    {
        "timeout": _is_number,
        "initialization_timeout": _is_number,
        "probe_timeout": _is_number,
        "call_timeout": _is_number,
        "queue_timeout": _is_number,
        "max_concurrency": _is_number,
        "breaker_threshold": _is_number,
        "pool_size": _is_number,
        "prefix": _is_text,
        "enabledTools": _is_names,
        "disabledTools": _is_names,
        # The scopes that a caller needs for every tool of the server.
        "required_scopes": _is_names,
        # The system behind the server holds secrets: no record shows what is sent to it
        # and what it answers (ARBORA-A2A-R022.5.1).
        "holds_secrets": _is_flag,
        # Who reads and who changes something there, where arbora uses one login for
        # everybody (ARBORA-IDENTITY-R047).
        "readers": _is_readers,
        "writers": _is_readers,
        "tls_profile": _is_text,
        "tls_profile_ref": _is_text,
        # Each call carries the person who acts, in a token for this client
        # (ARBORA-IDENTITY-R028.3).
        "requires_actor": _is_flag,
        "client_id": _is_text,
        "forward_credential": _is_flag,
        "credential_grant": _is_table,
        # The principal whose account at the provider the connector reuses under an
        # engine grant for the calling agent (ARBORA-IDENTITY-R023.2).
        "credential_owner": _is_text,
    }
)

#: What the registration of a server holds itself.
_REGISTERED: Mapping[str, Callable[[Any], bool]] = MappingProxyType(
    {
        "url": _is_text,
        "command": _is_text,
        "args": _is_texts,
        "env": _is_settings,
        "transport": _is_transport,
        "type": _is_transport,
        "headers": _is_one_header,
        "oauth_provider": _is_table,
        "listener_key_ref": _is_text,
        "voucher_key_ref": _is_text,
        "allowed_private_hosts": _is_names,
        "disabled": _is_flag,
        "kind": _is_kind,
        "package": _is_text,
    }
)
ENTRY_FIELDS: Mapping[str, Callable[[Any], bool]] = MappingProxyType(
    {**_REGISTERED, **CONNECTION_FIELDS}
)

#: They give a server something of the caller or of arbora, so only a connector gets it,
#: and the first three travel with a request to an address.
_WITH_A_REQUEST = frozenset(
    {"requires_actor", "forward_credential", "credential_owner"}
)
_FOR_A_CONNECTOR = _WITH_A_REQUEST | {"credential_grant"}
#: What an entry may not give a server while others than the operator can write the file.
GIVEN_TO_A_CONNECTOR = _FOR_A_CONNECTOR | {
    "client_id",
    "tls_profile",
    "tls_profile_ref",
}
_NOT_A_CONNECTOR = (
    "{} works only for a connector; for an address outside the own network say "
    '"kind": "connector"'
)
_NO_URL = "{} works only for a server with a url"
_NO_PROVIDER = "credential_owner needs oauth_provider"
_FLAGS_OF_A_PROVIDER = ("enabled", "dynamic_client_registration")
_OTHER_PLACE = "oauth_provider.resource_url must be the url of the server"


def connection_of(entry: Mapping[str, Any]) -> dict[str, Any]:
    """The connection fields of one entry, as they are written there."""
    return {name: entry[name] for name in CONNECTION_FIELDS if name in entry}


def _named(fields: Any) -> str:
    return ", ".join(sorted(map(str, fields)))


def _wrong_flags(provider: Any) -> list[str]:
    """The flags of a provider that are neither true nor false; a text is none."""
    held = provider if isinstance(provider, dict) else {}
    named = [name for name in _FLAGS_OF_A_PROVIDER if name in held]
    return [f"oauth_provider.{name}" for name in named if not _is_flag(held[name])]


def _is_elsewhere(entry: Mapping[str, Any]) -> bool:
    """Whether the account would be for another address than the one that is called."""
    provider = entry.get("oauth_provider")
    if not isinstance(provider, dict):
        return False
    return provider.get("resource_url") != entry.get("url")


def entry_fault(entry: Mapping[str, Any], kind: str) -> str:
    """Why arbora does not take this entry; empty for one that it takes."""
    unknown = entry.keys() - ENTRY_FIELDS
    known = entry.keys() - unknown
    wrong = {name for name in known if not ENTRY_FIELDS[name](entry[name])}
    wrong |= set(_wrong_flags(entry.get("oauth_provider")))
    lent = known & {"connector": frozenset()}.get(kind, _FOR_A_CONNECTOR)
    sent = known & {False: _WITH_A_REQUEST}.get("url" in known, frozenset())
    alone = "credential_owner" in known and "oauth_provider" not in known
    faults = (
        (unknown, f"unknown: {_named(unknown)}"),
        (wrong, f"not usable: {_named(wrong)}"),
        (_wrong_lists(entry), _wrong_lists(entry)),
        (lent, _NOT_A_CONNECTOR.format(_named(lent))),
        (sent, _NO_URL.format(_named(sent))),
        (alone, _NO_PROVIDER),
        (_is_elsewhere(entry), _OTHER_PLACE),
    )
    return "; ".join(text for found, text in faults if found)
