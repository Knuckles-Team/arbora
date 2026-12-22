"""Host commands read the installation's own config.json (ARBORA-IDENTITY-R056).

An installation may hold the login of arbora's process only there. Each command then has to
find it, as the service does.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R056")

LOGIN = {
    "token_url": "https://idp.example/token",
    "client_id": "arbora-process",
    "client_secret_ref": "env://ARBORA_PROCESS_SECRET",
}
#: The whole file. The setup refuses an installation without an identity broker.
HELD = {
    "KG_IDENTITY_OAUTH2": json.dumps(LOGIN),
    "IDENTITY_BROKER_CLIENT_ID": "arbora-broker",
    "IDENTITY_BROKER_CLIENT_SECRET_REF": "env://ARBORA_BROKER_SECRET",
}
#: The command as it starts, up to the place where it would ask the provider for a token.
_START = """
import sys
from arbora import identity_cli
from arbora.identity import client_enrollment_cli
from arbora.mcp_server import bootstrap
from arbora.security import request_identity
from arbora.security.settings import security_settings

def found(config):
    _reference, login = request_identity._resolve_process_identity_source(security_settings(config))
    print("login:" + login["client_id"])
    raise SystemExit(0)

bootstrap._mint_process_session = lambda _mode, _keys, config: found(config)
request_identity.acquire_process_identity_token = found
client_enrollment_cli.token_main = lambda _argv, config: found(config)
if sys.argv[1] == "token":
    identity_cli.token_command(sys.argv[2:])
identity_cli.command_environment(sys.argv[1])
"""


@pytest.mark.parametrize(
    "command",
    ["setup", "claim", "register-broker", "add-approver", "reset-admin", "token"],
)
def test_the_login_of_the_process_may_stand_only_in_the_file(
    command: str, tmp_path: Path
) -> None:
    (tmp_path / "config.json").write_text(json.dumps(HELD))
    left_out = {*HELD, "KG_AUTH_TOKEN_REF"}
    env = {name: text for name, text in os.environ.items() if name not in left_out}
    env["ARBORA_CONFIG_DIR"] = str(tmp_path)
    done = subprocess.run(
        [sys.executable, "-c", _START, command],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert "login:arbora-process" in done.stdout, done.stderr[-2000:]
