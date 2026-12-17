"""The bundled use-case catalogue, validated against the provider's schema.

ARBORA-FLEET-R099.5: the catalogue is built, not committed. The build
(``scripts/bundle_usecase_catalogue.py``) fetches it from the pinned version of
the organisation catalogue repository (``arbora/usecase/catalogue-pin.json``),
validates every question against the provider's own
``contracts/usecase-question.schema.json`` (ORG-CATALOGUE-R012.3) and bundles
the result into ``arbora/usecase/data/`` — a generated file that is never
committed. This module reads that bundle back, re-validates every question
against the schema the bundle carries, and exposes the typed question view the
prompt serving (ARBORA-FLEET-R099.1 to R099.4) and the run admission
(ARBORA-FLEET-R100) read.

A bundle that is absent serves no use-case prompts and says so by name (the
ARBORA-FLEET-R044.3 pattern). A bundle that is present but invalid is an error,
not a degraded start (the ARBORA-FLEET-R044.2 pattern: malformed is an error).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

logger = logging.getLogger(__name__)

__all__ = [
    "BUNDLE_SCHEMA",
    "QUESTION_CLASSES",
    "CatalogueInvalidError",
    "UsecaseCatalogue",
    "UsecaseHop",
    "UsecaseQuestion",
    "builtin_agent_prompts",
    "bundle_path",
    "load_usecase_catalogue",
    "uncovered_builtin_agents",
]

#: The bundle envelope this module reads (arbora-owned; the question schema
#: inside it is the provider's own contract).
BUNDLE_SCHEMA = "knuckles-ecosystem/usecase-catalogue/bundle-v1"

#: The four question classes of ORG-CATALOGUE-R012: a native question requires
#: no connector, the others name exactly the connectors their hops read.
QUESTION_CLASSES = frozenset(
    {"native", "single-connector", "two-connector", "multi-connector"}
)

#: An agent reference names a served prompt: ``<owner>/prompts/<name>``
#: (ORG-CATALOGUE-R009.1). The owner is a repository or package that serves the
#: prompt; the name is its ``prompts/<name>.json`` stem.
_AGENT_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*/prompts/[A-Za-z0-9][A-Za-z0-9._-]*$")

#: The owner whose prompts live in this package.
ARBORA_OWNER = "arbora"

_BUNDLE_DIR = Path(__file__).resolve().parent / "data"

#: The bundled catalogue's file name under the package data.
BUNDLE_FILENAME = "usecase-catalogue.json"


def bundle_path() -> Path:
    """Where the build-time bundle lands (ARBORA-FLEET-R099.5)."""
    return _BUNDLE_DIR / BUNDLE_FILENAME


class CatalogueInvalidError(RuntimeError):
    """The bundle, or one question of it, fails the provider's contract.

    The message names the question and the schema violation, never a partial
    serve: a catalogue that fails ORG-CATALOGUE-R012.3 validation is
    ``CATALOGUE_INVALID`` (ARBORA-FLEET-R099.5), and inside a bundle a single
    bad question is ``QUESTION_METADATA_INVALID`` (ORG-CATALOGUE-R012.3).
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class UsecaseHop(BaseModel):
    """One hop of a question's dependency graph (ORG-CATALOGUE-R011).

    ``after`` names the hops this hop needs; an empty tuple means it may run as
    soon as the run starts. Entries are 1-based hop positions or hop node names;
    :mod:`arbora.usecase.hop_graph` resolves and refuses them.
    """

    model_config = ConfigDict(extra="ignore")

    node: str
    after: tuple[int | str, ...] = ()
    hop_class: str = Field(default="", alias="class")
    via: str = ""
    join_state: str = ""
    join_ref: str = ""


class UsecaseQuestion(BaseModel):
    """One catalogue question as the provider's schema declares it.

    The provider's JSON Schema is the contract gate (validated at bundle load);
    this model is arbora's typed view of the fields the serving and the run
    admission read. Unknown provider keys are ignored, never rejected: schema
    evolution belongs to the provider, and every field arbora reads is named
    here.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str = Field(min_length=1)
    title: str = ""
    role: str = ""
    question: str = ""
    class_: str = Field(alias="class")
    required_connectors: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    competency_question: Any = None
    hops: tuple[UsecaseHop, ...] = ()
    actions: tuple[Mapping[str, Any], ...] = ()
    checks: tuple[Any, ...] = ()
    domains: tuple[str, ...] = ()
    missing: tuple[Any, ...] = ()
    hop_count: int = 0
    showcase: int = 0
    urgency: int = 0

    @model_validator(mode="after")
    def _shape_is_the_contract(self) -> UsecaseQuestion:
        if self.class_ not in QUESTION_CLASSES:
            raise ValueError(
                f"QUESTION_METADATA_INVALID: {self.id} class {self.class_!r} "
                f"is not one of {sorted(QUESTION_CLASSES)}"
            )
        for agent in self.agents:
            if not _AGENT_REF_RE.match(agent):
                raise ValueError(
                    f"QUESTION_METADATA_INVALID: {self.id} agent {agent!r} "
                    "is not an <owner>/prompts/<name> reference"
                )
        if self.class_ == "native" and self.required_connectors:
            raise ValueError(
                f"QUESTION_METADATA_INVALID: {self.id} is native but requires "
                f"connectors {list(self.required_connectors)}"
            )
        if self.class_ != "native" and not self.required_connectors:
            raise ValueError(
                f"QUESTION_METADATA_INVALID: {self.id} is "
                f"{self.class_} but names no required connector"
            )
        return self

    @property
    def is_native(self) -> bool:
        """True when the question needs no connector (ORG-CATALOGUE-R012.1)."""
        return not self.required_connectors

    def agent_refs(self, owner: str = ARBORA_OWNER) -> tuple[str, ...]:
        """This question's agent references under one owner."""
        prefix = f"{owner}/prompts/"
        return tuple(agent for agent in self.agents if agent.startswith(prefix))


