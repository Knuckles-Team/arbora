"""The sandbox fleet profiles: named, closed, declared sets of local connectors.

A profile applies only when the operator selects the sandbox
(ARBORA-FLEET-R085, ARBORA-DEPLOY-R019.11). Profiles are read-only data in one
declarative file. A connector name is data here, never a branch in code. An
entry that names a published ``package`` and its console ``script`` is one the
sandbox launches itself (ARBORA-DEPLOY-R019.12); the fixture-serving mode of a
connector belongs to the connector SDK, and this module implements none of it.
"""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROFILE_PATH = Path(__file__).with_name("sandbox_fleet.json")
PROFILE_VERSION = 2
#: The profile ``onboard-fleet --sandbox`` reads.
DEFAULT_PROFILE = "fixture"
LOOPBACK = "127.0.0.1"

#: Failure keys the onboarding pass uses for shared infrastructure, not for one
#: connector. They always fail the run, in every mode.
INFRASTRUCTURE_KEYS = frozenset({"child-auth", "registry"})


class SandboxProfileError(ValueError):
    """The profile file is missing, malformed, not the supported version, or the name is unknown."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True, slots=True)
class ConnectorLaunch:
    """One connector the sandbox starts itself: the published package and its script."""

    name: str
    package: str
    script: str

    def command(self, port: int) -> list[str]:
        """The loopback streamable-HTTP serving command, without authentication."""
        return [
            "uvx",
            "--from",
            self.package,
            self.script,
            "--transport",
            "streamable-http",
            "--host",
            LOOPBACK,
            "--port",
            str(port),
            "--auth-type",
            "none",
        ]


@dataclass(frozen=True, slots=True)
class SandboxFleetProfile:
    """The closed set of connectors one profile declares."""

    connectors: frozenset[str]
    #: The entries the sandbox launches, in declared order.
    launches: tuple[ConnectorLaunch, ...] = ()
    name: str = DEFAULT_PROFILE


def _invalid(message: str) -> SandboxProfileError:
    return SandboxProfileError("SANDBOX_FLEET_PROFILE_INVALID", message)


_ENTRY_FIELDS = frozenset({"name", "package", "script"})


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _entry_name(raw: Any) -> str:
    if not isinstance(raw, dict) or not _text(raw.get("name")):
        raise _invalid("an entry needs a name")
    if set(raw) - _ENTRY_FIELDS:
        raise _invalid(f"entry {raw['name']!r} has unknown fields")
    return str(raw["name"])


def _entry(raw: Any) -> tuple[str, ConnectorLaunch | None]:
    name = _entry_name(raw)
    package, script = raw.get("package"), raw.get("script")
    if package is None and script is None:
        return name, None
    if not (_text(package) and _text(script)):
        raise _invalid(f"entry {name!r} needs both package and script")
    return name, ConnectorLaunch(name=name, package=package, script=script)


def profile_names(path: Path | None = None) -> tuple[str, ...]:
    """The profile names the file declares, sorted."""
    return tuple(sorted(_profiles(path or PROFILE_PATH)))


def _profiles(target: Path) -> dict[str, Any]:
    try:
        raw: Any = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _invalid("sandbox fleet profile unreadable") from exc
    if not isinstance(raw, dict) or raw.get("version") != PROFILE_VERSION:
        raise _invalid("sandbox fleet profile version unsupported")
    profiles = raw.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise _invalid("sandbox fleet file needs named profiles")
    return profiles


def _profile_entries(profiles: Mapping[str, Any], name: str) -> list[Any]:
    if name not in profiles:
        known = ", ".join(sorted(profiles))
        raise SandboxProfileError(
            "SANDBOX_FLEET_PROFILE_UNKNOWN", f"no profile {name!r}; known: {known}"
        )
    body = profiles[name]
    entries = body.get("connectors") if isinstance(body, dict) else None
    if not isinstance(entries, list) or not entries:
        raise _invalid(f"profile {name!r} needs a closed connector list")
    return entries


def load_sandbox_profile(
    path: Path | None = None, name: str = DEFAULT_PROFILE
) -> SandboxFleetProfile:
    """Read and validate one named profile; a malformed file refuses, never defaults."""
    parsed = [
        _entry(item) for item in _profile_entries(_profiles(path or PROFILE_PATH), name)
    ]
    names = [n for n, _ in parsed]
    if len(set(names)) != len(names):
        raise _invalid(f"profile {name!r} names a connector twice")
    return SandboxFleetProfile(
        connectors=frozenset(names),
        launches=tuple(launch for _, launch in parsed if launch is not None),
        name=name,
    )


def render_mcp_config(urls: Mapping[str, str]) -> dict[str, Any]:
    """The sandbox-local MCP config: one loopback streamable-HTTP entry per connector."""
    for name, url in urls.items():
        if not url.startswith(f"http://{LOOPBACK}:"):
            raise _invalid(f"connector {name!r} is not on loopback")
    return {
        "mcpServers": {
            name: {"url": url, "transport": "streamable-http"}
            for name, url in sorted(urls.items())
        }
    }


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
