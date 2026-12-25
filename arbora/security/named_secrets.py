"""Who may name which secret (ARBORA-IDENTITY-R064).

A reference names a secret and arbora reads it with its own access. So the question is not
only whether the reference is well formed, but who wrote it. :func:`read_named` is the one
place that answers it, at the moment of the read:

* the operator's configuration may name anything;
* a tenant's administrator names only secrets below ``tenants/<tenant>/`` of a mount;
* a person names nothing: what they hand in is kept below ``people/<digest>/`` and only
  their own entries are read for them.

An environment variable belongs to the process, so only the operator can name one.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "OPERATOR",
    "NamedBy",
    "Namer",
    "SecretNotYours",
    "may_name",
    "of_person",
    "of_tenant",
    "read_named",
]

_STORES = frozenset({"openbao", "vault", "secret"})
_FOLDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


class NamedBy(StrEnum):
    """Whose word a reference is."""

    OPERATOR = "operator"
    TENANT = "tenant"
    PERSON = "person"


@dataclass(frozen=True, slots=True)
class Namer:
    """One author of references, with the folder that is theirs."""

    kind: NamedBy
    folder: tuple[str, ...] = ()


#: The configuration of this installation: its files, its environment, its fleet file.
OPERATOR = Namer(NamedBy.OPERATOR)


class SecretNotYours(ValueError):
    """The reference names a secret that its author may not name; it names no value."""

    def __init__(self) -> None:
        super().__init__("the reference names a secret of somebody else")


def of_tenant(tenant: str) -> Namer:
    """The administrators of ``tenant``."""
    return Namer(NamedBy.TENANT, ("tenants", tenant))


def of_person(owner: str) -> Namer:
    """The person whose durable owner reference is ``owner``."""
    digest = hashlib.sha256(owner.encode()).hexdigest() if owner else ""
    return Namer(NamedBy.PERSON, ("people", digest))


def may_name(reference: str, by: Namer) -> bool:
    """Whether the author ``by`` may name ``reference``."""
    if by.kind is NamedBy.OPERATOR:
        return True
    scheme, _, target = reference.partition(":")
    parts = target.removeprefix("//").partition("#")[0].split("/")
    if scheme not in _STORES or not _plain(parts) or not _plain(list(by.folder)):
        return False
    # The mount stands before the folder, and something of theirs after it.
    return tuple(parts[1:3]) == by.folder and len(parts) > 3


def _plain(parts: list[str]) -> bool:
    """Only ordinary names: no empty part, no dots that climb, no other spelling."""
    return all(_FOLDER.fullmatch(part) and part.strip(".") for part in parts)


def read_named[Value](reference: str, by: Namer, read: Callable[[str], Value]) -> Value:
    """What ``read`` answers for ``reference``, if its author may name it."""
    if not may_name(reference, by):
        raise SecretNotYours
    return read(reference)
