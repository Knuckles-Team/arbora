"""The arbora-city fleet profile: a closed, declared set of local connectors.

The profile applies only when the operator selects arbora-city
(ARBORA-FLEET-R085). It is read-only data in one declarative file. A
connector name is data here, never a branch in code. The fixture-serving
mode that makes each connector run without credentials belongs to the
connector SDK; this module implements none of it.

ARBORA-FLEET-R085.2: the file holds one entry ``{ role, server, profile }``
for each role of the city coverage manifest. ``server`` is ``fixture-<role>`` and
``profile`` names the bundled fixture profile of the connector SDK.
"""

import json
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

PROFILE_PATH = Path(__file__).with_name("arbora_city_fleet.json")
PROFILE_VERSION = 3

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
class ArboraCityFleetProfile:
    """The closed set of connectors arbora-city declares."""

    connectors: frozenset[str]
    entries: tuple[FixtureEntry, ...] = field(default=())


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


def _declared_entries(target: Path) -> tuple[FixtureEntry, ...]:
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
    return tuple(_entry(item, number) for number, item in enumerate(declared))


def load_arbora_city_profile(
    path: Path | None = None, manifest: Mapping[str, Any] | None = None
) -> ArboraCityFleetProfile:
    """Read and validate the profile; a malformed file refuses, never defaults.

    With ``manifest`` (the city coverage manifest) the profile must hold exactly
    one entry for each manifest role.
    """
    entries = _declared_entries(path or PROFILE_PATH)
    _check_unique(entries)
    if manifest is not None:
        check_manifest_roles(entries, manifest)
    return ArboraCityFleetProfile(frozenset(e.server for e in entries), entries)


def on_ports(
    profile: ArboraCityFleetProfile, ports: Sequence[int]
) -> ArboraCityFleetProfile:
    """The profile with one port of this run for each entry, in order."""
    placed = tuple(
        replace(entry, port=port)
        for entry, port in zip(profile.entries, ports, strict=True)
    )
    return replace(profile, entries=placed)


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
