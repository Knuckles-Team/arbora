"""Who may use a server that arbora calls with the login of the installation.

Every signed-in person comes in there with the same login, so the server sees no
difference between them. Arbora asks who it is: the readers of the server's sources read
live too, and its writers change something (ARBORA-IDENTITY-R047). A server that is called
with each person's own login judges its people itself.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.api.domain.ingest.source_readers import EVERYBODY, SourceReaders
from arbora.api.invoke.action_class import NOT_A_READER, NOT_A_WRITER
from arbora.security import anonymous

__all__ = ["OPEN", "SourceAccess", "bind_source_readers", "entries_of"]

_ADMINISTRATORS_OPEN = (
    "Arbora uses one login for everybody at this server. "
    "Ask an administrator to add you or your group with fleet.server.set_readers."
)
_OWNER_OPENS = (
    "This server uses the login of one person. "
    "Ask that person to add you with fleet.server.set_readers."
)


def entries_of(caller: Any) -> frozenset[str]:
    """The entries of a list of readers that name this caller.

    The roles and groups are those of the engine's directory, read for this request.
    """
    actor = getattr(getattr(caller, "session", None), "actor", None)
    roles = getattr(actor, "roles", None) or ()
    groups = getattr(actor, "groups", None) or ()
    people = {EVERYBODY} if getattr(actor, "person_id", "") else set()
    return frozenset(
        {
            str(getattr(caller, "principal", "")),
            *people,
            *(f"idm:{role}" for role in roles),
            *(f"group:{group}" for group in groups),
        }
    )


class SourceAccess:
    """Compares a caller with the readers and the writers of a server.

    Arbora itself and the one local person of an installation without sign-in are not
    compared: there is nobody else whom a list could name.
    """

    def __init__(self, readers: SourceReaders) -> None:
        self._readers = readers
        #: The last actor and its entries: a search asks about one caller many times.
        self._last: tuple[Any, frozenset[str]] = (None, frozenset())

    def _entries(self, caller: Any) -> frozenset[str]:
        known, entries = self._last
        if known is not caller or caller is None:
            entries = entries_of(caller)
            self._last = (caller, entries)
        return entries

    def may_open(self, server: str, caller: Any) -> bool:
        """Whether the caller may see the server at all: as a reader or as a writer."""
        lists = (self._readers, self._readers.writers)
        return any(self._names(who, server, caller) for who in lists)

    def require_open(self, server: str, caller: Any) -> None:
        """Refuse a caller whom neither list of the server names."""
        if not self.may_open(server, caller):
            self._refuse(server, NOT_A_READER)

    def require(self, server: str, caller: Any, *, reads: bool) -> None:
        """Refuse who is on neither list, and a change of who is no writer.

        A writer reads too: most changes answer with what they changed.
        """
        self.require_open(server, caller)
        if not reads and not self._names(self._readers.writers, server, caller):
            self._refuse(server, NOT_A_WRITER)

    def _names(
        self, who: Callable[[str], tuple[str, ...]], server: str, caller: Any
    ) -> bool:
        if self._is_compared(server, caller):
            return not self._entries(caller).isdisjoint(who(server))
        return True

    def _is_compared(self, server: str, caller: Any) -> bool:
        alone = getattr(caller, "own_process", False) or anonymous.enabled()
        return not alone and self._readers.is_shared(server)

    def _refuse(self, server: str, reason: str) -> None:
        from arbora.api.invoke.pipeline import OperationRefused

        owned = bool(self._readers.owner(server))
        raise OperationRefused(
            "POLICY_DENIED",
            {
                "reason": reason,
                "connector": server,
                "next_step": _OWNER_OPENS if owned else _ADMINISTRATORS_OPEN,
            },
        )


class _Open(SourceAccess):
    """The rules of a composition that has no people, such as a client's own fleet."""

    def __init__(self) -> None:
        super().__init__(SourceReaders())

    def _is_compared(self, server: str, caller: Any) -> bool:
        return False


OPEN = _Open()


def bind_source_readers(readers: SourceReaders, mux: Any) -> SourceReaders:
    """``readers`` over the running fleet: its entries and the registry in memory."""
    from arbora.fleet.oauth_brokers import answers_per_person
    from arbora.fleet.server_registry import registry_view

    def config_of(name: str) -> Any:
        listed = mux.load_catalog().get(name)
        return listed or getattr(mux.children.get(name), "cfg", None)

    def registered(name: str) -> Any:
        view = registry_view()
        return None if view is None else view.get(name)

    readers.bind(config_of, registered, answers_per_person)
    return readers
