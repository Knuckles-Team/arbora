"""What each shipped agent is made of: its prompt, skill, tools and ontology (ARBORA-BUILTIN-R003).

Everything here is read from arbora's own installed package and named by the digest of
its bytes. A skill is trusted only when it is on :data:`SHIPPED_SKILLS`, the closed list
of skill id and digest: a skill of the same name in a mounted folder or a shared
configuration is never read. The skill's text is part of the instructions, so the bytes
that were checked are the bytes the model receives.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache, lru_cache
from importlib import resources
from pathlib import Path
from types import MappingProxyType

from arbora.builtin_agents.catalog import (
    BUILTIN_AGENTS,
    FOLDER_TOOLS,
    CatalogError,
    prompt_directive,
)

#: The default agent, and the name the web chat asks for; both run the same content.
DEFAULT_AGENT_IDS = ("arbora", "webui-assistant")
_DEFAULT_PROMPT = "default-agent"
#: The web chat holds no read right beyond a run's own, so it gets no ``ask``.
_DEFAULT_TOOLS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"arbora": ("find", "act", "ask"), "webui-assistant": ("find", "act")}
)

#: The one skill every shipped agent works by.
RUN_SKILL = "working-in-a-run"
#: The closed list: skill id to the digest of its whole folder. A change to the folder
#: changes the digest, and a test compares the two.
SHIPPED_SKILLS: Mapping[str, str] = MappingProxyType(
    {
        RUN_SKILL: "sha256:ad0b291a85c7ef2e42ac4c9c3e27bc20c6562186b9e58928f3a5307bb9071676"
    }
)
_ONTOLOGY = "state_machines.ttl"
_FRONTMATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=256)
def _part_digest(content: bytes) -> str:
    """The digest of a part; its bytes do not change while the process runs."""
    return sha256(content)


@dataclass(frozen=True, slots=True)
class Part:
    """One part of an agent: its kind, its name and the bytes the digest covers."""

    kind: str
    name: str
    content: bytes
    summary: str

    @property
    def digest(self) -> str:
        return _part_digest(self.content)

    @property
    def component_id(self) -> str:
        """Named after the content, so changed content is another part."""
        return f"arbora:{self.kind}:{self.name}:{self.digest[7:23]}"


@dataclass(frozen=True, slots=True)
class ShippedAgent:
    """One agent as arbora ships it."""

    agent_id: str
    role: str
    summary: str
    prompt: Part
    skill: Part
    tools: tuple[Part, ...]
    ontology: Part
    model: Part

    @property
    def tool_names(self) -> tuple[str, ...]:
        return tuple(part.name for part in self.tools)

    @property
    def parts(self) -> tuple[Part, ...]:
        return (self.prompt, self.model, *self.tools, self.skill, self.ontology)

    def instructions(self) -> str:
        """The system prompt of a run: the agent's directive, then its skill."""
        return with_skill(self.prompt.content.decode(), self.skill.content.decode())


def with_skill(prompt: str, skill: str) -> str:
    """``prompt`` followed by the skill's text without its front matter."""
    return f"{prompt.rstrip()}\n\n{_FRONTMATTER.sub('', skill).strip()}\n"


def _skills_root() -> Path:
    return Path(str(resources.files("arbora"))) / "skills"


def folder_digest(root: Path) -> str:
    """The digest of every file a skill can load; a link or a missing folder refuses."""
    if root.is_symlink() or not root.is_dir():
        raise CatalogError(f"skill {root.name!r} is not a folder of the package")
    total = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise CatalogError(f"skill {root.name!r} holds a link: {path.name}")
        if path.is_file() and "__pycache__" not in path.parts:
            for item in (path.relative_to(root).as_posix().encode(), path.read_bytes()):
                total.update(len(item).to_bytes(8, "big") + item)
    return "sha256:" + total.hexdigest()


def shipped_skill(skill_id: str) -> str:
    """The text of a skill on the closed list, or :class:`CatalogError`.

    The list and the installed folder must agree; nothing else is searched.
    """
    expected = SHIPPED_SKILLS.get(skill_id)
    root = _skills_root() / skill_id
    if expected is None or folder_digest(root) != expected:
        raise CatalogError(f"skill {skill_id!r} is not the one arbora ships")
    return (root / "SKILL.md").read_text(encoding="utf-8")


def skill_part(skill_id: str) -> Part:
    text = shipped_skill(skill_id)
    return Part(
        "skill", skill_id, text.encode(), f"Skill {skill_id}, shipped by arbora"
    )


_TOOLS = MappingProxyType(
    {
        "find": "Find operations, connector tools, skills and agents",
        "ask": "Read data; changes nothing",
        "act": "Run an operation or a connector tool, after a preview when it changes data",
        "read_file": "Read a file in the folder of the person",
        "list_files": "List the files in the folder of the person",
        "search_files": "Search the files in the folder of the person",
        "edit_file": "Change a part of a file in the folder of the person",
        "write_file": "Write a file in the folder of the person",
        "run_command": "Run a command in the folder of the person",
    }
)


def tool_part(name: str) -> Part:
    return Part("tool", name, f"arbora tool {name}".encode(), _TOOLS[name])


def _ontology_part() -> Part:
    data = (resources.files("arbora") / "ontology" / _ONTOLOGY).read_bytes()
    return Part("ontology", "core", data, "Core ontology pack of arbora")


def _model_part() -> Part:
    return Part(
        "model_profile",
        "registry-default",
        b"the default model of the model registry",
        "The model the registry names as default",
    )


def _agent(
    agent_id: str, role: str, prompt: str, tools: tuple[str, ...]
) -> ShippedAgent:
    return ShippedAgent(
        agent_id=agent_id,
        role=role,
        summary=role,
        prompt=Part(
            "system_prompt",
            prompt,
            prompt_directive(agent_id, prompt).encode(),
            f"Instructions of {role}",
        ),
        skill=skill_part(RUN_SKILL),
        tools=tuple(tool_part(name) for name in tools),
        ontology=_ontology_part(),
        model=_model_part(),
    )


@cache
def shipped_agents() -> Mapping[str, ShippedAgent]:
    """Every agent arbora ships, by the name that is reserved for it."""
    default = {
        name: _agent(
            name, "Arbora - default agent", _DEFAULT_PROMPT, _DEFAULT_TOOLS[name]
        )
        for name in DEFAULT_AGENT_IDS
    }
    builtin = {
        spec.agent_id: _agent(spec.agent_id, spec.role, spec.prompt, spec.tools)
        for spec in BUILTIN_AGENTS
    }
    return MappingProxyType({**default, **builtin})


def works_only_in_a_folder(agent_id: str) -> bool:
    """Whether a shipped agent has tools that only an opened folder of a person gives."""
    agent = shipped_agents().get(agent_id)
    return agent is not None and not set(FOLDER_TOOLS).isdisjoint(agent.tool_names)


@cache
def shipped_parts() -> Mapping[str, Part]:
    """Every part of every shipped agent, by its component id."""
    agents = shipped_agents().values()
    return MappingProxyType({p.component_id: p for a in agents for p in a.parts})


__all__ = [
    "DEFAULT_AGENT_IDS",
    "RUN_SKILL",
    "SHIPPED_SKILLS",
    "Part",
    "ShippedAgent",
    "folder_digest",
    "sha256",
    "shipped_agents",
    "shipped_parts",
    "works_only_in_a_folder",
    "shipped_skill",
    "skill_part",
    "tool_part",
    "with_skill",
]
