"""What the main thread loads before arbora starts another thread (ARBORA-HOST-R042.1).

Python locks each module while it is loaded. Two threads can lock each other out in one
package: the first runs its ``__init__``, which needs a submodule; the other one asked for
that submodule and waits for the package. Python ends one of the two imports then, and that
ends the start when it is the one of the main thread. So what the main thread loads later,
and another thread too, is loaded here. A module that only one thread loads may load late.
"""

from __future__ import annotations

from importlib import import_module
from typing import Final

__all__ = ["SHARED", "load_shared_modules"]

SHARED: Final = (
    # The onboarding opens sessions with it; the server builds its session store from
    # the same storage package when it begins to serve.
    "scion_sdk.transports.mcp",
    # The web UI runs a server of its own beside that of arbora.
    "uvicorn.lifespan.on",
    "uvicorn.loops.asyncio",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
)


def load_shared_modules() -> None:
    """Load them; the caller has not started a thread yet."""
    for name in SHARED:
        import_module(name)
