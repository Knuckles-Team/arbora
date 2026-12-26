"""Arbora as it is served, and a list of what each of its threads loads and when.

One line for each module in the file ``BOOT_IMPORTS``: name, thread, start and end.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from importlib.abc import MetaPathFinder
from types import ModuleType
from typing import Any


class Watch(MetaPathFinder):
    """Finds nothing by itself; notes the loads of what the other finders find."""

    def __init__(self, path: str) -> None:
        self._out = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        self._asks = threading.local()

    def find_spec(self, name: str, path: Any = None, target: Any = None) -> Any:
        if getattr(self._asks, "on", False):
            return None
        self._asks.on = True
        try:
            others = (finder for finder in sys.meta_path if finder is not self)
            found = (finder.find_spec(name, path, target) for finder in others)
            spec: Any = next((spec for spec in found if spec is not None), None)
        finally:
            self._asks.on = False
        loader: Any = getattr(spec, "loader", None)
        load = getattr(loader, "exec_module", None)
        if load is not None and hasattr(loader, "__dict__"):
            loader.exec_module = self._noted(load)
        return spec

    def _noted(self, load: Any) -> Any:
        def noted(module: ModuleType) -> None:
            began = time.monotonic()
            try:
                load(module)
            finally:
                who = threading.current_thread().name
                line = [module.__name__, who, began, time.monotonic()]
                os.write(self._out, f"{json.dumps(line)}\n".encode())

        return noted


if __name__ == "__main__":
    sys.meta_path.insert(0, Watch(os.environ["BOOT_IMPORTS"]))
    from arbora.console import main

    main()
