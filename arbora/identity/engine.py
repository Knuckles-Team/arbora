"""Parse EG's authoritative resolution shape without inventing authority.

Parsing is not authentication. Only the qualified credential-resolution port
may supply these values to an issuer; a user lookup or request body cannot.
The public EG specialization is IdentityReply<RequestContextClaims>, carrying
PrincipalResolution<RequestContextClaims> under kind=resolution/value. The
internal unit-context specialization serializes a null context and is refused.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Self

_CONTEXT_REQUIRED = frozenset(
    {
        "principal",
        "tenant",
        "audience",
        "agent_id",
        "roles",
        "scopes",
        "policy_version",
        "delegation",
    }
)
_RESOLUTION_FIELDS = frozenset(
    {
        "principal_id",
        "username",
        "kind",
        "status",
        "is_bootstrap",
        "roles",
        "groups",
        "scopes",
        "mfa_required",
        "mfa_enrolled",
        "session_mfa_pending",
        "request_context",
    }
)


class IdentityUnavailable(RuntimeError):
    """Required authoritative response is absent or outside its contract."""


class TokensStillCount(IdentityUnavailable):
    """The right is taken, and older tokens of the person could not be ended."""

    def __init__(self) -> None:
        super().__init__(
            "the right is taken, but older tokens could not be ended; repeat"
        )


_WAS_SET = (
    "the account was set to {}, but arbora could not finish its record of that, so "
    "another change under way can undo it; look at the account and send the same call again"
)
_WAS_REFUSED = (
    "the engine refused to set the account to {}, and arbora could not finish its record "
    "of that, so the person can still be put out later; send the same call again"
)


class ChangeUnrecorded(IdentityUnavailable):
    """Arbora could not finish its record of a change of an account.

    The account was set as asked, or the engine refused that. A refusal is not final here,
    because the mark of the call may stand on the record.
    """

    def __init__(self, status: str, told: str = _WAS_SET) -> None:
        super().__init__(told.format(status))

    @classmethod
    def after_a_refusal(cls, status: str) -> Self:
        return cls(status, _WAS_REFUSED)


def _text(value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise IdentityUnavailable("identity field must be a nonempty string")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise IdentityUnavailable("identity field contains control characters")
    return value


def _strings(value: Any, *, scopes: bool = False) -> tuple[str, ...]:
    if type(value) not in (list, tuple):
        raise IdentityUnavailable("identity set must be an explicit array")
    result = tuple(_text(item) for item in value)
    if len(set(result)) != len(result):
        raise IdentityUnavailable("identity set contains duplicates")
    if scopes and any(
        "*" in item or any(char.isspace() for char in item) for item in result
    ):
        raise IdentityUnavailable("scope must be an exact capability token")
    return result


def _shape(value: Any, required: frozenset[str], optional: frozenset[str]) -> None:
    if not isinstance(value, Mapping):
        raise IdentityUnavailable("identity response must be an object")
    if not required <= value.keys() or value.keys() - required - optional:
        raise IdentityUnavailable("identity response fields disagree with contract")


def _context(value: Any) -> Mapping[str, Any]:
    _shape(value, _CONTEXT_REQUIRED, frozenset({"node", "priority"}))
    result: dict[str, Any] = {}
    for name in _CONTEXT_REQUIRED - {"roles", "scopes", "delegation"}:
        result[name] = _text(value[name])
    for name in ("roles", "scopes", "delegation"):
        result[name] = _strings(value[name], scopes=name == "scopes")
    for name in ("node", "priority"):
        if name in value:
            result[name] = None if value[name] is None else _text(value[name])
    # This slice has no qualified per-hop delegation authority.
    if result["agent_id"] != result["principal"] or result["delegation"]:
        raise IdentityUnavailable("delegated issuance authority is unavailable")
    return MappingProxyType(result)


@dataclass(frozen=True, slots=True, repr=False)
class SessionRecord:
    """Parsed durable facts; this value alone is never authentication proof."""

    session_ref: str
    tenant: str
    principal_id: str
    absolute_expires_at_ms: int
    idle_expires_at_ms: int
    mfa_at_ms: int | None

    def __post_init__(self) -> None:
        for value in (self.session_ref, self.tenant, self.principal_id):
            _text(value)
        if len(self.session_ref) > 256:
            raise IdentityUnavailable("session reference exceeds bound")
        for timestamp in (self.absolute_expires_at_ms, self.idle_expires_at_ms):
            self._timestamp(timestamp)
        if self.mfa_at_ms is not None:
            self._timestamp(self.mfa_at_ms)

    @staticmethod
    def _timestamp(value: Any) -> None:
        if type(value) is not int or not 0 <= value <= 2**64 - 1:
            raise IdentityUnavailable("session timestamp must be an explicit uint64")

    @classmethod
    def parse(cls, value: Any) -> "SessionRecord":
        _shape(value, frozenset(cls.__dataclass_fields__), frozenset())
        return cls(**dict(value))


@dataclass(frozen=True, slots=True, repr=False)
class Resolution:
    """Immutable parsed response, not a constructible authentication proof."""

    principal_id: str
    username: str
    kind: str
    status: str
    is_bootstrap: bool
    roles: tuple[str, ...]
    groups: tuple[str, ...]
    scopes: tuple[str, ...]
    mfa_required: bool
    mfa_enrolled: bool
    session_mfa_pending: bool
    request_context: Mapping[str, Any]
    session_record: SessionRecord | None = field(default=None, compare=False)

    def _validate_identity_shape(self) -> None:
        for name in ("principal_id", "username", "kind", "status"):
            _text(getattr(self, name))
        if self.kind not in {"human", "service"}:
            raise IdentityUnavailable("unknown principal kind")
        if self.status != "active":
            raise PermissionError("principal is not active")

    def _validate_mfa_flags(self) -> None:
        for name in (
            "is_bootstrap",
            "mfa_required",
            "mfa_enrolled",
            "session_mfa_pending",
        ):
            if type(getattr(self, name)) is not bool:
                raise IdentityUnavailable("identity flag must be an explicit boolean")
        if self.session_mfa_pending or (self.mfa_required and not self.mfa_enrolled):
            raise PermissionError("required second factor is incomplete")

    def _reconcile_context(self) -> None:
        for name in ("roles", "groups", "scopes"):
            object.__setattr__(
                self, name, _strings(getattr(self, name), scopes=name == "scopes")
            )
        context = _context(self.request_context)
        if context["principal"] != self.principal_id or any(
            set(context[name]) != set(getattr(self, name))
            for name in ("roles", "scopes")
        ):
            raise IdentityUnavailable("resolution and request context disagree")
        object.__setattr__(self, "request_context", context)

    def __post_init__(self) -> None:
        self._validate_identity_shape()
        self._validate_mfa_flags()
        self._reconcile_context()
        if self.session_record is not None:
            record = self.session_record
            if not isinstance(record, SessionRecord):
                raise IdentityUnavailable("explicit session record required")
            if (
                record.principal_id != self.principal_id
                or record.tenant != self.request_context["tenant"]
            ):
                raise IdentityUnavailable("session record and resolution disagree")

    @classmethod
    def parse(cls, value: Any) -> "Resolution":
        _shape(value, _RESOLUTION_FIELDS, frozenset({"session_record"}))
        fields = dict(value)
        if "session_record" in fields:
            fields["session_record"] = SessionRecord.parse(fields["session_record"])
        return cls(**fields)

    @classmethod
    def from_reply(cls, reply: Any) -> "Resolution":
        _shape(reply, frozenset({"kind", "value"}), frozenset())
        if reply["kind"] != "resolution":
            raise IdentityUnavailable("identity reply is not a resolution")
        return cls.parse(reply["value"])

    def narrow(self, scopes: tuple[str, ...]) -> "Resolution":
        """Intersect without reconstructing authority from roles."""
        ceiling = _strings(scopes, scopes=True)
        effective = tuple(sorted(set(self.scopes) & set(ceiling)))
        return replace(
            self,
            scopes=effective,
            request_context={**self.request_context, "scopes": effective},
        )
