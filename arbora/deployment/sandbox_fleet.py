"""The sandbox fleet profile: one fixture profile for each city role.

The profile applies only when the operator selects the sandbox
(ARBORA-FLEET-R085). It is read-only data in one declarative file. A
connector name is data here, never a branch in code. The fixture-serving
mode that makes each connector run without credentials belongs to the
connector SDK; this module implements none of it.

The roles come from the city coverage manifest (ARBORA-FLEET-R085.2). The
manifest ships in the npm package of the city engine and Arbora is Python, so
``city_coverage.json`` is a byte copy of it, pinned by ``city_coverage.source.json``
(package, version and sha256). Arbora holds no role list of its own.
"""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROFILE_PATH = Path(__file__).with_name("sandbox_fleet.json")
MANIFEST_PATH = Path(__file__).with_name("city_coverage.json")
MANIFEST_SOURCE_PATH = Path(__file__).with_name("city_coverage.source.json")
PROFILE_VERSION = 2
SERVER_PREFIX = "fixture-"

#: Failure keys the onboarding pass uses for shared infrastructure, not for one
#: connector. They always fail the run, in every mode.
INFRASTRUCTURE_KEYS = frozenset({"child-auth", "registry"})


class SandboxProfileError(ValueError):
    """The profile file is missing, malformed or not the supported version."""

    code = "SANDBOX_FLEET_PROFILE_INVALID"


class SandboxFleetProfileInvalid(SandboxProfileError):
    """An entry is malformed, duplicated or names a role outside the manifest."""

    def __init__(self, entry: object, reason: str) -> None:
        super().__init__(f"{reason}: {entry!r}")
        self.entry = entry
        self.reason = reason


class CoverageGap(SandboxProfileError):
    """A role of the manifest has no entry in the profile."""

    code = "COVERAGE_GAP"

    def __init__(self, roles: list[str]) -> None:
        super().__init__(f"roles without a sandbox entry: {roles}")
        self.roles = roles


@dataclass(frozen=True, slots=True)
class SandboxEntry:
    """One fixture profile of the sandbox fleet."""

    role: str
    server: str
    profile: str
    port: int


@dataclass(frozen=True, slots=True)
class SandboxFleetProfile:
    """The closed set of connectors the sandbox declares."""

    connectors: frozenset[str]
    entries: tuple[SandboxEntry, ...] = ()


def _read(target: Path, what: str) -> Any:
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SandboxProfileError(f"{what} unreadable") from exc


def manifest_roles(path: Path | None = None) -> tuple[str, ...]:
    """The role keys of the vendored city coverage manifest, sorted."""
    raw = _read(path or MANIFEST_PATH, "city coverage manifest")
    roles = raw.get("roles") if isinstance(raw, dict) else None
    rows = roles if isinstance(roles, list) else []
    keys = [str(r["key"]) for r in rows if isinstance(r, dict) and r.get("key")]
    if not keys or len(keys) != len(rows):
        raise SandboxProfileError("city coverage manifest holds no role keys")
    return tuple(sorted(keys))


def _entry(raw: Any, roles: frozenset[str]) -> SandboxEntry:
    if not isinstance(raw, dict) or set(raw) != {"role", "server", "profile", "port"}:
        raise SandboxFleetProfileInvalid(raw, "entry needs role, server, profile, port")
    role, server, profile, port = (
        raw[k] for k in ("role", "server", "profile", "port")
    )
    if not (
        isinstance(role, str) and isinstance(server, str) and isinstance(profile, str)
    ):
        raise SandboxFleetProfileInvalid(raw, "entry fields are strings")
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
        raise SandboxFleetProfileInvalid(raw, "port is an integer from 1024 to 65535")
    if role not in roles:
        raise SandboxFleetProfileInvalid(raw, "role is not in the coverage manifest")
    if server != SERVER_PREFIX + role or profile != role:
        raise SandboxFleetProfileInvalid(
            raw, "server is fixture-<role> and profile is the role"
        )
    return SandboxEntry(role, server, profile, port)


def load_sandbox_profile(
    path: Path | None = None, manifest: Path | None = None
) -> SandboxFleetProfile:
    """Read and validate the profile against the manifest; a bad file refuses."""
    raw: Any = _read(path or PROFILE_PATH, "sandbox fleet profile")
    if not isinstance(raw, dict) or raw.get("version") != PROFILE_VERSION:
        raise SandboxProfileError("sandbox fleet profile version unsupported")
    rows = raw.get("entries")
    if not isinstance(rows, list) or not rows:
        raise SandboxProfileError("sandbox fleet profile needs a closed entry list")
    roles = frozenset(manifest_roles(manifest))
    entries = tuple(_entry(row, roles) for row in rows)
    for field in ("role", "port"):
        seen: set[object] = set()
        for entry, row in zip(entries, rows, strict=True):
            value = getattr(entry, field)
            if value in seen:
                raise SandboxFleetProfileInvalid(row, f"duplicate {field}")
            seen.add(value)
    missing = sorted(roles - {e.role for e in entries})
    if missing:
        raise CoverageGap(missing)
    return SandboxFleetProfile(
        connectors=frozenset(e.server for e in entries), entries=entries
    )


def select_endpoints[T](
    endpoints: Collection[T], profile: SandboxFleetProfile
) -> tuple[T, ...]:
    """Keep only the declared connectors, in the order given."""
    return tuple(e for e in endpoints if getattr(e, "name", None) in profile.connectors)


def sandbox_ok(failed: Mapping[str, str], profile: SandboxFleetProfile) -> bool:
    """True when no declared connector and no shared infrastructure step failed.

    A failure outside the declared set stays in the report and does not fail
    the run (ARBORA-FLEET-R085.1).
    """
    return not any(
        name in profile.connectors or name in INFRASTRUCTURE_KEYS for name in failed
    )


def onboarding_ok(
    failed: Mapping[str, str], profile: SandboxFleetProfile | None
) -> bool:
    """The one exit rule: any failure fails a production run; a sandbox run follows the profile."""
    return not failed if profile is None else sandbox_ok(failed, profile)
