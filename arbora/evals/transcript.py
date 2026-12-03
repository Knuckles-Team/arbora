"""One recorded task transcript: calls, results, model outputs and final answer."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

#: The tools that change state and so preview first.
WRITE_TOOLS = frozenset({"write", "act", "manage"})


class Call(BaseModel):
    """One intent-tool call and the envelope the door returned."""

    model_config = ConfigDict(extra="forbid")

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    model_output: str = ""

    @property
    def op(self) -> str | None:
        op = self.arguments.get("op")
        return op if isinstance(op, str) and op else None

    @property
    def refused(self) -> bool:
        return self.result.get("ok") is not True

    @property
    def error_code(self) -> str | None:
        error = self.result.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        return code if isinstance(code, str) else None

    @property
    def error_details(self) -> dict[str, Any]:
        error = self.result.get("error")
        details = error.get("details") if isinstance(error, dict) else None
        return details if isinstance(details, dict) else {}

    @property
    def is_preview(self) -> bool:
        if self.refused:
            return False
        meta = self.result.get("meta")
        value = self.result.get("result")
        return (isinstance(meta, dict) and "plan" in meta) or (
            isinstance(value, dict) and value.get("preview") is True
        )


class Final(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = ""


class Transcript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    profile: str
    seed: int
    suite_digest: str
    calls: list[Call] = Field(default_factory=list)
    final: Final = Field(default_factory=Final)


def write_transcript(directory: Path, transcript: Transcript) -> Path:
    """Store one transcript as JSON lines: header, one line per call, final."""
    directory.mkdir(parents=True, exist_ok=True)
    header = transcript.model_dump(mode="json", exclude={"calls", "final"})
    lines: list[dict[str, Any]] = [{"kind": "header", **header}]
    lines += [
        {"kind": "call", **call.model_dump(mode="json")} for call in transcript.calls
    ]
    lines.append({"kind": "final", **transcript.final.model_dump(mode="json")})
    path = directory / f"{transcript.task_id}.jsonl"
    path.write_text(
        "".join(json.dumps(line, sort_keys=True) + "\n" for line in lines),
        encoding="utf-8",
    )
    return path


def read_transcript(path: Path) -> Transcript:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    header = next(row for row in rows if row["kind"] == "header")
    final = next(row for row in rows if row["kind"] == "final")
    calls = [row for row in rows if row["kind"] == "call"]
    return Transcript(
        task_id=header["task_id"],
        profile=header["profile"],
        seed=header["seed"],
        suite_digest=header["suite_digest"],
        calls=[
            Call.model_validate({k: v for k, v in row.items() if k != "kind"})
            for row in calls
        ],
        final=Final(answer=final.get("answer", "")),
    )


def read_directory(directory: Path) -> list[Transcript]:
    return [read_transcript(path) for path in sorted(directory.glob("*.jsonl"))]


def iter_ok_results(transcript: Transcript) -> Iterable[Any]:
    for call in transcript.calls:
        if not call.refused:
            yield call.result.get("result")
