"""No package is loaded by two threads of a start at once (ARBORA-HOST-R042.1)."""

from __future__ import annotations

import ast
import inspect
import subprocess
import sys
import textwrap

import pytest

from arbora.mcp_server import server

pytestmark = pytest.mark.spec("ARBORA-HOST-R042.1")

#: Holds the main thread inside a package until another thread waits for that package.
_RACE = """
import importlib.abc, importlib.machinery, sys, threading, time
from fastmcp import FastMCP
from arbora.mcp_server.shared_modules import load_shared_modules

served, inside, ends = FastMCP("x"), threading.Event(), []
load_shared_modules()

def waits():
    frame = sys._current_frames().get(beside.ident)
    lock = frame and frame.f_code.co_name == "acquire" and frame.f_locals.get("self")
    return getattr(lock, "name", "") == "key_value.aio._utils"

class Hold(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name != "key_value.aio._utils" or threading.current_thread() is not main:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        run = spec.loader.exec_module

        def held(module):
            inside.set()
            while not waits():
                time.sleep(0.01)
            run(module)

        spec.loader.exec_module = held
        return spec

def attempt(load):
    try:
        load()
    except Exception as fault:
        ends.append(type(fault).__name__)

def onboarding():
    inside.wait()
    import key_value.aio.stores.memory

main = threading.main_thread()
sys.meta_path.insert(0, Hold())
beside = threading.Thread(target=attempt, args=(onboarding,))
beside.start()
attempt(served._warm_request_imports)
inside.set()
beside.join()
print(ends)
"""


def _printed(program: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def test_the_onboarding_does_not_lock_the_start_out() -> None:
    """Without the early load this prints a ``_DeadlockError``."""
    assert _printed(_RACE) == "[]"


def test_what_both_servers_load_is_there_before() -> None:
    program = """
        import sys
        from fastmcp import FastMCP
        from arbora.mcp_server.shared_modules import load_shared_modules
        import uvicorn

        served = FastMCP("x")
        load_shared_modules()
        before = set(sys.modules)
        served._warm_request_imports()
        config = uvicorn.Config(served.http_app())
        config.load()
        config.get_loop_factory()
        packages = ("beartype", "key_value", "uvicorn", "websockets", "httptools")
        late = {name for name in set(sys.modules) - before}
        print(sorted(name for name in late if name.split(".")[0] in packages))
    """
    assert _printed(textwrap.dedent(program)) == "[]"


def test_the_shared_modules_are_loaded_before_the_first_thread() -> None:
    tree = ast.parse(inspect.getsource(server.mcp_server))
    lines = {
        getattr(call.func, "attr", getattr(call.func, "id", "")): call.lineno
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
    }
    loaded = lines["load_shared_modules"]
    starts = (
        "_attach_fleet_runtime",
        "_start_process_authority_supervisor",
        "start_composed_services",
        "begin",
        "start_background_services",
        "_start_catalog_warmup",
    )
    assert all(loaded < lines[name] for name in starts)
