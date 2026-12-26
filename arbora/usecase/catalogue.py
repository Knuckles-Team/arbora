"""The bundled use-case catalogue, validated against the catalogue's own schema.

ARBORA-FLEET-R099.5: the catalogue is built, not committed. The page that
publishes the use cases also publishes one versioned JSON document and the JSON
Schema that describes it (``usecase-catalogue/2``). The build
(``scripts/bundle_usecase_catalogue.py``) fetches both from the pinned version
(``arbora/usecase/catalogue-pin.json``), validates the document against that
schema and bundles the pair into ``arbora/usecase/data/``, a generated file
that is never committed. This module reads the bundle back, re-validates it
against the schema the bundle carries, checks what a schema cannot (the step
graph, the approvals, the connector and agent references) and exposes the typed
case view that the prompt serving (ARBORA-FLEET-R099.1 to R099.4) and the run
compilation (ARBORA-FLEET-R100) read. There is one schema; the earlier question
form is gone.

A bundle that is absent serves no use-case prompts and says so by name (the
ARBORA-FLEET-R044.3 pattern). A bundle that is present but invalid is an error,
not a degraded start (the ARBORA-FLEET-R044.2 pattern: malformed is an error).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "ARBORA_OWNER",
    "BUNDLE_SCHEMA",
    "CATALOGUE_SCHEMA",
    "AnswerStatement",
    "Approval",
    "CaseConnector",
    "CaseStep",
    "CatalogueInvalidError",
    "InputSource",
    "UsecaseCase",
    "UsecaseCatalogue",
    "builtin_agent_prompts",
    "ARBORA_OWNER",
    "BUILTIN_PREFIX",
    "bundle_path",
    "load_usecase_catalogue",
    "served_agent_prompts",
    "uncovered_builtin_agents",
    "unknown_arbora_agents",
]

#: The envelope this module reads (arbora-owned); the catalogue document and its
#: schema inside it are the catalogue's own contract.
BUNDLE_SCHEMA = "knuckles-ecosystem/usecase-catalogue/bundle-v2"

#: The one catalogue schema this version of arbora reads. An unknown schema,
#: the earlier question form included, is refused by name.
CATALOGUE_SCHEMA = "usecase-catalogue/2"

#: An agent reference names a served prompt: ``<owner>/prompts/<name>``.
_AGENT_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*/prompts/[A-Za-z0-9][A-Za-z0-9._-]*$")

#: The owner whose prompts live in this package.
ARBORA_OWNER = "arbora"

#: The prompt of a built-in agent is ``builtin-<agent id>``.
BUILTIN_PREFIX = "builtin-"

_BUNDLE_DIR = Path(__file__).resolve().parent / "data"

#: The bundled catalogue's file name under the package data.
BUNDLE_FILENAME = "usecase-catalogue.json"

#: The fleet tools one run phase may name (the ``agents.plan_run`` bound).
MAX_PHASE_TOOLS = 16


def bundle_path() -> Path:
    """Where the build-time bundle lands (ARBORA-FLEET-R099.5)."""
    return _BUNDLE_DIR / BUNDLE_FILENAME


class CatalogueInvalidError(RuntimeError):
    """The bundle, or one case of it, fails the catalogue's contract.

    ``CATALOGUE_INVALID`` names a bundle or schema fault; ``CASE_INVALID`` names
    one case and the violation. Nothing is served from a bundle that failed.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class CaseConnector(BaseModel):
    """One connector a case needs and the oldest release that serves its tools."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str = Field(min_length=1)
    min_version: str = ""


class InputSource(BaseModel):
    """Where one input comes from: the person, an earlier step or a stored record."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)

    from_: Literal["person", "step", "record"] = Field(alias="from")
    ref: str = ""


class CaseStep(BaseModel):
    """One node of a case's step graph."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str = Field(min_length=1)
    kind: Literal["read", "reason", "act", "input"]
    label: str = ""
    after: tuple[str, ...] = ()
    connector: str = ""
    tool: str = ""
    agent: str = ""
    operation: Mapping[str, Any] | None = None
    source: InputSource | None = None


class Approval(BaseModel):
    """One approval point: the act step it stops, who answers and the rule."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    step: str = Field(min_length=1)
    label: str = ""
    who: str = ""
    rules: tuple[Mapping[str, Any], ...] = ()


class AnswerStatement(BaseModel):
    """One sentence of the answer and the steps that evidence it."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)

    text: str = Field(min_length=1)
    from_: tuple[str, ...] = Field(default=(), alias="from")


class UsecaseCase(BaseModel):
    """One use case: everything a run needs, as the catalogue publishes it."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str = Field(min_length=1)
    title: str = ""
    question: str = Field(min_length=1)
    availability: Literal["works_today", "next_release", "planned"]
    connectors: tuple[CaseConnector, ...] = ()
    agents: tuple[str, ...] = ()
    steps: tuple[CaseStep, ...] = Field(min_length=1)
    approvals: tuple[Approval, ...] = ()
    answer_intro: str = ""
    answer_statements: tuple[AnswerStatement, ...] = ()
    urgency: int = 0

    @property
    def is_native(self) -> bool:
        """True when the case needs no connector."""
        return not self.connectors

    @property
    def connector_ids(self) -> tuple[str, ...]:
        return tuple(connector.id for connector in self.connectors)

    def agent_refs(self, owner: str = ARBORA_OWNER) -> tuple[str, ...]:
        """This case's agent references under one owner."""
        prefix = f"{owner}/prompts/"
        return tuple(agent for agent in self.agents if agent.startswith(prefix))


