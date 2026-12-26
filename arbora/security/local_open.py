"""``arbora open``: a one-time address for the page of the running local service.

``arbora open --client`` prints the configuration lines for a client instead.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager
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


@contextmanager
def _silent_programs() -> Iterator[None]:
    """What a started program writes goes nowhere: a text browser shows the address."""
    kept = [(target, os.dup(target)) for target in (1, 2)]
    try:
        with open(os.devnull, "wb") as nowhere:
            for target, _copy in kept:
                os.dup2(nowhere.fileno(), target)
        yield
    finally:
        for target, copy in kept:
            os.dup2(copy, target)
            os.close(copy)


def _browse(port: int, code: str, url: str) -> bool:
    """Open ``url`` in this computer's browser, then delete the forwarding page.

    The answer is whether a page used the code.
    """
    page = forward_page(port, url)
    try:
        return webbrowser.open(page.as_uri()) and _used(port, code)
    finally:
        page.unlink(missing_ok=True)


def _used(port: int, code: str) -> bool:
    """Whether the browser used the code within a while."""
    deadline = time.monotonic() + _FORWARD_WAIT_S
    while (waits := code_unused(port, code)) and time.monotonic() < deadline:
        time.sleep(0.2)
    return not waits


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


_OPENED = (
    "The page is open in the browser of this computer. The person decides there.\n"
)
_NOT_OPENED = (
    "No browser on this computer opened the page. The person runs this command with "
    "--print, which shows the address."
)


def _show(port: int, code: str, url: str, *, printed: bool) -> None:
    """The address in words only when it was asked for; else the page in the browser."""
    if printed:
        _print_address(url)
    else:
        _open_unseen(port, code, url)


def _print_address(url: str) -> None:
    sys.stdout.write(
        f"{url}\nThe address works once, for {CODE_TTL_S // 60} minutes.\n"
    )
    sys.stdout.flush()


def _open_unseen(port: int, code: str, url: str) -> None:
    """Open the page and show no address: whoever reads it can decide as the person.

    A terminal is no exception, because the terminal of an agent looks like any other.
    """
    with _silent_programs():
        opened = _browse(port, code, url)
    if not opened:
        raise LookupError(_NOT_OPENED)
    sys.stdout.write(_OPENED)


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
    given: int | None, approval: str | None, server: str | None, *, printed: bool
) -> None:
    page = _page_of(given)
    code = issue_code(page.port)
    path = _page_path(page, approval, server)
    _show(
        page.port,
        code,
        f"http://127.0.0.1:{page.port}/{path}#code={code}",
        printed=printed,
    )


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
        _open_page(args.port, args.approval, args.connect, printed=args.print)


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
    parser.add_argument(
        "--print",
        action="store_true",
        help="print the address, which lets its reader decide, and open no browser",
    )
    args = parser.parse_args(argv)
    try:
        _answer(args)
    except (LookupError, FileNotFoundError, PermissionError) as exc:
        sys.stderr.write(_told(exc))
        return 1
    return 0
