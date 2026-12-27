"""Typed, immutable declarations for the Arbora operation registry."""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Verb(StrEnum):
    FIND = "find"
    ASK = "ask"
    WHY = "why"
    WRITE = "write"
    ACT = "act"
    MANAGE = "manage"


class Executor(StrEnum):
    CALLER = "caller"
    SERVICE = "service"


class Effect(StrEnum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    ADMIN = "admin"


_ON_THE_PAGE = MappingProxyType({True: "human", False: ""})


class PrincipalRule(StrEnum):
    ANY = "any"
    HUMAN = "human"
    HUMAN_UNDELEGATED = "human_undelegated"
    SERVICE_ONLY = "service_only"
    #: Arbora itself, or the one local person of an installation without sign-in.
    HOST_ONLY = "host_only"
    #: The host's own record of a run, and nobody else, whatever session it works in.
    PROCESS_ONLY = "process_only"

    def admits(
        self,
        kind: str,
        *,
        delegated: bool = False,
        host: bool = False,
        page: bool = False,
        record: bool = False,
    ) -> bool:
        """Whether a caller of this kind may run such an operation.

        ``host`` says that the caller is the arbora process itself; every other service
        account is a guest. ``page`` says that the local person of an installation
        without sign-in asks on arbora's own page, which stands for a human there.
        ``record`` says that the host makes just this call to record its run.
        """
        kinds = {kind, _ON_THE_PAGE[page]}
        refused = {
            PrincipalRule.ANY: False,
            PrincipalRule.HUMAN: "human" not in kinds,
            PrincipalRule.HUMAN_UNDELEGATED: "human" not in kinds or delegated,
            PrincipalRule.SERVICE_ONLY: kind != "service",
            PrincipalRule.HOST_ONLY: (host, kind == "anonymous") == (False, False),
            PrincipalRule.PROCESS_ONLY: not record,
        }
        return not refused[self]


class Confirm(StrEnum):
    NONE = "none"
    PLAN = "plan"
    CONSOLE = "console"


class FreeInRun(StrEnum):
    """When an agent run may do an ordinary write without a question to its person.

    Only for what changes nothing of the person's and nothing outside (ARBORA-OPS-R867.14).
    """

    #: The run's own notes and reports, and what only reads for it.
    ALWAYS = "always"
    #: A write into the scope of the run itself.
    RUN_SCOPE = "run_scope"
    #: A call that only reads, by the registry's class of each tool it uses.
    READS_ONLY = "reads_only"


class OwnThing(StrEnum):
    """An operation that removes a thing of the caller's own (ARBORA-OPS-R918.81).

    The person whose thing it is confirms it, and no operator has to. The operation finds
    only what belongs to the caller, and no argument names another person.
    """

    #: The person confirms the plan that they read.
    CONFIRMED = "confirmed"
    #: It counts only soon after a sign-in with a second factor; else an operator decides.
    FRESH_FACTOR = "fresh_factor"


#: Words of an argument with which a call could reach the thing of somebody else.
_NAMES_A_PERSON = frozenset(
    {
        "account",
        "everybody",
        "on_behalf_of",
        "owner",
        "person",
        "principal",
        "subject",
        "tenant",
        "user",
        "username",
    }
)


def _names_a_person(field: str) -> bool:
    return bool(_NAMES_A_PERSON & {field, *field.split("_")})


class Surface(StrEnum):
    MCP = "mcp"
    HTTP = "http"
    A2A = "a2a"
    CONSOLE = "console"


class ContentOrigin(StrEnum):
    """Where an operation's content comes from (ARBORA-OPS-R042.1)."""

    TRUSTED = "trusted"
    OPEN_WEB = "open_web"


class Idempotency(StrEnum):
    KEY_REQUIRED = "key_required"
    NATURAL = "natural"
    NONE = "none"


class Stability(StrEnum):
    STABLE = "stable"
    BETA = "beta"
    EXPERIMENTAL = "experimental"
    DEPRECATED = "deprecated"


class AuditClass(StrEnum):
    NONE = "none"
    EVENT = "event"
    IDENTITY_CHAIN = "identity_chain"


class SubjectSource(StrEnum):
    PARAM = "param"
    CALLER_TENANT = "caller_tenant"


#: ``medulla:method/<Method>#request`` or ``#result``: one side of one method
#: in the engine's run-time method catalog.
EG_METHOD_REF = re.compile(r"^medulla:method/([A-Za-z][A-Za-z0-9_]*)#(request|result)$")


class EgSchemaRef(BaseModel):
    """The request or result of one method in medulla's run-time catalog.

    The catalog carries no request/result schemas; the engine validates the
    request shape itself. The reference names the method and side so the
    registry digest and the dispatch seam bind to the catalog row.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")
    path: str = Field(pattern=EG_METHOD_REF.pattern)

    @property
    def method(self) -> str:
        match = EG_METHOD_REF.fullmatch(self.path)
        assert match is not None  # guaranteed by the field pattern
        return match.group(1)


def eg_method_ref(method: str, side: Literal["request", "result"]) -> EgSchemaRef:
    """The reference to ``method``'s request or result in the method catalog."""

    return EgSchemaRef(path=f"medulla:method/{method}#{side}")


class EgMethod(BaseModel):
    """A caller-context EG method binding."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["eg"] = "eg"
    service: str = Field(min_length=1)
    op: str = Field(min_length=1)


class Composite(BaseModel):
    """A dotted Arbora service handler binding."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["composite"] = "composite"
    handler: str = Field(pattern=r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")


class SubjectRef(BaseModel):
    """A request path or verified caller tenant checked before service execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    source: SubjectSource = SubjectSource.PARAM
    path: str | None = None

    @model_validator(mode="after")
    def _source_shape(self) -> SubjectRef:
        if self.source is SubjectSource.CALLER_TENANT:
            if self.path is not None:
                raise ValueError("caller tenant subject cannot carry a request path")
        elif not self.path or not self.path.strip() or self.path.startswith("$"):
            raise ValueError("parameter subject requires a non-reserved request path")
        return self


class HttpShape(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(pattern=r"^/")


#: The validation context of a real call. A params model may check a call against the
#: host's settings; an example or a document is validated without it.
CALLED: Mapping[str, bool] = MappingProxyType({"called": True})

#: The tags an operation may carry; each is enforced in the one invoke pipeline.
SOURCE_AUTHORITY = "source_authority"
OP_TAGS = frozenset({SOURCE_AUTHORITY})


#: What only takes a mode away again; a brake that waits for a yes is none.
BRAKES = frozenset({"approvals.bypass.off"})
#: Connector calls, the engine's general methods, and what moves money or grants access.
_NEVER_FREE = (
    "fleet.",
    "eg.",
    "finance.",
    "market.",
    "dca.",
    "identity.",
    "access.",
    "approvals.",
    "policy.",
)


def _never_free(op_id: str) -> bool:
    return op_id.startswith(_NEVER_FREE) and op_id not in BRAKES


class OpSpec(BaseModel):
    """An operation's stable wire identity and authority requirements."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    id: str
    verb: Verb
    summary: str = Field(min_length=1)
    examples: tuple[str, ...] = Field(min_length=1)
    params: type[BaseModel] | EgSchemaRef
    result: type[BaseModel] | EgSchemaRef
    binding: Annotated[EgMethod | Composite, Field(discriminator="kind")]
    executor: Executor = Executor.CALLER
    scopes: frozenset[str] = frozenset()
    executor_scopes: frozenset[str] = frozenset()
    subject: SubjectRef | None = None
    effect: Effect = Effect.READ
    principals: PrincipalRule = PrincipalRule.ANY
    confirm: Confirm | None = None
    surfaces: frozenset[Surface] = frozenset({Surface.MCP, Surface.HTTP, Surface.A2A})
    http: HttpShape | None = None
    idempotency: Idempotency = Idempotency.NONE
    stability: Stability = Stability.STABLE
    remove_in: str | None = None
    audit: AuditClass = AuditClass.NONE
    #: ``None``: an agent run that wants this write asks its person where the engine has
    #: no experience with it yet.
    free_in_run: FreeInRun | None = None
    #: The thing that goes away is the caller's own, and nobody else's.
    own_thing: OwnThing | None = None
    #: Nothing of its arguments reaches another system, an agent or a program. Without this
    #: word a call counts as one that sends its text away (ARBORA-OPS-R918.29.5).
    stays_inside: bool = False
    #: A named read-only function a caller may invoke by name through
    #: ``ontology.functions.invoke`` (ARBORA-OPS-R908); the call runs the
    #: operation itself, under its own scope.
    function: bool = False
    content_origin: ContentOrigin = ContentOrigin.TRUSTED
    #: The one tag mechanism: a closed set of names that the invoke pipeline
    #: enforces. ``source_authority`` marks an operation that reads source
    #: authority; ``invoke`` refuses its result unless it carries the engine's
    #: sources-used-and-why block (ARBORA-FLEET-R052.3).
    tags: frozenset[str] = frozenset()
    #: Params that travel in the request envelope, beside the intent. The invoke pipeline
    #: separates them before validation, plan hashing, audit and reservation, so the plan
    #: digest covers the intent only and a resubmit that adds them matches the plan
    #: (ARBORA-DATA-MARKET-R007.2). The handler reads them from ``ExecutionContext.envelope``.
    envelope: tuple[str, ...] = ()
    #: The secret argument paths of one connector call, set by the invoke pipeline from
    #: the tool's own declaration; ``None`` when none was read. Not part of the contract.
    secret_arguments: frozenset[str] | None = Field(default=None, exclude=True)
    #: The arguments of that call that the tool says are identifiers and no secrets.
    plain_arguments: frozenset[str] = Field(default=frozenset(), exclude=True)
    #: The values that the called tool's schema fixes, for whoever approves the call.
    fixed_values: frozenset[tuple[str, str]] = Field(default=frozenset(), exclude=True)
    #: The digest of the called tool's definition, for the plan (ARBORA-OPS-R918.54).
    definition: str = Field(default="", exclude=True)
    #: A person approves this call also while no rule covers it: a called tool
    #: (ARBORA-OPS-R918.28), or what an agent run asks for (ARBORA-OPS-R867.14).
    built_in_rule: bool = Field(default=False, exclude=True)
    #: A called tool that only a person approves, whatever is switched on (R918.29), or an
    #: operation of which each call in a run is decided by its person (R918.59).
    only_a_person: bool = Field(default=False, exclude=True)
    #: A called tool that pays (ARBORA-OPS-R918.72); arbora's own payments are a fixed list.
    pays: bool = Field(default=False, exclude=True)
    #: Why a called tool has a question of its own (ARBORA-OPS-R867.24): names of reasons.
    asked_because: str = Field(default="", exclude=True)

    @field_validator("tags")
    @classmethod
    def _known_tags(cls, value: frozenset[str]) -> frozenset[str]:
        unknown = value - OP_TAGS
        if unknown:
            raise ValueError(f"unknown operation tag: {sorted(unknown)[0]}")
        return value

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        if not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", value
        ):
            raise ValueError("operation id must be a stable dotted name")
        return value

    @field_validator("examples")
    @classmethod
    def _nonempty_examples(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not example.strip() for example in value):
            raise ValueError("examples must contain nonempty text")
        return value

    def _check_executor_authority(self) -> None:
        if self.executor is Executor.CALLER and (self.executor_scopes or self.subject):
            raise ValueError("caller executor cannot claim service authority")
        if self.executor is Executor.SERVICE and (
            not self.executor_scopes or not self.subject
        ):
            raise ValueError("service executor requires executor_scopes and subject")

    def _check_stability_lifecycle(self) -> None:
        if self.stability is Stability.DEPRECATED and not self.remove_in:
            raise ValueError("deprecated operation requires remove_in")
        if self.stability is not Stability.DEPRECATED and self.remove_in:
            raise ValueError("remove_in is reserved for deprecated operations")

    def _check_function_mark(self) -> None:
        if self.function and (
            self.effect is not Effect.READ or self.verb is not Verb.ASK
        ):
            raise ValueError("a function operation is a read: verb ask, effect read")

    def _check_surfaces_and_audit(self) -> None:
        if not self.surfaces:
            raise ValueError("operation requires at least one surface")
        if self.effect is not Effect.READ and self.audit is AuditClass.NONE:
            raise ValueError("mutating operation requires an audit class")

    def _check_free_in_run(self) -> None:
        """Only an ordinary write of arbora's own can be free for a run."""
        ordinary = (self.effect, self.confirm) == (Effect.WRITE, Confirm.NONE)
        if self.free_in_run and (_never_free(self.id) or not ordinary):
            raise ValueError("only an ordinary own write can be free for an agent run")

    def _check_own_thing(self) -> None:
        """Only a removal of what the caller alone owns is theirs to confirm."""
        if self.own_thing is None:
            return
        fields = getattr(self.params, "model_fields", {"principal": None})
        if self.effect is not Effect.DESTRUCTIVE or any(map(_names_a_person, fields)):
            raise ValueError("an own thing is removed, and no field names a person")

    def _check_confirmed_is_audited(self) -> None:
        if self.confirm is not Confirm.NONE and self.audit is AuditClass.NONE:
            raise ValueError("a confirmed operation requires an audit class")

    def _apply_default_confirm(self) -> None:
        if self.confirm is None:
            default = {Effect.DESTRUCTIVE: Confirm.PLAN, Effect.ADMIN: Confirm.CONSOLE}
            object.__setattr__(self, "confirm", default.get(self.effect, Confirm.NONE))

    @model_validator(mode="after")
    def _authority_shape(self) -> OpSpec:
        self._check_executor_authority()
        self._check_stability_lifecycle()
        self._check_surfaces_and_audit()
        self._check_function_mark()
        self._apply_default_confirm()
        self._check_confirmed_is_audited()
        self._check_free_in_run()
        self._check_own_thing()
        return self
