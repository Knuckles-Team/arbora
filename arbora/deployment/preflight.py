#!/usr/bin/python
"""Dependency preflight — *can this host run the deployment I picked?*

Where ``doctor`` inspects an already-installed deployment, ``preflight`` answers
the question that comes first: are the host's *tools and runtimes* in place for a
given profile and the optional UI components the operator chose. It is the gate
the one-link installer (``scripts/install.sh``) and the genesis skills run before
they touch anything.

Design notes that shaped the checks:

* **No Rust by default.** ``medulla`` ships as a prebuilt ``maturin``
  ``bindings="bin"`` wheel, so ``pip install medulla`` drops the
  ``medulla-server`` binary straight into ``$VENV/bin``. Rust is only a
  *fallback* — needed when no prebuilt wheel exists for the host arch/libc, or in
  an air-gapped install. The engine check reflects that: missing binary → "install
  the wheel"; ``cargo`` presence is reported as informational, never required.
* **Profile-scoped.** Compose needs Docker; Kubernetes chart deployments need
  kubectl and Helm client tools. These probes do not establish cluster access or
  first-boot acceptance. Named environments use the existing profile validator.
* **Component-scoped.** Node+pnpm are only checked when ``overstory`` is selected;
  Qt system libs + a display only when ``geniusbot`` is selected. The core deploy
  never drags those in.

Reuses :func:`arbora.deployment.doctor_security._result` so a preflight report has
the same shape (and same human/JSON renderers) as a doctor report.
"""

from __future__ import annotations

import importlib.util
import logging
import platform
import shutil
import subprocess  # nosec B404 -- fixed-argv local prerequisite probes
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.api.domain.deployment.genesis_environments import (
    EnvironmentProfileError,
    load_environment_profile,
)
from arbora.core.environment import read_env
from arbora.deployment.package_layout_expectation import (
    EXPECTED_TOP_LEVEL_MODULES,
    OVERSTORY_DISTRIBUTION,
    InstalledPackageFixture,
    OverstoryLayoutError,
    validate_overstory_layout,
)

from .doctor import _RANK, _result
from .webui_reference_model import StaleWebUiReferenceError, current_web_ui_references

# Current deployment profiles from genesis.yaml; named environments are loaded
# separately and never fall back to one of these profiles.
_PROFILE_TARGETS = MappingProxyType(
    {
        "tiny": "bare-metal",
        "single-node-prod": "docker-compose",
        "enterprise": "kubernetes",
    }
)
PROFILES = tuple(_PROFILE_TARGETS)
COMPONENTS = ("agent-terminal-ui", "overstory", "geniusbot")


def _os_family() -> str:
    """Coarse OS family for per-OS remediation hints: ``windows`` / ``macos`` /
    ``linux`` / ``other`` (CONCEPT:MERISTEM-OS.deployment.cross-platform-locks-plus)."""
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return "other"


def _per_os_install_hint(tool: str) -> str:
    """Per-OS package-manager hint for installing ``tool`` (best-effort, advisory).

    Keeps remediation platform-aware so a Windows/macOS operator isn't told to run
    ``apt-get``. Pure string formatting — no shelling out.
    """
    fam = _os_family()
    table = {
        "docker": {
            "linux": "install Docker Engine (`curl -fsSL https://get.docker.com | sh`); enterprise also needs Swarm",
            "macos": "install Docker Desktop (`brew install --cask docker`) and start it",
            "windows": "install Docker Desktop (`winget install Docker.DockerDesktop` or `choco install docker-desktop`) with the WSL2 backend",
        },
        "rust": {
            "linux": "install via rustup (`curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh`)",
            "macos": "install via rustup (`brew install rustup-init && rustup-init`) or the rustup script",
            "windows": "install via rustup (`winget install Rustlang.Rustup`); the MSVC build tools are also required",
        },
        "node": {
            "linux": "install Node>=18 (e.g. `nvm install 18` or your distro package) and `corepack enable`",
            "macos": "install Node>=18 (`brew install node`) and `corepack enable`",
            "windows": "install Node>=18 (`winget install OpenJS.NodeJS.LTS`) and `corepack enable`",
        },
    }
    return table.get(tool, {}).get(fam, f"install {tool} for your platform")


