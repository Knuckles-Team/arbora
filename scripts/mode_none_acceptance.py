"""Acceptance of the quick start without sign-in, on a fresh Compose start.

Every step of the person's way, from an empty store: start, ``arbora open``, the
web page (chat, settings, approvals, in the browser file given), the client lines,
a restart. A step that the release does not do yet fails here.

    python scripts/mode_none_acceptance.py IMAGE BROWSER_TEST
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

#: The quick way's one file; it needs no other.
COMPOSE = Path(__file__).resolve().parents[1] / "deploy" / "compose" / "local.yaml"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "acceptance", "version": "1"},
    },
}


class Deployment:
    def __init__(self, image: str) -> None:
        self._environment = os.environ | {"ARBORA_IMAGE": image}
        project = f"arbora-acceptance-{os.getpid()}"
        self._base = ["docker", "compose", "-p", project, "-f", str(COMPOSE)]

    def run(self, *args: str) -> str:
        done = subprocess.run(
            [*self._base, *args],
            check=True,
            capture_output=True,
            text=True,
            env=self._environment,
        )
        return done.stdout

    def wait_ready(self, seconds: int) -> None:
        self.run("up", "-d", "--wait", "--wait-timeout", str(seconds))

    def arbora(self, *args: str) -> str:
        return self.run("exec", "-T", "arbora", "arbora", *args)


def address(deployment: Deployment) -> str:
    """The one-time address the command in the container prints."""
    printed = deployment.arbora("open", "--print").split()
    return next(word for word in printed if word.startswith("http://"))


def http_client(deployment: Deployment) -> tuple[str, str]:
    lines = [
        json.loads(line)["mcpServers"]["arbora"]
        for line in deployment.arbora("open", "--client").splitlines()
        if line.startswith("{")
    ]
    stdio, http = lines
    assert stdio["args"] == ["--transport", "stdio"], "stdio line comes first"
    return http["url"], http["headers"]["Authorization"]


def status_of(url: str, authorization: str | None) -> int:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if authorization:
        headers["Authorization"] = authorization
    request = urllib.request.Request(url, json.dumps(INITIALIZE).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status
    except urllib.error.HTTPError as refused:
        return refused.code


def browser(test: Path, deployment: Deployment, stage: str, profile: str) -> None:
    subprocess.run(
        ["npx", "playwright", "test", test.name],
        check=True,
        cwd=test.parent,
        env=os.environ
        | {
            "MODE_NONE_OPEN_URL": address(deployment),
            "MODE_NONE_STAGE": stage,
            "MODE_NONE_PROFILE": profile,
        },
    )


def step(name: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {name}", flush=True)


def accept(deployment: Deployment, test: Path, profile: str, wait: int) -> None:
    step("fresh start")
    deployment.wait_ready(wait)
    step("web page: open, chat, settings, approvals")
    browser(test, deployment, "first", profile)
    step("client lines from outside the container")
    url, authorization = http_client(deployment)
    assert status_of(url, authorization) == 200, "the printed line does not work"
    assert status_of(url, None) == 401, "a request without the secret was answered"
    step("restart")
    deployment.run("restart", "arbora")
    deployment.wait_ready(wait)
    step("web page after the restart")
    browser(test, deployment, "after-restart", profile)
    assert http_client(deployment) == (url, authorization), "the secret changed"
    logs = deployment.run("logs", "--no-color", "arbora")
    assert authorization.split()[1] not in logs, "the secret is in the log"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    parser.add_argument("browser_test", type=Path)
    parser.add_argument("--wait", type=int, default=900)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        profile = str(Path(folder) / "browser-profile")
        deployment = Deployment(args.image)
        try:
            accept(deployment, args.browser_test.resolve(), profile, args.wait)
        finally:
            # Only this run's own project and its empty-at-start volumes.
            deployment.run("down", "--volumes")
    step("accepted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
