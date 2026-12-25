"""The arbora-city fleet profile: a closed, declared set of local connectors.

The profile applies only when the operator selects arbora-city
(ARBORA-FLEET-R085). It is read-only data in one declarative file. A
connector name is data here, never a branch in code. The fixture-serving
mode that makes each connector run without credentials belongs to the
connector SDK; this module implements none of it.

ARBORA-FLEET-R085.2: the file holds one entry ``{ role, server, profile }``
for each role of the city coverage manifest. ``server`` is ``fixture-<role>`` and
``profile`` names the bundled fixture profile of the connector SDK.

ARBORA-FLEET-R085.3: the file also lists the base connectors, which are real. An entry holds
the package, the start function, the allow-list of tools and the settings that bound them.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

PROFILE_PATH = Path(__file__).with_name("arbora_city_fleet.json")
PROFILE_VERSION = 4

#: Failure keys the onboarding pass uses for shared infrastructure, not for one
#: connector. They always fail the run, in every mode.
INFRASTRUCTURE_KEYS = frozenset({"child-auth", "registry"})

COVERAGE_GAP = "COVERAGE_GAP"
PROFILE_INVALID = "ARBORA_CITY_FLEET_PROFILE_INVALID"


class ArboraCityProfileError(ValueError):
    """The profile file is missing, malformed or not the supported version."""


class ArboraCityFleetRefused(ArboraCityProfileError):
    """A typed refusal: ``code`` is ``COVERAGE_GAP`` or ``ARBORA_CITY_FLEET_PROFILE_INVALID``.

    ``names`` holds each missing role (a gap) or the entry that is invalid.
    """

    def __init__(self, code: str, names: Iterable[str]) -> None:
        self.code = code
        self.names = tuple(names)
        super().__init__(f"{code}: {', '.join(self.names)}")


@dataclass(frozen=True, slots=True)
class FixtureEntry:
    """One fixture connector of arbora-city: a role served from its bundled profile.

    ``port`` is 0 until ``up`` gives the run its free ports; the profile file names none.
    """

    role: str
    server: str
    profile: str
    port: int = 0


@dataclass(frozen=True, slots=True)
class BaseEntry:
    """One real connector that runs beside the fixtures, bounded by its own settings.

    ``start`` and ``cleanup`` are ``module:function``. ``cleanup`` removes what the connector
    made outside the folder of the run, and is empty when it can make nothing there.
    """

    server: str
    package: str
    version: str
    start: str
    tools: tuple[str, ...]
    settings: Mapping[str, str]
    repositories: int = 0
    cleanup: str = ""
    port: int = 0


@dataclass(frozen=True, slots=True)
class ArboraCityFleetProfile:
    """The closed set of connectors arbora-city declares."""

    connectors: frozenset[str]
    entries: tuple[FixtureEntry, ...] = field(default=())
    base: tuple[BaseEntry, ...] = field(default=())

    def without_base(self) -> ArboraCityFleetProfile:
        """The profile of a run that has no base connectors."""
        return replace(
            self, connectors=frozenset(e.server for e in self.entries), base=()
        )


_ENTRY_FIELDS = frozenset({"role", "server", "profile"})


def _entry_is_valid(raw: Mapping[str, Any]) -> bool:
    """The shape rules of one entry: ``fixture-<role>`` served from the profile of its role."""
    role = raw["role"]
    return (
        set(raw) == _ENTRY_FIELDS
        and isinstance(role, str)
        and bool(role)
        and raw["server"] == f"fixture-{role}"
        and raw["profile"] == role
    )


def _entry(raw: Any, position: int) -> FixtureEntry:
    complete = isinstance(raw, dict) and _ENTRY_FIELDS <= set(raw)
    label = raw.get("role") if isinstance(raw, dict) else None
    name = label if isinstance(label, str) and label else f"entry {position}"
    if not complete or not _entry_is_valid(raw):
        raise ArboraCityFleetRefused(PROFILE_INVALID, [name])
    return FixtureEntry(raw["role"], raw["server"], raw["profile"])


_BASE_REQUIRED = frozenset(
    {"server", "package", "version", "start", "tools", "settings"}
)
_BASE_OPTIONAL = frozenset({"cleanup", "repositories"})
_SERVER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+){1,3}")
_FUNCTION = re.compile(r"[a-z_][a-z0-9_.]*:[a-z_][a-z0-9_]*")
_TOOL = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_SETTING = re.compile(r"[A-Z][A-Z0-9_]{0,127}")
#: A setting that carries a credential, or points a client at one, never belongs here.
_CREDENTIAL = re.compile(
    r"TOKEN|SECRET|PASSW|CREDENTIAL|(^|_)KEY(_|$)|KUBECONFIG|AUTH_SOCK"
)
#: The names the start itself decides for every child.
_RESERVED = frozenset(
    {"PATH", "HOME", "PYTHONPATH", "VIRTUAL_ENV", "MCP_ENABLED_TOOLS"}
)
PLACEHOLDERS = frozenset({"{folder}", "{home}", "{label}"})


def _matches(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _setting_is_valid(name: Any, value: Any) -> bool:
    return (
        _matches(_SETTING, name)
        and name not in _RESERVED
        and not _CREDENTIAL.search(name)
        and isinstance(value, str)
        and set(re.findall(r"\{[^}]*\}", value)) <= PLACEHOLDERS
    )


def _tools_are_valid(tools: Any) -> bool:
    return (
        isinstance(tools, list)
        and bool(tools)
        and all(_matches(_TOOL, tool) for tool in tools)
        and not _repeats(tools)
    )


def _base_functions_are_valid(raw: Mapping[str, Any]) -> bool:
    cleanup = raw.get("cleanup", "")
    return _matches(_FUNCTION, raw["start"]) and (
        cleanup == "" or _matches(_FUNCTION, cleanup)
    )


def _settings_are_valid(settings: Any) -> bool:
    return isinstance(settings, dict) and all(
        _setting_is_valid(name, value) for name, value in settings.items()
    )


def _base_is_valid(raw: Mapping[str, Any]) -> bool:
    """The shape rules of one base entry; a fixture name is never a base connector."""
    repositories = raw.get("repositories", 0)
    return (
        set(raw) <= _BASE_REQUIRED | _BASE_OPTIONAL
        and not raw["server"].startswith("fixture-")
        and _matches(_SERVER, raw["package"])
        and _matches(_VERSION, raw["version"])
        and _base_functions_are_valid(raw)
        and _tools_are_valid(raw["tools"])
        and _settings_are_valid(raw["settings"])
        and type(repositories) is int
        and 0 <= repositories <= 5
    )


def _base_entry(raw: Any, position: int) -> BaseEntry:
    named = isinstance(raw, dict) and _matches(_SERVER, raw.get("server"))
    name = raw["server"] if named else f"base entry {position}"
    if not named or not set(raw) >= _BASE_REQUIRED or not _base_is_valid(raw):
        raise ArboraCityFleetRefused(PROFILE_INVALID, [name])
    return BaseEntry(
        **{
            **raw,
            "tools": tuple(raw["tools"]),
            "settings": MappingProxyType(dict(raw["settings"])),
        }
    )


def _repeats(values: Iterable[Any]) -> list[Any]:
    counts = Counter(values)
    return sorted(value for value, count in counts.items() if count > 1)


def _check_unique(entries: tuple[FixtureEntry, ...]) -> None:
    repeated = [f"role {r}" for r in _repeats(e.role for e in entries)]
    if repeated:
        raise ArboraCityFleetRefused(PROFILE_INVALID, repeated)


def manifest_roles(manifest: Mapping[str, Any]) -> tuple[str, ...]:
    """The role keys of a city coverage manifest."""
    return tuple(str(role["key"]) for role in manifest.get("roles", []))


def check_manifest_roles(
    entries: tuple[FixtureEntry, ...], manifest: Mapping[str, Any]
) -> None:
    """Refuse an entry whose role is not in the manifest, then a role with no entry."""
    roles = set(manifest_roles(manifest))
    unknown = [e.role for e in entries if e.role not in roles]
    if unknown:
        raise ArboraCityFleetRefused(PROFILE_INVALID, unknown)
    missing = sorted(roles - {e.role for e in entries})
    if missing:
        raise ArboraCityFleetRefused(COVERAGE_GAP, missing)


def _declared_base(raw: Mapping[str, Any]) -> tuple[BaseEntry, ...]:
    declared = raw.get("base")
    if not isinstance(declared, list):
        raise ArboraCityProfileError("arbora-city fleet profile needs a base list")
    base = tuple(_base_entry(item, number) for number, item in enumerate(declared))
    repeated = _repeats(entry.server for entry in base)
    if repeated:
        raise ArboraCityFleetRefused(PROFILE_INVALID, repeated)
    return base


def _declared_entries(
    target: Path,
) -> tuple[tuple[FixtureEntry, ...], tuple[BaseEntry, ...]]:
    try:
        raw: Any = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArboraCityProfileError("arbora-city fleet profile unreadable") from exc
    if not isinstance(raw, dict) or raw.get("version") != PROFILE_VERSION:
        raise ArboraCityProfileError("arbora-city fleet profile version unsupported")
    declared = raw.get("fleet")
    if not isinstance(declared, list) or not declared:
        raise ArboraCityProfileError(
            "arbora-city fleet profile needs a closed entry list"
        )
    fixtures = tuple(_entry(item, number) for number, item in enumerate(declared))
    return fixtures, _declared_base(raw)


def load_arbora_city_profile(
    path: Path | None = None, manifest: Mapping[str, Any] | None = None
) -> ArboraCityFleetProfile:
    """Read and validate the profile; a malformed file refuses, never defaults.

    With ``manifest`` (the city coverage manifest) the profile must hold exactly
    one entry for each manifest role.
    """
    entries, base = _declared_entries(path or PROFILE_PATH)
    _check_unique(entries)
    if manifest is not None:
        check_manifest_roles(entries, manifest)
    servers = frozenset(e.server for e in (*entries, *base))
    return ArboraCityFleetProfile(servers, entries, base)


def _placed[E: (FixtureEntry, BaseEntry)](
    entries: Sequence[E], ports: Sequence[int]
) -> tuple[E, ...]:
    return tuple(replace(e, port=p) for e, p in zip(entries, ports, strict=True))


def on_ports(
    profile: ArboraCityFleetProfile, ports: Sequence[int]
) -> ArboraCityFleetProfile:
    """The profile with one port of this run for each entry, fixtures first."""
    count = len(profile.entries)
    return replace(
        profile,
        entries=_placed(profile.entries, ports[:count]),
        base=_placed(profile.base, ports[count:]),
    )


def select_endpoints[T](
    endpoints: Collection[T], profile: ArboraCityFleetProfile
) -> tuple[T, ...]:
    """Keep only the declared connectors, in the order given."""
    return tuple(e for e in endpoints if getattr(e, "name", None) in profile.connectors)


def arbora_city_ok(failed: Mapping[str, str], profile: ArboraCityFleetProfile) -> bool:
    """True when no declared connector and no shared infrastructure step failed.

    A failure outside the declared set stays in the report and does not fail
    the run (ARBORA-FLEET-R085.1).
    """
    return not any(
        name in profile.connectors or name in INFRASTRUCTURE_KEYS for name in failed
    )


def onboarding_ok(
    failed: Mapping[str, str], profile: ArboraCityFleetProfile | None
) -> bool:
    """The one exit rule: any failure fails a production run; an arbora-city run follows the profile."""
    return not failed if profile is None else arbora_city_ok(failed, profile)
