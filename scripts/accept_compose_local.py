#!/usr/bin/env python3
"""Acceptance of the local Compose way: the documented commands in an empty folder.

It copies ``deploy/compose/local.yaml`` alone into a new folder, starts it on an
empty volume, takes the address from ``arbora open``, stores one entry, reads it,
stops, starts again and reads it again. A caller without the session gets 401.
Every command it runs is printed. ``ARBORA_IMAGE`` overrides the released image.

It removes its own project and volumes at the end, and only those.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

LOCAL = Path(__file__).resolve().parents[1] / "deploy" / "compose" / "local.yaml"
PROJECT = f"arbora-accept-{uuid.uuid4().hex[:8]}"
ENTRY = {"namespace": "acceptance", "key": "first-question"}
ADDRESS = re.compile(r"^(http://127\.0\.0\.1:\d+)/#code=(\S+)$", re.MULTILINE)


class Failed(Exception):
    """One acceptance step did not hold."""


def compose(folder: Path, *arguments: str, timeout: int = 900) -> str:
    command = ["docker", "compose", "-p", PROJECT, "-f", "local.yaml", *arguments]
    print("$", " ".join(command), flush=True)
    done = subprocess.run(
        command, cwd=folder, capture_output=True, text=True, timeout=timeout
    )
    if done.returncode:
        raise Failed(f"{arguments[0]} exited {done.returncode}: {done.stderr[-2000:]}")
    return done.stdout


def call(
    base: str, path: str, body: dict | None, headers: dict[str, str]
) -> tuple[int, dict]:
    request = urllib.request.Request(
        base + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Origin": base, **headers},
        method="GET" if body is None else "POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            return reply.status, document(reply.read())
    except urllib.error.HTTPError as refused:
        return refused.code, document(refused.read())


def document(body: bytes) -> dict:
    """The answer as JSON; anything else is kept as text for the failure report."""
    try:
        return json.loads(body or b"{}")
    except ValueError:
        return {"text": body.decode(errors="replace")[:2000]}


def find(document: object, name: str) -> object:
    """The first value stored under ``name`` anywhere in a JSON document."""
    if isinstance(document, dict):
        if name in document:
            return document[name]
        document = list(document.values())
    if isinstance(document, list):
        return next((v for v in (find(item, name) for item in document) if v), None)
    return None


def operation(base: str, session: str, op: str, params: dict) -> dict:
    headers = {
        "x-arbora-page-session": session,
        "idempotency-key": uuid.uuid4().hex,
    }
    status, reply = call(base, f"/api/v1/ops/{op}", params, headers)
    plan = find(reply, "plan_ref")
    if plan:  # a write previews first and runs when the preview is sent back
        headers["arbora-plan-ref"] = str(plan)
        status, reply = call(base, f"/api/v1/ops/{op}", params, headers)
    if status != 200:
        raise Failed(f"{op} answered {status}: {reply}")
    return reply


def sign_in(folder: Path) -> tuple[str, str, str]:
    """The address, the session and the spent code of one ``arbora open``."""
    printed = compose(folder, "exec", "-T", "arbora", "arbora", "open", "--print")
    found = ADDRESS.search(printed)
    if not found:
        raise Failed("arbora open printed no address with a code")
    base, code = found.groups()
    status, reply = call(base, "/local/session", {"code": code}, {})
    if status != 200 or not reply.get("session"):
        raise Failed(f"the code was not accepted: {status}")
    return base, reply["session"], code


def page_is_there(base: str, session: str) -> None:
    """The page loads, and its person may read the list of what waits for a decision."""
    status, reply = call(base, "/", None, {"Accept": "text/html"})
    if status != 200 or "<html" not in str(reply.get("text", "")).lower():
        raise Failed(f"the page answered {status}")
    operation(base, session, "approvals.list", {})


def refused_without_the_secret(base: str, spent_code: str) -> None:
    attempts = {
        "a read without a session": call(base, "/api/v1/ops/memory.read", ENTRY, {}),
        "a read with a made-up session": call(
            base,
            "/api/v1/ops/memory.read",
            ENTRY,
            {"x-arbora-page-session": uuid.uuid4().hex},
        ),
        "the used code again": call(base, "/local/session", {"code": spent_code}, {}),
    }
    for what, (status, reply) in attempts.items():
        if status != 401 or find(reply, "code") != "LOCAL_SECRET_REQUIRED":
            raise Failed(f"{what} was answered {status}, not refused")


def read_back(base: str, session: str, marker: str) -> None:
    if marker not in json.dumps(operation(base, session, "memory.read", ENTRY)):
        raise Failed("the stored entry was not in the answer")


def data_key(folder: Path, earlier: str = "") -> str:
    """The digest of the data key on the volume, mode 0600; the key is never read out."""
    shown = compose(
        folder,
        "exec",
        "-T",
        "arbora",
        "sh",
        "-c",
        "stat -c %a /var/lib/arbora/engine.key && sha256sum /var/lib/arbora/engine.key",
    ).split()
    if shown[:1] != ["600"]:
        raise Failed("the data key is missing or others can read it")
    if earlier and shown[1] != earlier:
        raise Failed("the data key changed at the restart")
    return shown[1]


def accept(folder: Path) -> None:
    marker = uuid.uuid4().hex
    compose(folder, "up", "-d", "--wait")
    key = data_key(folder)
    base, session, code = sign_in(folder)
    page_is_there(base, session)
    refused_without_the_secret(base, code)
    operation(base, session, "memory.write", {**ENTRY, "value": {"marker": marker}})
    read_back(base, session, marker)
    if code in compose(folder, "logs", "--no-color"):
        raise Failed("the one-time code is in the log")
    compose(folder, "down")
    compose(folder, "up", "-d", "--wait")
    data_key(folder, key)
    base, session, code = sign_in(folder)
    read_back(base, session, marker)
    refused_without_the_secret(base, code)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="arbora-accept-") as name:
        folder = Path(name)
        shutil.copy(LOCAL, folder / "local.yaml")
        try:
            accept(folder)
        except Failed as failure:
            print(f"FAILED: {failure}", file=sys.stderr)
            subprocess.run(
                ["docker", "compose", "-p", PROJECT, "-f", "local.yaml"]
                + ["logs", "--no-color", "--tail", "400"],
                cwd=folder,
                check=False,
                timeout=120,
            )
            return 1
        finally:
            subprocess.run(
                ["docker", "compose", "-p", PROJECT, "-f", "local.yaml"]
                + ["down", "--volumes"],
                cwd=folder,
                check=False,
                timeout=900,
            )
    print("PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
