"""Compose one harness-neutral bundle (ARBORA-HARNESS-PLUGINS-R001.2, R003.1).

:func:`compose_bundle` returns a frozen :class:`BundleSpec`: the door MCP entry,
the skills, the agent delegates, the commands and the abstract hook intents. It
never names a harness file; the renderers map it onto a layout. The skill set is
the always-on skills of ``always_on.toml`` (four groups, each switchable off by a
configuration layer) plus the declared list (owner decision D4); every other skill
is reached through the door's ``find``. The bundle copies
no MCP prompt: the harness lists the served prompts of the door itself.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from arbora.core import always_on
from arbora.core.harness_profiles import HarnessProfile, Lifecycle

MCP_PATH = "/mcp"
#: The two files of a hosted bundle (ARBORA-HARNESS-PLUGINS-R010.1).
HOSTED_FILES: tuple[str, ...] = ("connection.md", "playbook.md")
SERVER_NAME = "arbora"
PLUGIN_NAME = "arbora"


class SkillMissing(LookupError):
    """A door or declared skill is not installed under any content root."""


@dataclass(frozen=True)
class RemoteDoor:
    """The streamable HTTP door of R008: a URL and the profile's native client."""

    url: str
    client_id: str
    callback: str
    callback_port: int | None


@dataclass(frozen=True)
class LocalDoor:
    """The stdio door: the arbora console script over stdio (ARBORA-HARNESS-PLUGINS-R016.1)."""

    command: str = "arbora"
    args: tuple[str, ...] = ("--transport", "stdio")


#: The setting that names a deployed door's base URL where the harness starts
#: (ARBORA-HARNESS-PLUGINS-R020.1). A published package carries the door URL as
#: this placeholder; the harness reads the setting when it loads the package.
DOOR_URL_SETTING = "ARBORA_DOOR_URL"
DOOR_URL_PLACEHOLDER = "${" + DOOR_URL_SETTING + "}"

#: The door kind of one bundle, chosen once by :func:`compose_bundle`.
Door = LocalDoor | RemoteDoor


@dataclass(frozen=True)
class SkillRef:
    name: str
    source: Path


@dataclass(frozen=True)
class AgentDef:
    name: str
    description: str
    profile_id: str


@dataclass(frozen=True)
class CommandDef:
    name: str
    description: str
    body: str


@dataclass(frozen=True)
class HookIntent:
    point: Lifecycle
    op: str
    trigger: str | None = None
    #: The harness tool name a hook is limited to (a skill hook fires on the skill tool).
    matcher: str | None = None


@dataclass(frozen=True)
class BundleSpec:
    profile_id: str
    door: Door
    skills: tuple[SkillRef, ...]
    agents: tuple[AgentDef, ...]
    commands: tuple[CommandDef, ...]
    hooks: tuple[HookIntent, ...] = field(default_factory=tuple)
    #: Added by the configuration layers (ARBORA-HARNESS-PLUGINS-R013).
    personas: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    policy: tuple[tuple[str, bool | int], ...] = ()
    #: The role persona and the digest of its load set (R014).
    persona: str | None = None
    load_set_digest: str | None = None
    #: The always-on groups this bundle carries (R022).
    groups: tuple[str, ...] = always_on.GROUPS


HOOK_INTENTS: tuple[HookIntent, ...] = (
    HookIntent(Lifecycle.FIRST_PROMPT, "workstream.attach"),
    HookIntent(Lifecycle.BEFORE_COMPACTION, "workstream.checkpoint", "compact"),
    HookIntent(Lifecycle.SESSION_END, "workstream.detach"),
    HookIntent(Lifecycle.SKILL_END, "skills.telemetry.ingest", matcher="Skill"),
)

COMMANDS: tuple[CommandDef, ...] = (
    CommandDef(
        name="handoff",
        description="Record a handoff checkpoint for the next session on this workspace",
        body=(
            "Summarize, in at most 2000 characters, what this session did, what is "
            "left and the open run ids. Then call the arbora `write` tool with "
            '`op="workstream.checkpoint"` and params `harness_session_id` (this '
            "session), `workspace_root` (the current working directory), `summary`, "
            '`run_ids` and `trigger="manual"`. $ARGUMENTS'
        ),
    ),
    CommandDef(
        name="resume",
        description="Read what the last sessions on this workspace left for this one",
        body=(
            'Call the arbora `ask` tool with `op="workstream.get"` and params '
            "`workspace_root` set to the current working directory. Report the last "
            "checkpoint and the other attached sessions, then continue from it. "
            "$ARGUMENTS"
        ),
    ),
)


