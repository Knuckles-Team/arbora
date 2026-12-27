"""Notes the routes of every application that a Python process serves.

``watched`` puts this beside the start of each process of a boot, so the application is the
one that arbora really built: the served one, the page's, and whatever is mounted in them.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

_START = """
import sys
sys.path.append({tests!r})
import _boot_noted_routes
_boot_noted_routes.watch({noted!r})
"""


def watched(folder: Path) -> tuple[str, Path]:
    """The ``PYTHONPATH`` of the boot, and the file with one line for each application."""
    folder.mkdir()
    noted = folder / "routes.jsonl"
    here = str(Path(__file__).parent)
    start = _START.format(tests=here, noted=str(noted))
    (folder / "sitecustomize.py").write_text(start)
    given = os.environ.get("PYTHONPATH", "")
    return os.pathsep.join(part for part in (str(folder), given) if part), noted


def watch(noted: str) -> None:
    """Note the routes of an application when uvicorn begins to serve it."""
    import uvicorn

    load = uvicorn.Config.load

    def load_and_note(self: Any) -> None:
        load(self)
        found = sorted({*routes_of(self.app, "", set())})
        with open(noted, "a", encoding="utf-8") as file:
            file.write(json.dumps({"port": self.port, "routes": found}) + "\n")

    uvicorn.Config.load = load_and_note  # type: ignore[method-assign]


def routes_of(app: Any, prefix: str, seen: set[int]) -> Iterator[tuple[str, str]]:
    """Each method and path below ``app``, also in what is mounted or wrapped there."""
    if app is None or id(app) in seen:
        return
    seen.add(id(app))
    for route in getattr(app, "routes", None) or ():
        yield from _of_route(route, prefix, seen)
    for wrapped in _wrapped(app):
        yield from routes_of(wrapped, prefix, seen)


def _of_route(route: Any, prefix: str, seen: set[int]) -> Iterator[tuple[str, str]]:
    path = prefix + str(getattr(route, "path", ""))
    for method in getattr(route, "methods", None) or ():
        yield method, path
    if hasattr(route, "routes"):
        yield "MOUNT", path
        yield from routes_of(getattr(route, "app", None), path, seen)


def _wrapped(app: Any) -> Iterator[Any]:
    """What an application holds beside its routes: its layers and the one it wraps."""
    for layer in getattr(app, "user_middleware", None) or ():
        yield from (*layer.args, *layer.kwargs.values())
    yield getattr(app, "app", None)
    yield getattr(app, "_app", None)
