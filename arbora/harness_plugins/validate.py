"""Structural validator per profile layout (ARBORA-HARNESS-PLUGINS-R001.7).

A rendered tree passes when it holds the profile's manifest, one door entry for
the native client, a ``SKILL.md`` per bundled skill and well-formed hooks. The
harness's own validator (where one exists) runs in the release proof; this one
runs offline in the bundle test.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import MappingProxyType

from arbora.core.harness_profiles import NATIVE_CLIENT_ID, HookKind, profile
from arbora.harness_plugins.compose import HOSTED_FILES, SERVER_NAME, LocalDoor


def _json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} is not an object")
    return value


def _check_hooks(root: Path, kind: HookKind) -> list[str]:
    problems = []
    hooks = _json(root / "hooks/hooks.json").get("hooks", {})
    for event, groups in hooks.items():
        for group in groups:
            for handler in group.get("hooks", []):
                # A skill hook is always a command: it posts a log record over
                # HTTP, which an MCP tool hook cannot do (R012).
                if group.get("matcher") == "Skill":
                    expected = HookKind.COMMAND.value
                else:
                    expected = kind.value
                if handler.get("type") != expected:
                    problems.append(f"{event}: hook type {handler.get('type')}")
    return problems


def _is_local_entry(entry: dict, harness: str) -> bool:
    """Whether ``entry`` is the local stdio door of the profile (R016.2)."""
    door = LocalDoor()
    if harness == "opencode":
        return entry.get("type") == "local" and entry.get("command") == [
            door.command,
            *door.args,
        ]
    return entry.get("command") == door.command and entry.get("args") == list(door.args)


#: opencode names its OAuth fields in snake case (R006.2); the others in camel case.
_OAUTH_CLIENT_KEY = MappingProxyType({"opencode": "client_id"})


def _door_problems(entry: dict, harness: str) -> list[str]:
    """What is wrong with the one door entry: a local door names no client, a remote one does."""
    if "Authorization" in json.dumps(entry) or "headers" in entry:
        return ["door entry carries a header"]
    if _is_local_entry(entry, harness):
        if {"url", "oauth", "clientId", "client_id"} & set(entry):
            return ["local door entry names a URL or a client"]
        return []
    oauth = entry.get("oauth", {})
    client = oauth.get(_OAUTH_CLIENT_KEY.get(harness, "clientId"))
    if client != NATIVE_CLIENT_ID:
        return ["door entry does not name the native client"]
    return []


def validate_tree(harness: str, root: Path) -> list[str]:
    """Every structural problem of the tree; empty means valid."""
    prof = profile(harness)
    problems: list[str] = []
    if prof.manifest is None:
        return [
            f"missing {name}" for name in HOSTED_FILES if not (root / name).is_file()
        ]
    if not (root / prof.manifest).is_file():
        return [f"missing {prof.manifest}"]
    manifest = _json(root / prof.manifest)
    if not manifest.get("name") or not manifest.get("version"):
        problems.append("manifest lacks name or version")
    skills = sorted(p.parent.name for p in (root / "skills").glob("*/SKILL.md"))
    if not skills:
        problems.append("no skills")
    if harness == "opencode":
        bundle = _json(root / "bundle.json")
        entry = bundle["door"]["entry"]
        problems += _door_problems(entry, harness)
        if (
            not _is_local_entry(entry, harness)
            and entry.get("oauth", {}).get("redirect_uri") != prof.callback
        ):
            problems.append("door does not name the native client and callback")
        if sorted(bundle["skills"]) != skills:
            problems.append("bundle skills differ from the skill tree")
        if not (root / "server.ts").is_file():
            problems.append("missing server.ts")
        return problems
    server = _json(root / ".mcp.json")["mcpServers"].get(SERVER_NAME, {})
    problems += _door_problems(server, harness)
    problems += _check_hooks(root, prof.hook_kind)
    return problems


__all__ = ["validate_tree"]