class UsecaseCatalogue:
    """A loaded, validated catalogue bundle."""

    def __init__(
        self,
        questions: tuple[UsecaseQuestion, ...],
        *,
        upstream: Mapping[str, Any],
        source: Path | None = None,
    ) -> None:
        self._questions = questions
        self._by_id = {question.id: question for question in questions}
        if len(self._by_id) != len(questions):
            raise CatalogueInvalidError(
                "CATALOGUE_INVALID", "the bundle holds a duplicate question id"
            )
        self.upstream = dict(upstream)
        self.source = source

    @property
    def questions(self) -> tuple[UsecaseQuestion, ...]:
        return self._questions

    @property
    def native_questions(self) -> tuple[UsecaseQuestion, ...]:
        return tuple(q for q in self._questions if q.is_native)

    def question(self, question_id: str) -> UsecaseQuestion:
        """One question by id; an unknown id is the caller's refusal to raise."""
        found = self._by_id.get(question_id)
        if found is None:
            raise KeyError(question_id)
        return found

    def unlocks_when(self, question: UsecaseQuestion, admitted: frozenset[str]) -> bool:
        """True when every connector the question requires is admitted."""
        return all(name in admitted for name in question.required_connectors)


def builtin_agent_prompts(prompts_dir: Path | None = None) -> tuple[str, ...]:
    """The stems of the data-only prompts under ``arbora/prompts``.

    ARBORA-FLEET-R099.4: every prompt of this package is an agent the catalogue
    can name as ``arbora/prompts/<stem>`` (the served-prompt contract of
    ARBORA-FLEET-R044.4 and ORG-CATALOGUE-R009.1).
    """
    directory = prompts_dir if prompts_dir is not None else _package_prompts_dir()
    if not directory.is_dir():
        return ()
    return tuple(sorted(path.stem for path in directory.glob("*.json")))


def uncovered_builtin_agents(
    catalogue: UsecaseCatalogue, prompts_dir: Path | None = None
) -> tuple[str, ...]:
    """The built-in agents no question of the catalogue names (R099.4)."""
    named = {agent for question in catalogue.questions for agent in question.agents}
    return tuple(
        stem
        for stem in builtin_agent_prompts(prompts_dir)
        if f"{ARBORA_OWNER}/prompts/{stem}" not in named
    )


def _package_prompts_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "prompts"


def _question_schema_validator(schema: Mapping[str, Any]):
    from jsonschema import Draft202012Validator

    Draft202012Validator.check_schema(dict(schema))
    return Draft202012Validator(dict(schema))


def _read_bundle_document(path: Path) -> Mapping[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID", f"{path} is not readable JSON: {exc}"
        ) from exc
    if not isinstance(document, Mapping):
        raise CatalogueInvalidError("CATALOGUE_INVALID", "the bundle is not an object")
    return document


def _bundle_question_validator(document: Mapping[str, Any]):
    if document.get("bundle_schema") != BUNDLE_SCHEMA:
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID",
            f"the bundle schema is {document.get('bundle_schema')!r}, "
            f"expected {BUNDLE_SCHEMA!r}",
        )
    question_schema = document.get("question_schema")
    if not isinstance(question_schema, Mapping):
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID", "the bundle carries no question schema"
        )
    try:
        return _question_schema_validator(question_schema)
    except Exception as exc:
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID", f"the bundled question schema is invalid: {exc}"
        ) from exc


def _typed_question(entry: Any, validator: Any) -> UsecaseQuestion:
    errors = sorted(validator.iter_errors(entry), key=lambda error: list(error.path))
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.path) or "<root>"
        question_id = entry.get("id") if isinstance(entry, Mapping) else None
        raise CatalogueInvalidError(
            "QUESTION_METADATA_INVALID",
            f"question {question_id!r} at {location}: {first.message}",
        )
    try:
        return UsecaseQuestion.model_validate(entry)
    except Exception as exc:
        question_id = entry.get("id") if isinstance(entry, Mapping) else None
        raise CatalogueInvalidError(
            "QUESTION_METADATA_INVALID", f"question {question_id!r}: {exc}"
        ) from exc


def load_usecase_catalogue(path: Path) -> UsecaseCatalogue:
    """Read and validate one bundled catalogue.

    Every question is validated against the schema the bundle carries before it
    is typed; the first violation names the question and raises
    ``CatalogueInvalidError``. Nothing is served from a bundle that failed.
    """
    document = _read_bundle_document(path)
    validator = _bundle_question_validator(document)
    questions = document.get("questions")
    if not isinstance(questions, list):
        raise CatalogueInvalidError(
            "CATALOGUE_INVALID", "the bundle carries no question list"
        )
    typed = [_typed_question(entry, validator) for entry in questions]
    upstream = document.get("upstream")
    return UsecaseCatalogue(
        tuple(typed),
        upstream=upstream if isinstance(upstream, Mapping) else {},
        source=path,
    )
