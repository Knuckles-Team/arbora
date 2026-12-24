"""The served Arbora surface imports no external-service client library."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

_FORBIDDEN_DRIVERS = (
    "aiokafka",
    "confluent_kafka",
    "psycopg",
    "neo4j",
    "falkordb",
    "pystardog",
)

_PROBE = (
    "import json, os, sys\n"
    "for key in ('GRAPH_DB_CONNECTION_PROFILE_REF',"
    " 'KAFKA_BOOTSTRAP_SERVERS'):\n"
    "    os.environ.pop(key, None)\n"
    "import arbora.gateway.graph_api\n"
    "import arbora.mcp_server.server\n"
    f"print(json.dumps([m for m in {list(_FORBIDDEN_DRIVERS)!r} if m in sys.modules]))\n"
)


def _clean_interpreter(probe: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed argv, the running interpreter
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return result.stdout.strip().splitlines()[-1]


@pytest.mark.spec("ARBORA-DEPLOY-R009.2")
@pytest.mark.spec("ARBORA-DEPLOY-R009.2.1")
@pytest.mark.spec("ARBORA-HOST-R001.9")
@pytest.mark.spec("ARBORA-HOST-R001.9.1")
def test_cold_import_of_the_served_surface_loads_no_external_driver() -> None:
    assert json.loads(_clean_interpreter(_PROBE)) == []


@pytest.mark.spec("ARBORA-HOST-R001.9.1")
def test_the_operations_are_composed_without_the_agent_framework() -> None:
    probe = (
        "import sys\n"
        "import arbora.mcp_server.server\n"
        "from arbora.api.ops.registry_factory import get_registry\n"
        "assert len(get_registry())\n"
        "print('pydantic_ai' in sys.modules)\n"
    )
    assert _clean_interpreter(probe) == "False"
