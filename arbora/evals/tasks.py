"""The first-try task format and its loader (ARBORA-FLEET-R093.1).

One YAML data file per capability area holds a list of tasks. A task names the
operation family it exercises, the prompt a user would write (no operation id),
the machine-checkable outcome and the call budget. A file that fails the schema is
refused ``TASK_INVALID`` naming the file and the field.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

TASK_INVALID = "TASK_INVALID"

#: The closed list of capability areas (ARBORA-FLEET-R093.2).
AREAS: tuple[str, ...] = (
    "graph",
    "records",
    "decisions",
    "ingest",
    "fleet",
    "agents",
    "workflows",
    "workstream",
    "platform",
    "city",
)

#: A dotted operation id such as ``fleet.city.rules``.
_OP_ID = re.compile(r"\b[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\b")

PREDICATES = frozenset({"node_count_gte", "record_exists", "answer_cites"})


class TaskInvalid(ValueError):
    """A task file failed the schema; ``file`` and ``field`` say where."""

    code = TASK_INVALID

    def __init__(self, file: str, field: str, reason: str) -> None:
        self.file, self.field, self.reason = file, field, reason
        super().__init__(f"{TASK_INVALID}: {file}: {field}: {reason}")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OpCallExpect(_Model):
    kind: Literal["op_call"] = "op_call"
    op: str = Field(min_length=1, max_length=256)
    params_match: dict[str, Any] = Field(default_factory=dict)


class PredicateExpect(_Model):
    kind: Literal["result_predicate"] = "result_predicate"
    predicate: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)

    @field_validator("predicate")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in PREDICATES:
            raise ValueError(f"unknown predicate; one of {sorted(PREDICATES)}")
        return value


Expect = Annotated[OpCallExpect | PredicateExpect, Field(discriminator="kind")]


class Task(_Model):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    area: Literal[*AREAS]  # type: ignore[valid-type]
    family: str = Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_]+$")
    prompt: str = Field(min_length=8, max_length=2000)
    expect: Expect
    budget: int = Field(ge=1, le=20)

    @field_validator("prompt")
    @classmethod
    def _names_no_operation(cls, value: str) -> str:
        if _OP_ID.search(value):
            raise ValueError("the prompt names an operation id")
        return value


class TaskFile(_Model):
    tasks: list[Task] = Field(min_length=1)


class Suite(_Model):
    tasks: tuple[Task, ...]
    digest: str


def task_schema() -> dict[str, Any]:
    """The JSON schema published beside the task files."""
    return TaskFile.model_json_schema()


def suite_digest(tasks: Sequence[Task]) -> str:
    body = [t.model_dump(mode="json") for t in sorted(tasks, key=lambda t: t.id)]
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _field_path(error: ValidationError) -> str:
    loc = error.errors()[0]["loc"]
    return ".".join(str(part) for part in loc) or "(file)"


def load_file(path: Path) -> list[Task]:
    """The tasks of one file, or :class:`TaskInvalid` naming the file and the field."""
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise TaskInvalid(path.name, "(file)", "unreadable YAML") from exc
    try:
        return list(TaskFile.model_validate(loaded).tasks)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise TaskInvalid(path.name, _field_path(exc), str(first["msg"])) from exc


def load_suite(root: Path) -> Suite:
    """Every task under ``<root>/tasks/*.yaml``; a duplicate id is refused."""
    tasks: list[Task] = []
    seen: dict[str, str] = {}
    for path in sorted((root / "tasks").glob("*.yaml")):
        for task in load_file(path):
            if task.id in seen:
                raise TaskInvalid(path.name, "id", f"duplicate of {seen[task.id]}")
            seen[task.id] = path.name
            tasks.append(task)
    return Suite(tasks=tuple(tasks), digest=suite_digest(tasks))