# ── individual checks (each returns one _result; never raises) ──────────────
def _check_python() -> dict[str, Any]:
    v = sys.version_info
    ok = (v.major, v.minor) >= (3, 12)
    detail = f"Python {platform.python_version()} (need >=3.12)"
    if ok:
        return _result("python", "ok", detail)
    return _result(
        "python",
        "fail",
        detail,
        remediation="install Python 3.11, 3.12, 3.13 or 3.14 (e.g. via pyenv/uv)",
    )


def _check_installer() -> dict[str, Any]:
    uv = shutil.which("uv")
    pip = shutil.which("pip") or shutil.which("pip3")
    if uv:
        return _result("installer", "ok", f"uv present ({uv})")
    if pip:
        return _result("installer", "ok", f"pip present ({pip}); uv recommended")
    return _result(
        "installer",
        "fail",
        "neither uv nor pip found",
        remediation="install uv (https://astral.sh/uv) or ensure pip is on PATH",
    )


def _engine_binary_path() -> str | None:
    candidate = Path(sys.executable).parent / "medulla-server"
    if candidate.exists():
        return str(candidate)
    return shutil.which("medulla-server")


def _engine_binary_contract(server_path: str) -> str:
    """Validate the current engine launch contract.

    The packaged binary must advertise ``--idle-shutdown-secs``. There is no
    alternate launch path for a partial engine artifact.
    """
    try:
        out = subprocess.run(  # nosec B603 — fixed argv, our own binary
            [server_path, "--help"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        haystack = f"{out.stdout}\n{out.stderr}"
    except (OSError, subprocess.SubprocessError):
        return "invalid"
    if "--idle-shutdown-secs" in haystack:
        return "current"
    return "invalid"


def _check_engine() -> dict[str, Any]:
    """Engine binary presence + tier — wheel-first, Rust only as a fallback."""
    found = _engine_binary_path()
    cargo = shutil.which("cargo")
    if found:
        contract = _engine_binary_contract(found)
        if contract != "current":
            return _result(
                "engine_binary",
                "fail",
                "medulla-server does not satisfy the current launch contract",
                remediation="install an approved current meristem artifact",
            )
        return _result(
            "engine_binary",
            "ok",
            "medulla-server present; current launch contract verified; no Rust needed",
        )
    # Not installed yet — that's expected pre-install. The wheel provides it.
    cargo_note = (
        f"Rust toolchain present at {cargo} (fallback build available)"
        if cargo
        else f"Rust not installed — only needed if no prebuilt wheel exists for this platform ({_per_os_install_hint('rust')})"
    )
    return _result(
        "engine_binary",
        "warn",
        "medulla-server not found yet (provided by the medulla wheel)",
        remediation=(
            "install the prebuilt wheel: `pip install medulla` (or `uv tool install "
            f"medulla`). {cargo_note}."
        ),
    )


def _check_docker(profile: str, *, required: bool) -> dict[str, Any]:
    docker = shutil.which("docker")
    if not required:
        return _result(
            "docker", "skip", f"not required for profile {profile!r} (zero-infra)"
        )
    if docker:
        return _result("docker", "ok", f"docker present ({docker})")
    return _result(
        "docker",
        "fail",
        f"profile {profile!r} needs a container runtime but docker is not on PATH",
        remediation=_per_os_install_hint("docker"),
        skill="infrastructure-orchestrator",
    )


def _check_kubernetes_tool(tool: str, arguments: tuple[str, ...]) -> dict[str, Any]:
    """Probe a local client only, discarding output and never selecting a context."""
    executable = shutil.which(tool)
    if executable is None:
        return _result(
            tool,
            "fail",
            f"Kubernetes chart deployment requires {tool} on PATH",
            remediation=f"install the {tool} client before deploying",
        )
    try:
        result = subprocess.run(  # nosec B603 -- resolved client, fixed local version flags
            [executable, *arguments],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return _result(tool, "fail", f"{tool} client prerequisite probe failed")
    if result.returncode != 0:
        return _result(tool, "fail", f"{tool} client prerequisite probe failed")
    return _result(
        tool, "ok", f"{tool} client available; cluster and first boot remain unverified"
    )


def _profile_prerequisites(profile: str) -> list[dict[str, Any]]:
    try:
        target = (
            _PROFILE_TARGETS[profile]
            if profile in _PROFILE_TARGETS
            else load_environment_profile(profile).target.orchestrator
        )
    except (EnvironmentProfileError, OSError, ValueError, TypeError, KeyError):
        return [
            _result(
                "deployment_target", "fail", "Unknown or invalid deployment profile"
            )
        ]
    if target == "kubernetes":
        # The current Arbora deployment skill renders its chart (R013).
        return [
            _check_kubernetes_tool("kubectl", ("version", "--client=true")),
            _check_kubernetes_tool("helm", ("version", "--short")),
        ]
    if target in {"bare-metal", "docker-compose", "docker-swarm"}:
        return [_check_docker(profile, required=target != "bare-metal")]
    return [
        _result(
            "deployment_target", "fail", "No prerequisite check for selected target"
        )
    ]


def _node_version() -> tuple[int, ...] | None:
    node = shutil.which("node")
    if not node:
        return None
    try:
        out = subprocess.run(  # nosec B603 -- resolved node executable, fixed flag
            [node, "--version"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        return tuple(int(p) for p in out.lstrip("v").split(".") if p.isdigit())
    except (OSError, subprocess.SubprocessError):
        return ()


def _overstory_module_is_installed(module: str) -> bool:
    if module in sys.modules:
        return True
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _check_webui_reference_model() -> dict[str, Any] | None:
    """R003: every web UI package reference site names the renamed package."""
    try:
        current_web_ui_references()
    except StaleWebUiReferenceError as exc:
        return _result(
            "overstory",
            "fail",
            f"web UI package reference model is stale: {type(exc).__name__}",
            remediation="fix the reference to name the renamed web UI package",
        )
    return None


def _check_installed_webui_layout() -> dict[str, Any] | None:
    """R013: an installed overstory has every module Arbora imports."""
    if not _overstory_module_is_installed("overstory"):
        return None
    fixture = InstalledPackageFixture(
        distribution=OVERSTORY_DISTRIBUTION,
        top_level_modules=tuple(
            module
            for module in EXPECTED_TOP_LEVEL_MODULES
            if _overstory_module_is_installed(module)
        ),
    )
    try:
        validate_overstory_layout(fixture)
    except OverstoryLayoutError as exc:
        return _result(
            "overstory",
            "warn",
            f"installed overstory package layout is incomplete: {type(exc).__name__}",
            remediation="reinstall the overstory extra (`uv sync --extra overstory`)",
        )
    return None


def _check_webui_node_toolchain() -> dict[str, Any]:
    ver = _node_version()
    pnpm = shutil.which("pnpm")
    if ver is None:
        return _result(
            "overstory",
            "fail",
            "Node.js not found (overstory builds with Vite on Node)",
            remediation="install Node.js >=18 and `corepack enable` / `npm i -g pnpm`",
        )
    node_ok = (not ver) or ver[0] >= 18
    if node_ok and pnpm:
        vtxt = ".".join(map(str, ver)) if ver else "present"
        return _result("overstory", "ok", f"Node {vtxt} + pnpm present")
    missing = []
    if not node_ok:
        missing.append(f"Node>=18 (have {'.'.join(map(str, ver))})")
    if not pnpm:
        missing.append("pnpm (the project's package manager)")
    return _result(
        "overstory",
        "warn",
        "Node present but " + ", ".join(missing),
        remediation="install Node>=18 and pnpm 10.x (`corepack enable`)",
    )


def _check_webui() -> dict[str, Any]:
    reference_result = _check_webui_reference_model()
    if reference_result is not None:
        return reference_result
    layout_result = _check_installed_webui_layout()
    if layout_result is not None:
        return layout_result
    return _check_webui_node_toolchain()


def _check_geniusbot() -> dict[str, Any]:
    """geniusbot is a PySide6/Qt desktop app — needs a display + Qt system libs."""
    has_display = bool(read_env("DISPLAY") or read_env("WAYLAND_DISPLAY"))
    # Best-effort probe for the Qt platform libs on Linux.
    libgl = None
    if sys.platform.startswith("linux"):
        ldconfig = shutil.which("ldconfig")
        if ldconfig:
            try:
                out = subprocess.run(  # nosec B603 -- resolved ldconfig, fixed flag
                    [ldconfig, "-p"], capture_output=True, text=True, timeout=5
                ).stdout
                libgl = "libGL.so" in out
            except (OSError, subprocess.SubprocessError):
                libgl = None
    if not has_display:
        return _result(
            "geniusbot",
            "fail",
            "no X11/Wayland display ($DISPLAY/$WAYLAND_DISPLAY unset) — geniusbot is a desktop app",
            remediation=(
                "run on a desktop session, or skip geniusbot for headless hosts "
                "(use overstory/agent-terminal-ui instead)"
            ),
        )
    if libgl is False:
        return _result(
            "geniusbot",
            "warn",
            "display present but Qt libs (libGL) not detected",
            remediation="install Qt runtime libs: libGL, libxcb, libxkbcommon, fontconfig",
        )
    return _result("geniusbot", "ok", "display present; Qt desktop deploy viable")


def _check_terminal_ui() -> dict[str, Any]:
    # Thin httpx client — only needs the Python already checked above.
    return _result(
        "agent-terminal-ui", "ok", "thin client (Python only); containerizable"
    )


_COMPONENT_CHECKS: Mapping[str, Callable[[], dict[str, Any]]] = MappingProxyType(
    {
        "overstory": _check_webui,
        "geniusbot": _check_geniusbot,
        "agent-terminal-ui": _check_terminal_ui,
    }
)


def run_preflight(
    profile: str = "tiny",
    components: list[str] | None = None,
) -> dict[str, Any]:
    """Run the host dependency preflight for a profile + optional UI components.

    Args:
        profile: a current deployment profile or validated named environment.
            Kubernetes selects the chart toolchain, not a live cluster probe.
        components: any of ``overstory`` / ``geniusbot`` / ``agent-terminal-ui``.
    """
    components = components or []
    results: list[dict[str, Any]] = [
        _check_python(),
        _check_installer(),
        _check_engine(),
        *_profile_prerequisites(profile),
    ]
    for comp in components:
        fn = _COMPONENT_CHECKS.get(comp)
        if fn is None:
            results.append(
                _result(comp, "skip", f"unknown component {comp!r} (no preflight)")
            )
            continue
        try:
            results.append(fn())
        except Exception as exc:
            logging.getLogger(__name__).debug("fail-closed fallback", exc_info=True)
            results.append(
                _result(comp, "error", f"check raised: {type(exc).__name__}")
            )

    worst = max((_RANK[r["status"]] for r in results), default=0)
    overall = {0: "ready", 1: "warnings", 2: "blocked"}[worst]
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    bad = [r["name"] for r in results if r["status"] in ("warn", "fail", "error")]
    summary = (
        f"Host is ready for profile {profile!r}."
        if overall == "ready"
        else f"{overall}: attend to {bad} before deploying profile {profile!r}."
    )
    return {
        "status": overall,
        "profile": profile,
        "components": components,
        "counts": counts,
        "checks": results,
        "summary": summary,
    }