def remote_door(profile: HarnessProfile, base_url: str) -> RemoteDoor:
    """The remote door: the profile's client and its fixed callback."""
    return RemoteDoor(
        url=base_url.rstrip("/") + MCP_PATH,
        client_id=profile.client_id,
        callback=profile.callback,
        callback_port=profile.callback_port,
    )


def installed_skill_roots() -> tuple[Path, ...]:
    """The ``skills/`` directory of every installed content package."""
    from arbora.core.providers import content_connectors

    return tuple(
        resolved.dirs.skills
        for resolved in content_connectors()
        if resolved.dirs.skills is not None and Path(resolved.dirs.skills).is_dir()
    )


def find_skills(names: Iterable[str], roots: Sequence[Path]) -> tuple[SkillRef, ...]:
    """Resolve each skill name to the first root that holds ``<name>/SKILL.md``."""
    found = []
    for name in dict.fromkeys(names):
        source = next(
            (Path(r) / name for r in roots if (Path(r) / name / "SKILL.md").is_file()),
            None,
        )
        if source is None:
            raise SkillMissing(name)
        found.append(SkillRef(name=name, source=source))
    return tuple(sorted(found, key=lambda s: s.name))


def choose_door(
    profile: HarnessProfile, *, endpoint: str | None, layer_url: str | None
) -> Door:
    """The one door of a bundle: ``--endpoint``, then the ``door.url`` layer key, then local."""
    url = endpoint or layer_url
    return remote_door(profile, url) if url else LocalDoor()


def _groups_on(groups_off: Sequence[str]) -> tuple[str, ...]:
    """The always-on groups that stay on."""
    return tuple(g for g in always_on.GROUPS if g not in set(groups_off))


def compose_bundle(
    profile: HarnessProfile,
    *,
    base_url: str | None = None,
    door_url: str | None = None,
    skills: Sequence[str] = (),
    agents: Sequence[AgentDef] = (),
    skill_roots: Sequence[Path] | None = None,
    persona: str | None = None,
    persona_skills: Sequence[str] = (),
    load_set_digest: str | None = None,
    groups_off: Sequence[str] = (),
) -> BundleSpec:
    """The frozen bundle for ``profile``; :class:`SkillMissing` names a gap.

    ``base_url`` is the ``--endpoint`` and ``door_url`` the resolved ``door.url``
    layer key; with neither the door is the local stdio door (R016.1).

    With a ``persona`` the skill set is the door skills plus exactly the
    ``persona_skills`` the engine returned (its always-on skills first); the
    declared list is not used (ARBORA-HARNESS-PLUGINS-R014). ``groups_off`` names
    the always-on groups a configuration layer switched off (R022.2).
    """
    roots = installed_skill_roots() if skill_roots is None else tuple(skill_roots)
    wanted = persona_skills if persona is not None else skills
    return BundleSpec(
        profile_id=profile.id,
        door=choose_door(profile, endpoint=base_url, layer_url=door_url),
        persona=persona,
        load_set_digest=load_set_digest,
        skills=find_skills(always_on.names(groups_off, wanted), roots),
        groups=_groups_on(groups_off),
        agents=tuple(sorted(agents, key=lambda a: a.name)),
        commands=COMMANDS,
        hooks=tuple(i for i in HOOK_INTENTS if profile.event(i.point) is not None),
    )


__all__ = [
    "COMMANDS",
    "HOOK_INTENTS",
    "HOSTED_FILES",
    "AgentDef",
    "BundleSpec",
    "CommandDef",
    "Door",
    "HookIntent",
    "DOOR_URL_PLACEHOLDER",
    "DOOR_URL_SETTING",
    "LocalDoor",
    "RemoteDoor",
    "SkillMissing",
    "SkillRef",
    "choose_door",
    "compose_bundle",
    "find_skills",
    "remote_door",
]
