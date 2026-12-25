"""``arbora open``: a one-time address for the page of the running local service.

``arbora open --client`` prints the configuration lines for a client instead.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import webbrowser
from urllib.parse import quote

from arbora.security.local_access import (
    CODE_TTL_S,
    ServedPage,
    access_dir,
    client_ports,
    code_unused,
    forward_page,
    issue_code,
    served_pages,
    stored_secret,
)


def _open_address(page: ServedPage) -> str:
    return f"arbora open --port {page.port}"


def _page_of(given: int | None) -> ServedPage:
    """The page of the arbora that serves ``given``, else of the only one that runs."""
    pages = [page for page in served_pages() if given in {None, *page.ports}]
    found = [page for page in pages if page.full] or pages
    if len(found) == 1:
        return found[0]
    if found:
        each = ", ".join(map(_open_address, found))
        raise LookupError(f"Several arboras run here. Name one: {each}")
    where = f" with port {given}" if given is not None else ""
    raise LookupError(f"No arbora{where} serves a page on this computer. {_START}")


_START = (
    "Start arbora first; the page needs the web interface: "
    "pip install 'arbora[overstory]'"
)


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


def _page_path(page: ServedPage, approval: str | None, server: str | None) -> str:
    """The page to connect the account at ``server``, else the page of the requests."""
    if server is not None:
        return f"auth/connect?server={quote(server, safe='')}"
    return _path_of(page, approval)


def _path_of(page: ServedPage, approval: str | None) -> str:
    """The one request, else all that wait where nothing but decisions is served."""
    if approval is not None:
        return f"console/approve/{quote(approval, safe=':')}"
    return "" if page.full else "approvals"


def _show(port: int, code: str, path: str = "") -> None:
    """Print the address; in a terminal open it in the browser too.

    A browser that can not read the private folder still has the printed address.
    """
    url = f"http://127.0.0.1:{port}/{path}#code={code}"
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


def _open_page(
    given: int | None, approval: str | None, server: str | None = None
) -> None:
    page = _page_of(given)
    _show(page.port, issue_code(page.port), _page_path(page, approval, server))


def _client_port(given: int | None) -> int:
    ports = client_ports()
    if given is None and len(ports) > 1:
        each = ", ".join(map(str, ports))
        raise LookupError(f"Several arboras run here. Name one with --port: {each}")
    return given or next(iter(ports), 8000)


def _told(refused: Exception) -> str:
    """What the person does next; a page that was looked for says it already."""
    known = isinstance(refused, LookupError)
    return f"{refused}\n" if known else f"{refused}; start it first\n"


def _answer(args: argparse.Namespace) -> None:
    if args.client:
        sys.stdout.write(_client_lines(_client_port(args.port)))
    else:
        _open_page(args.port, args.approval, args.connect)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="arbora open")
    parser.add_argument("--port", type=int)
    parser.add_argument("--approval", help="open the page at this waiting request")
    parser.add_argument(
        "--connect",
        metavar="SERVER",
        help="open the page to connect your account there",
    )
    parser.add_argument("--client", action="store_true")
    args = parser.parse_args(argv)
    try:
        _answer(args)
    except (LookupError, FileNotFoundError, PermissionError) as exc:
        sys.stderr.write(_told(exc))
        return 1
    return 0
