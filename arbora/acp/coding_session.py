"""Coding admission policy; permission exchange and transport remain unavailable."""

from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum

from .session_policy import (
    AcpRefusal,
    AcpRefusalReason,
    AcpSessionAdmission,
    AcpSessionPolicy,
    AcpSessionSnapshot,
    PrincipalContext,
)


class ClientCapability(StrEnum):
    """Closed ACP capability vocabulary admitted by Arbora."""

    READ_TEXT_FILE = "fs/read_text_file"
    WRITE_TEXT_FILE = "fs/write_text_file"
    TERMINAL_CREATE = "terminal/create"
    TERMINAL_OUTPUT = "terminal/output"
    TERMINAL_WAIT_FOR_EXIT = "terminal/wait_for_exit"
    TERMINAL_KILL = "terminal/kill"
    TERMINAL_RELEASE = "terminal/release"
    LIST_FILES = "fs/list_files"
    SEARCH_FILES = "fs/search_files"
    REQUEST_PERMISSION = "session/request_permission"


#: Steps that change nothing; the client still keeps them inside its folder.
READS = frozenset(
    {
        ClientCapability.READ_TEXT_FILE,
        ClientCapability.LIST_FILES,
        ClientCapability.SEARCH_FILES,
    }
)


def _validate_root(root: str) -> None:
    if not isinstance(root, str) or not root.strip():
        raise ValueError("workspace root must be a non-empty string")


@dataclass(frozen=True)
class CodingSessionRequest:
    """Client-declared root and capabilities; neither is a grant."""

    workspace_root: str
    client_capabilities: frozenset[ClientCapability]

    def __post_init__(self) -> None:
        _validate_root(self.workspace_root)
        object.__setattr__(
            self,
            "client_capabilities",
            frozenset(ClientCapability(item) for item in self.client_capabilities),
        )


@dataclass(frozen=True)
class WorkspaceGrant:
    """Future permission record; constructing a record confers no authority."""

    root: str
    capability: ClientCapability
    standing: bool

    def __post_init__(self) -> None:
        _validate_root(self.root)
        object.__setattr__(self, "capability", ClientCapability(self.capability))
        if not isinstance(self.standing, bool):
            raise ValueError("standing must be a boolean")


@dataclass(frozen=True)
class CodingSessionAdmitted:
    """Immutable admission snapshot, with no permission issuer attached yet."""

    snapshot: AcpSessionSnapshot
    request: CodingSessionRequest
    grants: tuple[WorkspaceGrant, ...] = field(default=(), init=False)


@dataclass(frozen=True)
class EffectDecision:
    """One in-memory permission result; it never performs the effect."""

    outcome: str
    refusal_reason: AcpRefusalReason | None = None


class CodingSessionAdmission:
    """Extend session policy without performing or forwarding host effects."""

    def __init__(
        self, policy: AcpSessionPolicy, *, trusted_roots: frozenset[str]
    ) -> None:
        self._sessions = AcpSessionAdmission(policy)
        self._standing_grants: dict[
            tuple[PrincipalContext, datetime, str], set[ClientCapability]
        ] = {}
        self._trusted_roots = frozenset(trusted_roots)
        for root in self._trusted_roots:
            _validate_root(root)

    def admit(
        self,
        principal: PrincipalContext | None,
        request: CodingSessionRequest,
        *,
        chat_adapter_available: bool,
        now: datetime | None = None,
    ) -> CodingSessionAdmitted:
        snapshot = self._sessions.admit(
            principal, chat_adapter_available=chat_adapter_available, now=now
        )
        if request.workspace_root not in self._trusted_roots:
            raise AcpRefusal(AcpRefusalReason.UNTRUSTED_ROOT)
        return CodingSessionAdmitted(snapshot, request)

    def _checked(
        self,
        session: CodingSessionAdmitted,
        method: str,
        *,
        client_connected: bool,
        chat_adapter_available: bool,
        now: datetime | None,
    ) -> tuple[AcpSessionSnapshot, ClientCapability]:
        """The live session and the declared step, or the typed reason for a refusal."""
        snapshot = self._sessions.check_message(
            session.snapshot, chat_adapter_available=chat_adapter_available, now=now
        )
        if session.request.workspace_root not in self._trusted_roots:
            raise AcpRefusal(AcpRefusalReason.UNTRUSTED_ROOT)
        if not client_connected:
            raise AcpRefusal(AcpRefusalReason.CLIENT_DISCONNECTED)
        if method not in session.request.client_capabilities:
            raise AcpRefusal(AcpRefusalReason.CAPABILITY_NOT_DECLARED)
        return snapshot, ClientCapability(method)

    def check_capability(
        self,
        session: CodingSessionAdmitted,
        method: str,
        *,
        client_connected: bool,
        chat_adapter_available: bool,
        now: datetime | None = None,
    ) -> CodingSessionAdmitted:
        """Check a declared read; no caller-supplied grant can enable effects."""
        snapshot, capability = self._checked(
            session,
            method,
            client_connected=client_connected,
            chat_adapter_available=chat_adapter_available,
            now=now,
        )
        if capability not in READS:
            raise AcpRefusal(AcpRefusalReason.PERMISSION_REQUIRED)
        return replace(session, snapshot=snapshot)

    def decide_effect(
        self,
        session: CodingSessionAdmitted,
        method: str,
        *,
        client_connected: bool,
        chat_adapter_available: bool,
        can_stand: bool = True,
        permission_answer: str | None = None,
        now: datetime | None = None,
    ) -> EffectDecision:
        """Apply one client answer for an admitted capability without forwarding it.

        ``can_stand`` says whether a yes for the whole session can cover this effect.
        Only a plain edit can; a command never does.
        """
        snapshot, capability = self._checked(
            session,
            method,
            client_connected=client_connected,
            chat_adapter_available=chat_adapter_available,
            now=now,
        )
        if capability in READS:
            return EffectDecision("granted")
        if not can_stand or capability is not ClientCapability.WRITE_TEXT_FILE:
            return _ONCE.get(permission_answer, _NO_YES)
        key = (snapshot.principal, snapshot.admitted_at, session.request.workspace_root)
        granted = self._standing_grants.setdefault(key, set())
        if capability in granted:
            return EffectDecision("standing")
        if permission_answer == "allow_always":
            granted.add(capability)
            return EffectDecision("granted")
        return _ONCE.get(permission_answer, _NO_YES)


#: What an answer means for this one effect; every other answer is no yes.
_ONCE: dict[str | None, EffectDecision] = {
    "allow_once": EffectDecision("granted"),
    "reject": EffectDecision("denied", AcpRefusalReason.PERMISSION_DENIED),
}
_NO_YES = EffectDecision("permission_required", AcpRefusalReason.PERMISSION_REQUIRED)


def trusted_roots_from_config() -> frozenset[str]:
    """The ``ACP_TRUSTED_ROOTS`` list of ``~/.config/arbora/config.json``.

    Absolute paths only; the default is empty, which admits nothing. A root
    matches a session only by exact string equality (ARBORA-ACP-R001.4).
    """
    import json

    from arbora.core.environment import read_env

    raw = read_env("ACP_TRUSTED_ROOTS")
    roots = json.loads(raw) if isinstance(raw, str) and raw else raw or []
    if not isinstance(roots, (list, tuple)) or not all(
        isinstance(root, str) and root.startswith("/") for root in roots
    ):
        raise ValueError("ACP_TRUSTED_ROOTS must be a list of absolute paths")
    return frozenset(roots)
