"""``arbora open``: a one-time address for the page of the running local service."""

from __future__ import annotations

import argparse
import sys
import webbrowser

from arbora.security.local_access import (
    CODE_TTL_S,
    DEFAULT_WEB_UI_PORT,
    WEB_UI_PORT_ENV,
    access_dir,
    issue_code,
)


def _port_of(given: int | None) -> int:
    """The given port, else the web page's while one serves, else arbora's own."""
    from arbora.core.environment import read_env

    if given is not None:
        return given
    page = int(str(read_env(WEB_UI_PORT_ENV, "") or "") or DEFAULT_WEB_UI_PORT)
    return page if (access_dir() / f"secret-{page}").is_file() else 8000


def _show(url: str) -> None:
    """Open the address in this computer's browser; print it where none opens."""
    lasts = f"The address works once, for {CODE_TTL_S // 60} minutes."
    if sys.stdout.isatty() and webbrowser.open(url):
        sys.stdout.write("Opened the page in your browser.\n")
        return
    sys.stdout.write(f"{url}\n{lasts}\n")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="arbora open")
    parser.add_argument("--port", type=int)
    port = _port_of(parser.parse_args(argv).port)
    try:
        code = issue_code(port)
    except FileNotFoundError as exc:
        sys.stderr.write(f"{exc}; start it first\n")
        return 1
    _show(f"http://127.0.0.1:{port}/#code={code}")
    return 0
