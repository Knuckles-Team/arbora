"""The stdio door's first boot with no configuration (ARBORA-HARNESS-PLUGINS-R016.8).

A harness that starts ``arbora --transport stdio`` with nothing configured gets the
same served registry surface a configured deployment has. The packaged engine starts
on loopback in its explicit no-auth mode and the process attaches to it as it would
to a configured endpoint. A configured endpoint, auth mode, engine secret or process
identity leaves the process as it is and never starts an engine.
"""

from __future__ import annotations

import os
from collections.abc import MutableMapping, Sequence

from arbora.core.environment import read_env
from arbora.core.settings import RuntimeConfig

__all__ = ["select_local_door"]

_NO_AUTH = "none"
_ENGINE_SECRETS = ("GRAPH_SERVICE_AUTH_SECRET", "MEDULLA_SIGNER_KEYS_JSON")


def _transport(argv: Sequence[str]) -> str:
    """The transport the command line selects; stdio when none is named."""
    for index, argument in enumerate(argv):
        if argument == "--transport" and index + 1 < len(argv):
            return argv[index + 1]
        if argument.startswith("--transport="):
            return argument.partition("=")[2]
    return "stdio"


def _unconfigured(config: RuntimeConfig) -> bool:
    return not (
        config.graph_service_endpoints
        or config.arbora_auth_mode != "external"
        or config.kg_auth_token_ref
        or config.kg_identity_oauth2
        or any(read_env(name) for name in _ENGINE_SECRETS)
    )


def select_local_door(
    argv: Sequence[str], environ: MutableMapping[str, str] | None = None
) -> bool:
    """Start the packaged engine and bind its endpoint when nothing is configured.

    Returns whether the local door was selected. Only the stdio transport selects it.
    """
    env = os.environ if environ is None else environ
    if _transport(argv) != "stdio" or not _unconfigured(RuntimeConfig()):
        return False
    from arbora.mcp_server.composition import ensure_local_engine, local_engine_config
    from arbora.mcp_server.served_engine import EngineAttachments

    env["ARBORA_AUTH_MODE"] = _NO_AUTH
    endpoint = ensure_local_engine(
        local_engine_config(RuntimeConfig()),
        EngineAttachments(),
    )
    env["GRAPH_SERVICE_ENDPOINTS"] = f"tcp://{endpoint.address}"
    return True
