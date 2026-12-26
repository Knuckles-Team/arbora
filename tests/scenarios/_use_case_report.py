"""What a round of the use cases ran with, and its report (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import unquote, urlsplit

from arbora.api.invoke.screening import redact_result, screen_settings
from arbora.core.settings import RuntimeConfig
from tests.scenarios._use_case_judge import Judged, Ran

__all__ = [
    "JUDGED_BY",
    "arrived",
    "at_the_end",
    "digests",
    "file_digest",
    "hidden_targets",
    "lacks",
    "overview",
    "ran_with",
    "room_of",
]

_PACKAGES = ("medulla", "meristem", "scion-sdk", "universal-skills")
JUDGED_BY = (
    "The judge reads calls, their arguments, approvals, states and values. It never reads "
    "the wording of an answer, so a wrong sentence with the right values passes. "
    "A step without a tool is not judged; each case names these steps in not_judged."
)
_ROOT = Path(__file__).resolve().parents[2]
#: The settings without which a run is no proof for a release.
_NEEDED = (
    "USE_CASE_PACKS",
    "USE_CASE_CATALOGUE",
    "USE_CASE_MODELS",
    "USE_CASE_METRICS",
    "USE_CASE_REPORT",
)


#: The digests of the files without which nobody can judge the run again.
_KEPT = ("catalogue_sha256", "server_log_sha256")


def _wheel_digest(package: str) -> str | None:
    """The digest of the wheel that the package was installed from."""
    given = os.environ.get(f"USE_CASE_WHEEL_{package.upper().replace('-', '_')}")
    origin = distribution(package).read_text("direct_url.json")
    address = json.loads(origin)["url"] if origin else ""
    path = Path(given or unquote(urlsplit(address).path) or "/")
    if path.suffix != ".whl" or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _package(name: str) -> dict[str, Any]:
    try:
        version = distribution(name).version
    except PackageNotFoundError:
        return {"version": None, "wheel_sha256": None}
    return {"version": version, "wheel_sha256": _wheel_digest(name)}


def _git(*words: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(_ROOT), *words], capture_output=True, text=True, check=False
    )
    return done.stdout.strip()


def ran_with(models: str) -> dict[str, Any]:
    """The model and the exact versions of a run."""
    changed = _git("status", "--porcelain", "--untracked-files=no")
    return {
        "models": [entry["id"] for entry in json.loads(models)],
        "arbora": {"commit": _git("rev-parse", "HEAD"), "changed": bool(changed)},
        **{name: _package(name) for name in _PACKAGES},
    }


def digests(packs: Path, names: Iterable[str]) -> dict[str, str]:
    """The digest of each pack that was served, by the name of its connector."""
    return {
        name: hashlib.sha256((packs / f"{name}.gz").read_bytes()).hexdigest()
        for name in sorted(names)
    }


def room_of(report: str) -> Path:
    """The folder of a run beside its report; one of an earlier run is never touched."""
    path = Path(report)
    folder = path.with_suffix("")
    assert path.suffix and not path.exists(), f"{path} is the report of another run"
    folder.mkdir(parents=True)
    return folder


def file_digest(path: str | Path | None) -> str | None:
    """The digest of a file that a round read or wrote; ``None`` when it is not there."""
    held = Path(path) if path else None
    if held is None or not held.is_file():
        return None
    return hashlib.sha256(held.read_bytes()).hexdigest()


def at_the_end(began: Mapping[str, Any], models: str) -> dict[str, Any]:
    """What the run began with, and whether the same was there when it ended."""
    same = ran_with(models) == {**began}
    return {**began, "changed_meanwhile": not same}


def arrived(
    calls: Sequence[Mapping[str, Any]],
    judged: Mapping[str, Judged],
    whose: Mapping[int, str] = MappingProxyType({}),
) -> list[dict[str, Any]]:
    """The calls that came to the systems with the step of each; secret values are masked."""
    steps: dict[int, list[str]] = {}
    for case, found in judged.items():
        for step, numbers in found.did.items():
            for number in numbers:
                steps.setdefault(number, []).append(f"{case}/{step}")
    settings = screen_settings(RuntimeConfig())
    return [
        {
            "number": number,
            "at": call["at"],
            "server": call["connector"],
            "tool": call["tool"],
            "arguments": redact_result(call["arguments"], settings)[0],
            "answer": redact_result(call["answer"], settings)[0],
            "case": whose.get(number),
            "steps": steps.get(number, []),
        }
        for number, call in enumerate(calls)
    ]


def hidden_targets(judged: Mapping[str, Judged]) -> dict[str, list[str]]:
    """The approvals of each case in which a person could not read the target."""
    held = {case: found.hidden_targets for case, found in judged.items()}
    return {case: tools for case, tools in held.items() if tools}


def _verdict(found: Judged) -> str:
    if found.failures:
        return "not right"
    return "right, by another way" if found.another_way else "right"


def overview(ran: Ran, judged: Mapping[str, Judged]) -> dict[str, Any]:
    """One case for a reader: its steps, its questions, its time and what failed."""
    asked = [held for _, held in ran.done]
    return {
        "case": ran.case.id,
        "steps": len(ran.steps),
        "calls": len(ran.calls),
        "questions": [tool for held in asked for tool in held.questions],
        "verdict": _verdict(judged[ran.case.id]),
        "seconds": round(sum(held.seconds for held in asked), 1),
        **asdict(judged[ran.case.id]),
    }


def _not_kept(run: Mapping[str, Any]) -> list[str]:
    """What keeps somebody else from judging the run again."""
    changed = ["what ran was changed during the run"] * bool(
        run.get("changed_meanwhile")
    )
    return changed + [f"{name} is unknown" for name in _KEPT if not run.get(name)]


def lacks(environment: dict[str, str], run: dict[str, Any], cases: int) -> list[str]:
    """Why a run can not stand for a release."""
    found = [f"{name} is not given" for name in _NEEDED if not environment.get(name)]
    if not cases:
        found.append("no use case ran")
    if not run["arbora"]["commit"] or run["arbora"]["changed"]:
        found.append("arbora did not run from a commit")
    found += _not_kept(run)
    for name in _PACKAGES:
        found += [f"{name}: {k} is unknown" for k, v in run[name].items() if not v]
    return found