def _case_from(entry: Mapping[str, Any]) -> UsecaseCase:
    answer = entry.get("answer") or {}
    data = dict(entry)
    data["answer_intro"] = answer.get("intro", "")
    data["answer_statements"] = answer.get("statements", [])
    return UsecaseCase.model_validate(data)


def _invalid(case_id: str, detail: str) -> CatalogueInvalidError:
    return CatalogueInvalidError("CASE_INVALID", f"{case_id}: {detail}")


def _check_connectors_used(case: UsecaseCase) -> None:
    declared = set(case.connector_ids)
    for step in case.steps:
        if step.connector and step.connector not in declared:
            raise _invalid(
                case.id,
                f"step {step.id} uses connector {step.connector!r} the case does not declare",
            )


def _check_inputs_and_approvals(case: UsecaseCase, ids: list[str]) -> None:
    for step in case.steps:
        if step.kind == "input" and step.source is None:
            raise _invalid(
                case.id, f"input step {step.id} says nowhere where it comes from"
            )
    approved = {approval.step for approval in case.approvals}
    for approval in case.approvals:
        if approval.step not in ids:
            raise _invalid(case.id, f"an approval names unknown step {approval.step!r}")
    for step in case.steps:
        if step.kind == "act" and step.id not in approved:
            raise _invalid(case.id, f"act step {step.id} has no approval point")


def _check_answer(case: UsecaseCase, ids: list[str]) -> None:
    for statement in case.answer_statements:
        unknown = [name for name in statement.from_ if name not in ids]
        if unknown:
            raise _invalid(
                case.id, f"an answer statement cites unknown steps {unknown}"
            )


def _check_steps(case: UsecaseCase) -> None:
    ids = [step.id for step in case.steps]
    if len(set(ids)) != len(ids):
        raise _invalid(case.id, "a step id is used twice")
    _check_connectors_used(case)
    _check_inputs_and_approvals(case, ids)
    _check_answer(case, ids)
    tools = {(s.connector, s.tool) for s in case.steps if s.kind != "input" and s.tool}
    if len(tools) > MAX_PHASE_TOOLS:
        raise _invalid(
            case.id,
            f"names {len(tools)} tools; a run carries at most {MAX_PHASE_TOOLS}",
        )


def _check_case(case: UsecaseCase) -> None:
    for agent in case.agents:
        if not _AGENT_REF_RE.match(agent):
            raise _invalid(
                case.id, f"agent {agent!r} is not an <owner>/prompts/<name> reference"
            )
    if len(set(case.connector_ids)) != len(case.connectors):
        raise _invalid(case.id, "a connector is declared twice")
    if case.availability == "next_release" and not all(
        c.min_version for c in case.connectors
    ):
        raise _invalid(case.id, "needs the next release but names no minimum version")
    _check_steps(case)
    # The graph itself (unknown dependency, cycle) is refused by the step graph
    # with the run loop's own codes; load runs it so a broken case never serves.
    from arbora.usecase.step_graph import step_graph_for

    step_graph_for(case)


def _check_systems(cases: tuple[UsecaseCase, ...], systems: Mapping[str, Any]) -> None:
    """Every connector a case declares is a system the catalogue describes."""
    for case in cases:
        unknown = [c for c in case.connector_ids if systems and c not in systems]
        if unknown:
            raise _invalid(
                case.id, f"connectors {unknown} are not in the catalogue's systems"
            )


class UsecaseCatalogue:
    """A loaded, validated catalogue bundle."""

    def __init__(
        self,
        cases: tuple[UsecaseCase, ...],
        *,
        upstream: Mapping[str, Any],
        systems: Mapping[str, Any] = MappingProxyType({}),
        source: Path | None = None,
    ) -> None:
        self._cases = cases
        self._by_id = {case.id: case for case in cases}
        if len(self._by_id) != len(cases):
            raise CatalogueInvalidError(
                "CATALOGUE_INVALID", "the bundle holds a duplicate case id"
            )
        self.upstream = dict(upstream)
        self.systems = dict(systems)
        self.source = source
        _check_systems(cases, self.systems)

    @property
    def cases(self) -> tuple[UsecaseCase, ...]:
        return self._cases

    @property
    def native_cases(self) -> tuple[UsecaseCase, ...]:
        return tuple(case for case in self._cases if case.is_native)

    def case(self, case_id: str) -> UsecaseCase:
        """One case by id; an unknown id is the caller's refusal to raise."""
        found = self._by_id.get(case_id)
        if found is None:
            raise KeyError(case_id)
        return found


