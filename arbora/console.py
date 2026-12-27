"""Static answers of the ``arbora`` console command.

``arbora --help``, ``-h`` and ``--version`` are answered here, before
:func:`arbora.mcp_server.server.mcp_server` loads ``config.json``. They never
read configuration, resolve a secret reference, or reach the engine, so an
operator can inspect an installed wheel whose configuration does not load.
This module sits outside the served MCP surface: its stdout is console output,
never protocol output.
"""

from __future__ import annotations

import contextlib
import functools
import gc
import os
import sys
from collections.abc import Callable, Iterator
from typing import Any

_PROVISION_COMMANDS = (
    "provision",
    "enrol",
    "normalize-config",
    "probe-sso",
    "check-in-pod",
)


def _deploy_realm_admin(path: Any) -> Any:
    """The realm admin port of the console's deploy config (composed here, not by identity)."""
    from arbora.deployment.provision import DeployConfig, Ports

    return Ports.real(DeployConfig.load(path)).admin


def _run_before_usage(argv: list[str]) -> None:
    """Commands whose own arguments may hold ``--help`` or ``--version`` (a child's flags).

    ``arbora lease run`` passes everything after ``--`` to its child, so the console's
    usage check must not see it.
    """
    if argv[1:3] == ["lease", "run"]:
        from arbora.fleet.lease_runner import main as lease_run_main

        raise SystemExit(lease_run_main(argv[3:]))


def _run_tools(argv: list[str]) -> None:
    """``arbora tools`` joins the console root as its own named part (R001.2).

    The thin client takes the command and its arguments unchanged; the
    dispatch lives here, called after the static usage/version answers, so
    the composition root's chain keeps its shape.
    """
    if argv[1:2] == ["tools"]:
        from arbora.client.tools_cli import main as tools_main

        raise SystemExit(tools_main(argv[2:]))


@contextlib.contextmanager
def _permanent_modules() -> Iterator[None]:
    """Load the server's modules without garbage collection (ARBORA-HOST-R046).

    Their classes and functions live as long as the process. The collector does not
    search them while they load, and not again in any later collection.
    """
    gc.disable()
    try:
        yield
    finally:
        gc.freeze()
        gc.enable()


def _load_operations() -> None:
    """Build the registry of operations, whose models are most of what arbora loads."""
    from arbora.api.ops.registry_factory import served_registry

    served_registry()


def _run_open(argv: list[str]) -> None:
    """``arbora open`` prints a one-time address for the local page."""
    if argv[1:2] == ["open"]:
        from arbora.security.local_open import main as open_main

        raise SystemExit(open_main(argv[2:]))


def _end_in_order(number: int, _frame: Any) -> None:
    """Leave through the exit hooks, which stop the engine that this process started."""
    raise SystemExit(128 + number)


def _hear_the_stop_signal() -> None:
    """End on a stop signal from the first moment, not only once the server listens.

    A container starts arbora as its first process, and the system drops a stop signal
    of a first process that has no handler (ARBORA-HOST-R048). The web server replaces
    this handler while it serves and finishes its open calls.
    """
    import signal

    signal.signal(signal.SIGTERM, _end_in_order)
    sys.unraisablehook = functools.partial(_hear_it_again, sys.unraisablehook)


def _hear_it_again(told: Callable[[Any], object], dropped: Any) -> None:
    """Send the stop signal once more when it came while an object was cleaned up.

    Python drops every exception of a destructor, also the one that ends arbora.
    """
    import signal
    import threading

    if not isinstance(dropped.exc_value, SystemExit):
        told(dropped)
        return
    threading.Timer(0.05, os.kill, (os.getpid(), signal.SIGTERM)).start()


def main() -> None:
    """Process composition root: inject concrete browser identity exactly once."""
    _hear_the_stop_signal()
    from arbora.mcp_server.static_answers import print_usage_or_version
    from arbora.observability.state import Errors
    from arbora.security.error_surface import bind_errors

    bind_errors(Errors())  # this command-line root owns the process's error store
    _run_before_usage(sys.argv)
    if print_usage_or_version(sys.argv[1:]):
        return
    if sys.argv[1:2] == ["token"]:
        from arbora.identity_cli import token_command

        raise SystemExit(token_command(sys.argv[2:]))
    if sys.argv[1:3] == ["clients", "enroll"]:
        from arbora.identity.client_enrollment_cli import enroll_main

        raise SystemExit(
            enroll_main(sys.argv[3:], admin_for_config=_deploy_realm_admin)
        )
    if sys.argv[1:3] == ["identity", "reconcile"]:
        from arbora.identity.client_contract import reconcile_command

        raise SystemExit(reconcile_command(sys.argv[3:]))
    if sys.argv[1:3] == ["deploy", "run"]:
        from arbora.deployment.run import main as deploy_run_main

        raise SystemExit(deploy_run_main(sys.argv[3:]))
    if sys.argv[1:3] == ["acceptance", "run"]:
        from arbora.deployment.acceptance.runner import main as acceptance_main

        raise SystemExit(acceptance_main(sys.argv[2:]))
    if sys.argv[1:3] == ["secrets", "diagnose"]:
        from arbora.security.secret_diagnostics import main as diagnose_main

        raise SystemExit(diagnose_main(sys.argv[3:]))
    if sys.argv[1:3] == ["deploy", "source"]:
        from arbora.deployment.deployed_source import main as deployed_source_main

        raise SystemExit(deployed_source_main(sys.argv[3:]))
    if (
        sys.argv[1:2] == ["deploy"]
        and sys.argv[2:3]
        and sys.argv[2] in _PROVISION_COMMANDS
    ):
        from arbora.deployment.provision import main as provision_main

        raise SystemExit(provision_main(sys.argv[2:]))
    if sys.argv[1:3] == ["skills", "export"]:
        from arbora.fleet.agent_surface_cli import main as skills_export_main

        raise SystemExit(skills_export_main(sys.argv[3:]))
    _run_tools(sys.argv)
    _run_open(sys.argv)
    if sys.argv[1:3] == ["deploy", "render"]:
        from arbora.deployment.cli import main as deployment_main

        raise SystemExit(deployment_main(["render", *sys.argv[3:]]))
    if sys.argv[1:2] == ["plugin"]:
        from arbora.harness_plugins.cli import main as plugin_main

        raise SystemExit(plugin_main(sys.argv[2:]))
    from functools import partial

    with _permanent_modules():
        from arbora.identity.client_contract import (
            start_client_contract_supervisor,
            stop_client_contract_supervisor,
        )
        from arbora.identity.ports import IdentityLifecycle
        from arbora.mcp_server.browser_composition import configured_browser_boundary
        from arbora.mcp_server.browser_dispatch import dispatch_browser_request
        from arbora.mcp_server.server import mcp_server

        _load_operations()

    mcp_server(
        browser_boundary_factory=partial(
            configured_browser_boundary, request_dispatch=dispatch_browser_request
        ),
        identity_lifecycle=IdentityLifecycle(
            start=start_client_contract_supervisor,
            stop=stop_client_contract_supervisor,
        ),
    )
