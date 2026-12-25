"""Suite-wide isolation: no test reads the host's own configuration files."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest


def drop_git_variables() -> None:
    """Remove the variables that git gives to its hooks.

    With ``GIT_DIR`` set, ``git init`` in a temporary directory changes the real
    repository. This runs at import, before any fixture is built.
    """
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        del os.environ[name]


drop_git_variables()


@pytest.fixture(autouse=True)
def _isolated_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point every configuration lookup at an empty per-test directory."""
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(home / "arbora"))


@pytest.fixture(autouse=True)
def _bound_error_store() -> Iterator[None]:
    """Each test is a host entry point: it owns a fresh error store for its context."""
    from arbora.observability.state import Errors
    from arbora.security.error_surface import bind_errors, unbind_errors

    token = bind_errors(Errors())
    yield
    unbind_errors(token)


@pytest.fixture(autouse=True)
def _granting_run_capacity(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tests of other rows admit runs against an engine cell that always grants.

    ``real_run_capacity`` keeps the real port so the row's own tests drive the engine
    methods through a recorded engine.
    """
    if request.node.get_closest_marker("real_run_capacity") is not None:
        return
    from arbora.api.ops.run_capacity import CapacityReservation, EngineRunCapacity

    async def reserve(self, context, *, run_id, work_item_id, owner_digest):
        return CapacityReservation(
            cell_id="run:agents",
            lease_id=f"lease-{run_id}",
            lease_epoch=1,
            fence_token=1,
        )

    async def release(self, context, reservation, *, owner_digest):
        return None

    monkeypatch.setattr(EngineRunCapacity, "reserve", reserve)
    monkeypatch.setattr(EngineRunCapacity, "release", release)


@pytest.fixture(autouse=True)
def _checked_agents(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tests of other rows start runs of agents that pass the start check.

    ``real_agent_check`` keeps the real check so the row's own tests drive it through a
    recorded engine (ARBORA-OPS-R872). A test on a real engine boots its own process,
    which this fixture never reaches.
    """
    if request.node.get_closest_marker("real_agent_check") is not None:
        return
    from arbora.a2a.agent_start import AgentStarts
    from tests._checked_agent import checked_agent

    async def check(self, name, tenant, *, asked="", admitted=None):
        # The two agents of the fleet have tools; any other name in these tests has none.
        fleet = name in ("arbora", "webui-assistant")
        return checked_agent(name, ("find", "act") if fleet else ())

    monkeypatch.setattr(AgentStarts, "check", check)
    admit = AgentStarts.require_worker

    async def require_worker(self, caller, work_engine=None):
        # A double without a library has no process either; a bound one is asked.
        if self._library.send is not None:
            await admit(self, caller, work_engine)

    monkeypatch.setattr(AgentStarts, "require_worker", require_worker)


def _rebound_globals(module: object) -> tuple[str, ...]:
    """Names a module rebinds through ``global`` statements (its registration slots)."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(module))  # type: ignore[arg-type]
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            names.update(node.names)
    return tuple(sorted(names))


@pytest.fixture(autouse=True)
def _isolated_host_port_registrations() -> object:
    """A test's host-port registrations never outlive the test.

    ``meristem.host_ports`` and ``arbora.agent_runs`` keep one process-wide slot per port
    (checkpoint factory, decision provider, event sink, ...). A served test that composes
    the host binds them for the process, so a later unit test of a run saw a checkpoint
    factory it never registered and tried to start a local engine. Each test starts from
    the slots it found and restores them on exit.
    """

    from meristem import host_ports

    from arbora import agent_runs

    modules = [host_ports, agent_runs]
    saved = [
        (module, name, getattr(module, name))
        for module in modules
        for name in _rebound_globals(module)
        if hasattr(module, name)
    ]
    yield
    for module, name, value in saved:
        setattr(module, name, value)


@pytest.fixture(autouse=True)
def _no_server_registry_between_tests() -> Iterator[None]:
    """A test that binds the server registry never leaves it for the next test.

    A loaded registry makes every unregistered server pending (ARBORA-FLEET-R101.1).
    """
    yield
    from arbora.fleet.server_admin import install_server_admin
    from arbora.fleet.server_registry import install_registry_view
    from arbora.security.service_addresses import bind_address_rule

    install_registry_view(None)
    bind_address_rule(None)
    install_server_admin(None)


@pytest.fixture(autouse=True)
def _admitting_release_gate(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Tests of other rows launch connectors against a gate that admits every release.

    ``real_release_gate`` keeps the real gate so the row's own tests drive record
    and verify through a recorded engine (ARBORA-HOST-R037.3).
    """
    if request.node.get_closest_marker("real_release_gate") is not None:
        yield
        return
    from arbora.fleet import release_gate
    from arbora.fleet.onboarding import FleetOnboarding

    class _Admits:
        async def admit(self, session: object, connector: str) -> dict[str, object]:
            return {"state": "unreported", "verified": True}

    async def admit_all(self: object, endpoint: object, *, auth: object) -> dict:
        return {"state": "unreported", "verified": True}

    monkeypatch.setattr(FleetOnboarding, "_admit_release", admit_all)
    release_gate.install_release_gate(_Admits)  # type: ignore[arg-type]
    try:
        yield
    finally:
        release_gate.install_release_gate(None)


#: The xdist group every module that boots a full engine stack runs in. One
#: stack at a time is the host-wide rule (the heavy-engine slot); running all
#: such modules on one worker keeps the rest of the suite's workers busy
#: instead of queuing them on the slot until a wait bound fires.
HEAVY_ENGINE_GROUP = "heavy-engine"
_HEAVY_NAMES = ("_booted_stack", "_heavy_engine_slot")


def boots_a_full_stack(module_namespace: Mapping[str, object]) -> bool:
    """Whether a test module holds a full-stack boot (its own or the shared fixture)."""
    return any(name in module_namespace for name in _HEAVY_NAMES) or (
        "stack" in module_namespace
        and getattr(module_namespace["stack"], "__module__", "").endswith(
            "test_real_boot"
        )
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark the full-stack modules ``heavy_engine``.

    The distributed run deselects them (``-m "not heavy_engine"``) and a serial
    step runs them one engine at a time (``scripts/local_hook.sh pytest``).
    Under a direct ``-n`` run they still share one xdist worker.
    """
    for item in items:
        module = getattr(item, "module", None)
        if module is not None and boots_a_full_stack(vars(module)):
            item.add_marker(pytest.mark.heavy_engine)
            item.add_marker(pytest.mark.xdist_group(HEAVY_ENGINE_GROUP))


def installed_arbora(python: str = sys.executable) -> Path:
    """Where a child of ``python`` finds arbora that gets no ``PYTHONPATH`` of ours."""
    find = "from importlib.util import find_spec as f; print(f('arbora').origin)"
    env = {name: text for name, text in os.environ.items() if name != "PYTHONPATH"}
    said = subprocess.check_output([python, "-P", "-c", find], env=env, text=True)
    return Path(said.strip()).resolve().parent


@pytest.fixture(scope="session", autouse=True)
def _children_load_this_tree(request: pytest.FixtureRequest) -> None:
    """A real boot starts children, and each must load the arbora of these tests.

    Some children drop or replace ``PYTHONPATH``. An environment that is installed from
    another tree then starts that tree's code without a word.
    """
    boots = any(item.get_closest_marker("real_boot") for item in request.session.items)
    ours = Path(__file__).resolve().parents[1] / "arbora"
    if boots and (ours / "__init__.py").is_file():
        assert installed_arbora() == ours, (
            "give each worktree an environment of its own"
        )


@pytest.fixture
def linked_subjects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every verified subject is a linked engine user, as on a deployment with an IdP.

    A run is refused ``PRINCIPAL_UNKNOWN`` when no IdP maps its subject to an engine
    principal (ARBORA-IDENTITY-R026.9); a test that serves a whole app over a fake engine
    names this fixture to stand in for the IdP and the identity broker.
    """
    from arbora.a2a.authority import WorkItemA2AAuthority
    from tests.a2a._agent_run_delegation import LinkedPrincipals

    original = WorkItemA2AAuthority.__init__

    def init(self: WorkItemA2AAuthority, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("principals") is None:
            kwargs["principals"] = LinkedPrincipals()
        original(self, *args, **kwargs)

    monkeypatch.setattr(WorkItemA2AAuthority, "__init__", init)
