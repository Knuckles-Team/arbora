"""``arbora open``: a one-time address for the page of the running local service."""

from __future__ import annotations

import argparse
import sys

from arbora.security.local_access import CODE_TTL_S, issue_code


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="arbora open")
    parser.add_argument("--port", type=int, default=8000)
    port = parser.parse_args(argv).port
    try:
        code = issue_code(port)
    except FileNotFoundError as exc:
        sys.stderr.write(f"{exc}; start it first\n")
        return 1
    sys.stdout.write(
        f"http://127.0.0.1:{port}/#code={code}\n"
        f"The address works once, for {CODE_TTL_S // 60} minutes.\n"
    )
    return 0
