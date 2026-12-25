"""What the release build works out once, so that a start only reads it (ARBORA-HOST-R010.10).

A file ``arbora/_prepared/<name>.json`` holds a value and what it was made from. A start
uses the value only for exactly the same origin. A missing, broken or foreign file is no
fault of the installation: the start works the value out itself and the log says so.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

__all__ = ["FOLDER", "installed_versions", "read_prepared", "write_prepared"]

logger = logging.getLogger(__name__)

FOLDER = Path(__file__).resolve().parents[1] / "_prepared"


def installed_versions(*distributions: str) -> dict[str, str]:
    """The installed version of each distribution, empty for one that is absent."""
    found: dict[str, str] = {}
    for name in distributions:
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = ""
    return found


def _digest(origin: Mapping[str, str], value: Any) -> str:
    text = json.dumps([dict(origin), value], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def write_prepared(
    name: str, origin: Mapping[str, str], value: Any, folder: Path = FOLDER
) -> Path:
    """Write ``value`` with its origin; the release build calls this."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    document = {
        "origin": dict(origin),
        "digest": _digest(origin, value),
        "value": value,
    }
    path.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")
    return path


def read_prepared(name: str, origin: Mapping[str, str], folder: Path = FOLDER) -> Any:
    """The prepared value for exactly ``origin``; ``None`` when the start works it out."""
    try:
        document = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
        made_from, value = document["origin"], document["value"]
        whole = document["digest"] == _digest(made_from, value)
    except FileNotFoundError:
        logger.info("%s is not prepared; this start works it out", name)
        return None
    except (OSError, ValueError, KeyError, TypeError) as fault:
        logger.warning(
            "the prepared %s is not readable (%s); this start works it out",
            name,
            type(fault).__name__,
        )
        return None
    if not whole:
        logger.warning("the prepared %s is damaged; this start works it out", name)
        return None
    if made_from != dict(origin):
        logger.info("the prepared %s is of other versions; it is worked out", name)
        return None
    return value
