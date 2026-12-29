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

from arbora.core.harness_profiles import (
    NATIVE_CLIENT_ID,
    HarnessProfile,
    HookKind,
    profile,
)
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


def _check_devin_hooks(root: Path, kind: HookKind) -> list[str]:
    """The devin hook file holds top-level event keys, with no wrapper (R027)."""
    problems = []
    for event, groups in _json(root / "hooks/hooks.json").items():
        for group in groups:
            for handler in group.get("hooks", []):
                if handler.get("type") != kind.value:
                    problems.append(f"{event}: hook type {handler.get('type')}")
    return problems


def _check_antigravity_hooks(root: Path, kind: HookKind) -> list[str]:
    """``hooks.json`` holds named hook groups; the events hold flat handlers (R028)."""
    problems = []
    for group_name, events in _json(root / "hooks.json").items():
        if not isinstance(events, dict):
            problems.append(f"{group_name}: hook group is not an object")
            continue
        for event, handlers in events.items():
            for handler in handlers:
                if handler.get("type") != kind.value:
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


def _native_client(entry: dict, harness: str) -> object:
    """The client ID the remote door entry names, in the harness's own shape."""
    if harness == "devin":
        # The devin remote entry names the client in ``oauthClientId`` (R027).
        return entry.get("oauthClientId")
    return entry.get("oauth", {}).get(_OAUTH_CLIENT_KEY.get(harness, "clientId"))


def _door_problems(entry: dict, harness: str) -> list[str]:
    """What is wrong with the one door entry: a local door names no client, a remote one does."""
    if "Authorization" in json.dumps(entry) or "headers" in entry:
        return ["door entry carries a header"]
    if _is_local_entry(entry, harness):
        if {"url", "oauth", "clientId", "client_id"} & set(entry):
            return ["local door entry names a URL or a client"]
        return []
    if _native_client(entry, harness) != NATIVE_CLIENT_ID:
        return ["door entry does not name the native client"]
    return []


def _door_and_hook_problems(prof: HarnessProfile, root: Path) -> list[str]:
    """The door entry and the hook file of a tree outside opencode.

    Each harness reads its door from a file of its own (R027, R028); the
    other trees read .mcp.json. Each names its hooks in its own shape.
    """
    door_file = "mcp_config.json" if prof.id == "google-antigravity" else ".mcp.json"
    server = _json(root / door_file)["mcpServers"].get(SERVER_NAME, {})
    problems = _door_problems(server, prof.id)
    if prof.id == "google-antigravity":
        problems += _check_antigravity_hooks(root, prof.hook_kind)
    elif prof.id == "devin":
        problems += _check_devin_hooks(root, prof.hook_kind)
    else:
        problems += _check_hooks(root, prof.hook_kind)
    return problems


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
    return _door_and_hook_problems(prof, root)


__all__ = ["validate_tree"]
