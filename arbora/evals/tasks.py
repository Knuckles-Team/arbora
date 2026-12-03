"""Task format: prompt, machine-checkable outcome and call budget (ARBORA-FLEET-R093.1).

One YAML data file per capability area under ``evals/mcp-first-try/tasks/``. A task
holds ``id``, ``area``, ``family``, ``prompt``, ``expect`` and ``budget``. A file
that fails the schema is refused with ``TASK_INVALID`` naming the file and field.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arbora.core.environment import read_text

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

#: The named predicates a ``result_predicate`` expectation may use.
PREDICATES: tuple[str, ...] = ("node_count_gte", "record_exists", "answer_cites")

#: The suite lives in this repository; ``ARBORA_EVALS_SUITE`` points an installed
#: harness at a checkout of it.
SUITE_ROOT = Path(
    read_text("ARBORA_EVALS_SUITE")
    or Path(__file__).resolve().parents[2] / "evals" / "mcp-first-try"
)

#: A dotted lower-case identifier such as ``eg.graph.GetNodes`` names an operation.
_OP_ID = re.compile(r"\b[a-z][a-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\b")
#: A name that ends in a file extension is a file, not an operation id.
_EXTENSIONS = frozenset(
    {"md", "txt", "json", "yaml", "yml", "csv", "pdf", "py", "html"}
)
_FILE_SUFFIXES = (".yaml", ".yml")


class TaskInvalid(ValueError):
    """A task file that fails the schema; names the file and the field."""

    code = "TASK_INVALID"

    def __init__(self, file: str, field: str, reason: str) -> None:
        super().__init__(f"{self.code}: {file}: {field}: {reason}")
        self.file = file
        self.field = field
        self.reason = reason


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OpCallExpect(_Closed):
    """The call the model must make: the op plus a params subset it must contain."""

    type: Literal["op_call"]
    op: str = Field(min_length=1)
    params_match: dict[str, Any] = Field(default_factory=dict)


class PredicateExpect(_Closed):
    """A named predicate over the final state or answer."""

    type: Literal["result_predicate"]
    predicate: Literal["node_count_gte", "record_exists", "answer_cites"]
    args: dict[str, Any] = Field(default_factory=dict)


Expect = Annotated[OpCallExpect | PredicateExpect, Field(discriminator="type")]


class Task(_Closed):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,63}$")
    area: Literal[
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
    ]
    family: str = Field(pattern=r"^[a-z][a-z0-9_]*\.[A-Za-z][A-Za-z0-9_]*$")
    prompt: str = Field(min_length=8, max_length=2000)
    expect: Expect
    budget: int = Field(ge=1, le=64)


class TaskFile(_Closed):
    """One data file: the tasks of one capability area."""

    tasks: list[Task] = Field(min_length=1)


class Suite(_Closed):
    tasks: tuple[Task, ...]
    digest: str

    def by_id(self, task_id: str) -> Task:
        return next(task for task in self.tasks if task.id == task_id)


def task_file_schema() -> dict[str, Any]:
    """The JSON schema published beside the task files."""
    return TaskFile.model_json_schema()


def _fault(file: Path, exc: ValidationError) -> TaskInvalid:
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "<root>"
    return TaskInvalid(file.name, where, str(first["msg"]))


def _names_an_op(prompt: str) -> bool:
    """Whether the prompt holds a dotted identifier that is not a file name."""
    for found in _OP_ID.finditer(prompt):
        before = prompt[found.start() - 1] if found.start() else " "
        if before != "/" and found.group().rsplit(".", 1)[-1] not in _EXTENSIONS:
            return True
    return False


def _read(file: Path) -> TaskFile:
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise TaskInvalid(file.name, "<file>", "unreadable or not YAML") from exc
    try:
        parsed = TaskFile.model_validate(raw)
    except ValidationError as exc:
        raise _fault(file, exc) from exc
    for index, task in enumerate(parsed.tasks):
        if _names_an_op(task.prompt):
            raise TaskInvalid(
                file.name, f"tasks.{index}.prompt", "a prompt names no operation id"
            )
        if task.expect.type == "result_predicate" and not task.expect.args:
            raise TaskInvalid(
                file.name, f"tasks.{index}.expect.args", "a predicate needs arguments"
            )
    return parsed


def _files(directory: Path) -> Iterator[Path]:
    yield from sorted(p for p in directory.iterdir() if p.suffix in _FILE_SUFFIXES)


def suite_digest(tasks: tuple[Task, ...]) -> str:
    """A digest of the suite content, independent of file layout and order."""
    body = sorted(
        (task.model_dump(mode="json") for task in tasks), key=lambda t: t["id"]
    )
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def load_suite(root: Path | None = None) -> Suite:
    """Read every task file under ``<root>/tasks``; any fault refuses the suite."""
    directory = (root or SUITE_ROOT) / "tasks"
    tasks: list[Task] = []
    seen: dict[str, str] = {}
    for file in _files(directory):
        for task in _read(file).tasks:
            if task.id in seen:
                raise TaskInvalid(file.name, "id", f"duplicate of {seen[task.id]}")
            seen[task.id] = file.name
            tasks.append(task)
    ordered = tuple(sorted(tasks, key=lambda task: task.id))
    return Suite(tasks=ordered, digest=suite_digest(ordered))
