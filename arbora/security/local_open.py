"""``arbora open``: a one-time address for the page of the running local service.

``arbora open --client`` prints the configuration lines for a client instead.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import webbrowser

from arbora.security.local_access import (
    CODE_TTL_S,
    DEFAULT_WEB_UI_PORT,
    WEB_UI_PORT_ENV,
    access_dir,
    code_unused,
    forward_page,
    issue_code,
    serving,
    stored_secret,
)


def _port_of(given: int | None) -> int:
    """The given port, else the web page's while one serves, else arbora's own."""
    from arbora.core.environment import read_env

    if given is not None:
        return given
    page = int(str(read_env(WEB_UI_PORT_ENV, "") or "") or DEFAULT_WEB_UI_PORT)
    return page if serving(page) else 8000


#: How long the forwarding page waits for the browser to use the code.
_FORWARD_WAIT_S = 20


def _browse(port: int, code: str, url: str) -> None:
    """Open ``url`` in this computer's browser, then delete the forwarding page."""
    page = forward_page(port, url)
    try:
        opened = webbrowser.open(page.as_uri())
        deadline = time.monotonic() + _FORWARD_WAIT_S
        while opened and code_unused(port, code) and time.monotonic() < deadline:
            time.sleep(0.2)
    finally:
        page.unlink(missing_ok=True)


def _show(port: int, code: str) -> None:
    """Print the address; in a terminal open it in the browser too.

    A browser that can not read the private folder still has the printed address.
    """
    url = f"http://127.0.0.1:{port}/#code={code}"
    sys.stdout.write(
        f"{url}\nThe address works once, for {CODE_TTL_S // 60} minutes.\n"
    )
    if sys.stdout.isatty():
        sys.stdout.flush()
        _browse(port, code, url)


def _outside_authority(port: int) -> str:
    """The Host and port a client uses: this computer, unless the operator lists others."""
    from arbora.core.environment import read_env

    listed = [
        entry.strip()
        for entry in str(read_env("ARBORA_AUTH_NONE_HOSTS") or "").split(",")
        if entry.strip().endswith(f":{port}")
    ]
    own = f"127.0.0.1:{port}"
    local = [entry for entry in (own, f"localhost:{port}") if entry in listed]
    return (local or listed or [own])[0]


def _client_lines(port: int) -> str:
    """Two client configurations: stdio first, which needs no secret, then HTTP."""
    stdio = {
        "command": "arbora",
        "args": ["--transport", "stdio"],
        "env": {"ARBORA_AUTH_MODE": "none"},
    }
    secret = stored_secret(access_dir() / f"secret-{port}")
    if not secret:
        raise FileNotFoundError(f"arbora has not served port {port}")
    http = {
        "url": f"http://{_outside_authority(port)}/mcp",
        "headers": {"Authorization": f"Bearer {secret}"},
    }
    return (
        "Client on the computer where arbora is installed, no secret needed:\n"
        f"{json.dumps({'mcpServers': {'arbora': stdio}})}\n"
        "Client over HTTP (the line holds the local secret; keep it private):\n"
        f"{json.dumps({'mcpServers': {'arbora': http}})}\n"
    )


def _open_page(given: int | None) -> None:
    port = _port_of(given)
    _show(port, issue_code(port))


def _answer(args: argparse.Namespace) -> None:
    if args.client:
        sys.stdout.write(_client_lines(args.port or 8000))
    else:
        _open_page(args.port)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="arbora open")
    parser.add_argument("--port", type=int)
    parser.add_argument("--client", action="store_true")
    args = parser.parse_args(argv)
    try:
        _answer(args)
    except (FileNotFoundError, PermissionError) as exc:
        sys.stderr.write(f"{exc}; start it first\n")
        return 1
    return 0