def builtin_agent_prompts(prompts_dir: Path | None = None) -> tuple[str, ...]:
    """The stems of the data-only prompts under ``arbora/prompts``."""
    directory = prompts_dir if prompts_dir is not None else _package_prompts_dir()
    if not directory.is_dir():
        return ()
    return tuple(sorted(path.stem for path in directory.glob("*.json")))


def served_agent_prompts(prompts_dir: Path | None = None) -> tuple[str, ...]:
    """The prompt stems of the agents a person talks to: the built-in catalogue's.

    The internal prompt files under ``arbora/prompts`` that no catalogue entry
    serves (configuration and competency-question prompts) are not agents and
    need no use case. With ``prompts_dir`` (a test double of the package's own
    prompts) every prompt in it counts.
    """
    if prompts_dir is not None:
        return builtin_agent_prompts(prompts_dir)
    from arbora.builtin_agents import BUILTIN_AGENTS

    return tuple(sorted(spec.prompt for spec in BUILTIN_AGENTS))


def _agents_of_servable_cases(catalogue: UsecaseCatalogue) -> set[str]:
    servable = (c for c in catalogue.cases if c.availability != "planned")
    return {agent for case in servable for agent in case.agents}


def uncovered_builtin_agents(
    catalogue: UsecaseCatalogue, served: tuple[str, ...]
) -> tuple[str, ...]:
    """The served built-in agents no servable case names (ARBORA-FLEET-R099.4).

    A ``planned`` case is never served, so it does not cover an agent that ships:
    only ``works_today`` and ``next_release`` cases count."""
    named = _agents_of_servable_cases(catalogue)
    return tuple(
        stem for stem in served if f"{ARBORA_OWNER}/prompts/{stem}" not in named
    )


def unknown_arbora_agents(
    catalogue: UsecaseCatalogue, prompts_dir: Path | None = None
) -> tuple[tuple[str, str], ...]:
    """The (case, agent) pairs that name an arbora prompt that does not exist."""
    known = set(builtin_agent_prompts(prompts_dir))
    prefix = f"{ARBORA_OWNER}/prompts/"
    return tuple(
        (case.id, agent)
        for case in catalogue.cases
        for agent in case.agent_refs()
        if agent.removeprefix(prefix) not in known
    )


def _package_prompts_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "prompts"


def _require_bundle_schema(document: Mapping[str, Any]) -> Mapping[str, Any]:
    if document.get("bundle_schema") != BUNDLE_SCHEMA:
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID",
            f"the bundle schema is {document.get('bundle_schema')!r}, expected {BUNDLE_SCHEMA!r}",
        )
    return document


def _read_bundle_document(path: Path) -> Mapping[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID", f"{path} is not readable JSON: {exc}"
        ) from exc
    if not isinstance(document, Mapping):
        raise CatalogueInvalidError("CATALOGUE_INVALID", "the bundle is not an object")
    return _require_bundle_schema(document)


def validate_document(document: Any, schema: Any) -> Mapping[str, Any]:
    """Validate one published catalogue document against its published schema.

    The document's own ``schema`` field must be the one this arbora reads; the
    JSON Schema then decides the shape. The first violation is named.
    """
    from jsonschema import Draft202012Validator

    if not isinstance(document, Mapping) or document.get("schema") != CATALOGUE_SCHEMA:
        found = document.get("schema") if isinstance(document, Mapping) else None
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID",
            f"the catalogue schema is {found!r}, this arbora reads {CATALOGUE_SCHEMA!r}",
        )
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID", f"the catalogue's schema is invalid: {exc}"
        ) from exc
    errors = sorted(
        Draft202012Validator(schema).iter_errors(document), key=lambda e: list(e.path)
    )
    if errors:
        first = errors[0]
        where = "/".join(str(part) for part in first.path) or "<root>"
        raise CatalogueInvalidError("CATALOGUE_INVALID", f"at {where}: {first.message}")
    return document


def catalogue_from_document(
    document: Mapping[str, Any],
    *,
    upstream: Mapping[str, Any],
    source: Path | None = None,
) -> UsecaseCatalogue:
    """Type and cross-check an already schema-valid document."""
    cases = []
    for entry in document.get("use_cases", []):
        case_id = entry.get("id", "?") if isinstance(entry, Mapping) else "?"
        try:
            case = _case_from(entry)
        except Exception as exc:
            raise CatalogueInvalidError("CASE_INVALID", f"{case_id}: {exc}") from exc
        _check_case(case)
        cases.append(case)
    systems = document.get("systems")
    return UsecaseCatalogue(
        tuple(cases),
        upstream=upstream,
        systems=systems if isinstance(systems, Mapping) else {},
        source=source,
    )


def load_usecase_catalogue(path: Path) -> UsecaseCatalogue:
    """Read and validate one bundled catalogue; nothing is served from a failed one."""
    bundle = _read_bundle_document(path)
    document = validate_document(
        bundle.get("catalogue"), bundle.get("catalogue_schema")
    )
    upstream = bundle.get("upstream")
    return catalogue_from_document(
        document,
        upstream=upstream if isinstance(upstream, Mapping) else {},
        source=path,
    )
