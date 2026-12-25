"""What a round of the use cases ran with, and its report (ARBORA-ACCEPTANCE-R007)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from tests.scenarios._use_case_judge import Judged, Ran

__all__ = ["digests", "lacks", "overview", "ran_with"]

_PACKAGES = ("medulla", "meristem", "scion-sdk")
_ROOT = Path(__file__).resolve().parents[2]
#: The settings without which a run is no proof for a release.
_NEEDED = (
    "USE_CASE_PACKS",
    "USE_CASE_CATALOGUE",
    "USE_CASE_MODELS",
    "USE_CASE_METRICS",
    "USE_CASE_REPORT",
)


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


def overview(ran: Ran, judged: Mapping[str, Judged]) -> dict[str, Any]:
    """One case for a reader: its steps, its questions, its time and what failed."""
    asked = [held for _, held in ran.done]
    return {
        "case": ran.case.id,
        "steps": len(ran.steps),
        "calls": len(ran.calls),
        "questions": [tool for held in asked for tool in held.questions],
        "target_not_readable": [tool for held in asked for tool in held.unread],
        "seconds": round(sum(held.seconds for held in asked), 1),
        **asdict(judged[ran.case.id]),
    }


def lacks(environment: dict[str, str], run: dict[str, Any], cases: int) -> list[str]:
    """Why a run can not stand for a release."""
    found = [f"{name} is not given" for name in _NEEDED if not environment.get(name)]
    if not cases:
        found.append("no use case ran")
    if not run["arbora"]["commit"] or run["arbora"]["changed"]:
        found.append("arbora did not run from a commit")
    for name in _PACKAGES:
        found += [f"{name}: {k} is unknown" for k, v in run[name].items() if not v]
    return found
