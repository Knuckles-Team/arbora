"""Fail-closed production backup and restore-validation commands.

The commands deliberately emit only opaque bundle digests and aggregate counts.
They never print engine endpoints, volume locations, principals, credentials, or
the contents of a restored graph.  Runtime locations and authority arrive through
the pod environment/volume mounts and are not written into evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import secrets
import shutil
import socket
import subprocess  # nosec B404 -- fixed-argv backup/restore binaries
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, redirect_stdout
from operator import attrgetter
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol

from filelock import FileLock

from arbora.access.action_policy import ActionPolicies
from arbora.core.environment import inherited_environment, read_env
from arbora.core.settings import ArboraConfig as AgentConfig
from arbora.core.settings import RuntimeConfig, platform_config_file
from arbora.deployment.doctor_support import PROBE_FAULTS

if TYPE_CHECKING:
    from arbora.fleet.release_record import ReleaseRecorder


class OneShotHost(Protocol):
    """The host composition a one-shot operation runs under (ARBORA-HOST-R038.2).

    ``open`` yields the verified process ``(session, engine)`` for the span of one operation;
    the process that runs the command owns both, so this unit never imports the host.
    ``renewer`` hands back the drive that renews the process credential once (ARBORA-FLEET-R041.20.1);
    the host owns the composition the drive needs. ``action_policies`` are the command's own
    policy gates over that ``engine``; a held action waits in the inbox the served host reads.
    """

    def open(self) -> AbstractContextManager[tuple[Any, Any]]: ...

    def renewer(self, session: Any) -> Callable[[], Any]: ...

    def action_policies(self, session: Any, engine: Any) -> ActionPolicies: ...


class ProductionOperationError(RuntimeError):
    """A production operation could not satisfy its safety contract."""


def deliver_registry_manifest(source: Path, target_dir: Path) -> dict[str, Any]:
    """Deliver ``workspace.yml`` to the deployed configuration and prove it readable.

    ARBORA-DEPLOY-R021: the manifest is delivered on every deploy, on its own,
    from the operator's canonical copy. The delivered file's SHA-256 must equal
    the source's, and the registry must parse with a ``connectors`` group;
    otherwise the step fails naming the cause.
    """
    from arbora.fleet.coverage import FleetCoverageError, registered_connectors

    if not source.is_file():
        raise ProductionOperationError("REGISTRY_SOURCE_MISSING: no source manifest")
    body = source.read_bytes()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / "workspace.yml"
    staging = target_dir / ".workspace.yml.delivering"
    staging.write_bytes(body)
    staging.replace(target)
    expected = hashlib.sha256(body).hexdigest()
    if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
        raise ProductionOperationError(
            "REGISTRY_DIGEST_MISMATCH: the delivered manifest differs from the source"
        )
    try:
        connectors = registered_connectors(target)
    except FleetCoverageError as exc:
        raise ProductionOperationError(f"registry_unreadable: {exc}") from exc
    return {
        "operation": "deliver-registry-manifest",
        "ok": True,
        "sha256": expected,
        "connectors": len(connectors),
    }


def _required_env(name: str) -> str:
    value = str(read_env(name, "") or "").strip()
    if not value:
        raise ProductionOperationError(f"required runtime setting {name} is absent")
    return value


def _verified_context() -> dict[str, Any]:
    """Build the engine v2 context from workload-identity-projected settings."""
    return {
        "principal": _required_env("ARBORA_BACKUP_PRINCIPAL"),
        "tenant": _required_env("ARBORA_BACKUP_TENANT"),
        "audience": _required_env("AUTH_JWT_AUDIENCE"),
        "agent_id": _required_env("ARBORA_BACKUP_PRINCIPAL"),
        "roles": ["backup-operator"],
        "scopes": ["kg:admin"],
        "delegation": [],
        "policy_version": _required_env("KG_POLICY_VERSION"),
    }


def _transport_for_endpoint(endpoint: str) -> dict[str, Any]:
    scheme, separator, address = endpoint.partition("://")
    transports: dict[str, dict[str, Any]] = {
        "tcp": {"tcp_addr": address, "tls": False},
        "tls": {"tcp_addr": address, "tls": True},
        "unix": {"socket_path": address},
    }
    try:
        transport = transports[scheme]
    except KeyError as exc:
        raise ProductionOperationError(
            "the configured coordinator transport is invalid"
        ) from exc
    if not separator or not address:
        raise ProductionOperationError(
            "the configured coordinator transport is invalid"
        )
    return transport


def _coordinator_transport() -> dict[str, Any]:
    """Resolve one coordinator into the public EG client's transport fields."""
    config = AgentConfig()
    endpoints = config.graph_service_endpoints or []
    if len(endpoints) != 1:
        raise ProductionOperationError(
            "production operations require exactly one GRAPH_SERVICE_ENDPOINTS coordinator"
        )
    return _transport_for_endpoint(str(endpoints[0]).strip())


def _inside(root: Path, candidate: Path) -> Path:
    root = root.resolve()
    candidate = candidate.resolve()
    if root != candidate and root not in candidate.parents:
        raise ProductionOperationError("operation target escapes its mounted root")
    return candidate


def _tree_digest(root: Path) -> tuple[str, int, int]:
    digest = hashlib.sha256()
    files = 0
    size = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        files += 1
    return "sha256:" + digest.hexdigest(), files, size


def _archive_lock(archive_root: Path, *, timeout_seconds: int = 7500) -> FileLock:
    return FileLock(
        str(archive_root / ".arbora-operations.lock"), timeout=timeout_seconds
    )


def _retention_count() -> int:
    value = int(read_env("ARBORA_BACKUP_RETENTION_COUNT"))
    if not 2 <= value <= 1440:
        raise ProductionOperationError(
            "ARBORA_BACKUP_RETENTION_COUNT must be inside 2..1440"
        )
    return value


def _prune_bundles(archive_root: Path, *, keep: int) -> int:
    """Bound mounted full bundles; object-store versioning owns long retention."""
    candidates = _complete_bundle_candidates(archive_root)
    removed = _remove_bundles(candidates[keep:], archive_root)
    cutoff = time.time() - 86400
    return removed + _remove_bundles(
        _incomplete_bundle_candidates(archive_root, cutoff=cutoff), archive_root
    )


def _complete_bundle_candidates(archive_root: Path) -> list[Path]:
    return sorted(
        (
            path
            for path in archive_root.iterdir()
            if path.is_dir()
            and not path.is_symlink()
            and path.name.startswith("bundle-")
            and (path / "MANIFEST.json").is_file()
        ),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )


def _incomplete_bundle_candidates(archive_root: Path, *, cutoff: float) -> list[Path]:
    return [
        candidate
        for candidate in archive_root.iterdir()
        if (
            candidate.is_dir()
            and not candidate.is_symlink()
            and candidate.name.startswith("bundle-")
            and not (candidate / "MANIFEST.json").exists()
            and candidate.stat().st_mtime < cutoff
        )
    ]


def _remove_bundles(candidates: list[Path], archive_root: Path) -> int:
    for candidate in candidates:
        shutil.rmtree(_inside(archive_root, candidate))
    return len(candidates)


def _recovery_manifest(bundle: Path) -> dict[str, int]:
    """Require the portable coordinator-aware backup format and aggregate proofs."""
    manifest_path = bundle / "MANIFEST.json"
    coordinator_path = bundle / "admin-mutations.redb"
    if not manifest_path.is_file() or not coordinator_path.is_file():
        raise ProductionOperationError("backup omits portable recovery state")
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
        admin = value["admin_mutations"]
        counts = {
            "admin_batches": int(admin["batches"]),
            "prepared_parents": int(admin["prepared"]),
            "encrypted_recovery_plans": int(admin["encrypted_private_payloads"]),
            "xshard_prepares": int(value["xshard_prepares"]),
            "xshard_decisions": int(value["xshard_decisions"]),
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ProductionOperationError("backup recovery manifest is malformed") from exc
    if int(value.get("format_version", 0)) != 3 or any(
        count < 0 for count in counts.values()
    ):
        raise ProductionOperationError("backup recovery manifest is not supported")
    if counts["prepared_parents"] < counts["encrypted_recovery_plans"]:
        raise ProductionOperationError(
            "encrypted recovery plans have no prepared parents"
        )
    return counts


async def _backup(archive_root: Path) -> dict[str, Any]:
    from medulla import MedullaClient

    archive_root.mkdir(parents=True, exist_ok=True)
    archive_root = archive_root.resolve()
    bundle = _inside(
        archive_root,
        archive_root / f"bundle-{int(time.time())}-{secrets.token_hex(6)}",
    )
    transport = _coordinator_transport()
    client = await MedullaClient.connect(
        auth_secret=_required_env("GRAPH_SERVICE_AUTH_SECRET"),
        verified_context=_verified_context(),
        **transport,
    )
    try:
        try:
            await client.admin.backup(str(bundle), label="scheduled")
        except Exception:
            # Boundary-change retries deliberately leave no MANIFEST. Remove that
            # unpublished full copy immediately so a busy cell cannot accumulate
            # a day of failed, multi-hundred-GiB attempts. A manifest-bearing
            # bundle is retained because this may only be an acknowledgement loss.
            with _archive_lock(archive_root):
                if (
                    bundle.is_dir()
                    and not bundle.is_symlink()
                    and not (bundle / "MANIFEST.json").is_file()
                ):
                    shutil.rmtree(_inside(archive_root, bundle))
            raise
    finally:
        await client.close()
    try:
        recovery = _recovery_manifest(bundle)
        bundle_digest, file_count, byte_count = _tree_digest(bundle)
    except Exception:
        with _archive_lock(archive_root):
            if bundle.is_dir() and not bundle.is_symlink():
                shutil.rmtree(_inside(archive_root, bundle))
        raise
    with _archive_lock(archive_root):
        pruned_bundles = _prune_bundles(archive_root, keep=_retention_count())
    return {
        "operation": "backup",
        "ok": True,
        "bundle_digest": bundle_digest,
        "file_count": file_count,
        "byte_count": byte_count,
        "pruned_bundle_count": pruned_bundles,
        **recovery,
    }


def _latest_bundle(archive_root: Path) -> Path:
    candidates = sorted(
        (
            path
            for path in archive_root.iterdir()
            if path.is_dir()
            and not path.is_symlink()
            and (path / "MANIFEST.json").is_file()
        ),
        key=lambda path: path.stat().st_mtime_ns,
        reverse=True,
    )
    if not candidates:
        raise ProductionOperationError("archive contains no complete backup bundle")
    return _inside(archive_root, candidates[0])


def _wait_for_port(
    process: subprocess.Popen[bytes], port: int, timeout_s: float
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ProductionOperationError(
                "restored engine exited before becoming ready"
            )
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.25)
    raise ProductionOperationError("restored engine did not become ready in time")


async def _probe_restored_engine(port: int) -> None:
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        tcp_addr=f"127.0.0.1:{port}",
        auth_secret=_required_env("GRAPH_SERVICE_AUTH_SECRET"),
        verified_context=_verified_context(),
    )
    try:
        health = await client.health()
        if not isinstance(health, dict):
            raise ProductionOperationError(
                "restored engine returned malformed health data"
            )
    finally:
        await client.close()


async def _restore_validate(archive_root: Path, scratch_root: Path) -> dict[str, Any]:
    archive_root = archive_root.resolve()
    scratch_root.mkdir(parents=True, exist_ok=True)
    scratch_root = scratch_root.resolve()
    destination = _inside(
        scratch_root,
        scratch_root / f"restore-{int(time.time())}-{secrets.token_hex(6)}",
    )
    destination.mkdir(mode=0o700)
    restore_bin = str(read_env("MEDULLA_RESTORE_BIN"))
    server_bin = str(read_env("MEDULLA_BIN", "medulla-server"))
    port = int(read_env("RESTORE_VALIDATION_PORT"))
    if not 1024 <= port <= 65535:
        raise ProductionOperationError("RESTORE_VALIDATION_PORT is outside 1024..65535")
    try:
        # Hold the archive lock only while the selected bundle is read. Backup may
        # create a newer bundle concurrently, but its retention pass waits, so the
        # source cannot disappear midway through the offline restore.
        with _archive_lock(archive_root, timeout_seconds=60):
            bundle = _latest_bundle(archive_root)
            restored = subprocess.run(  # nosec B603 -- validated binary and paths
                [
                    restore_bin,
                    "--bundle",
                    str(bundle),
                    "--persist-dir",
                    str(destination),
                ],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=3600,
            )
            if restored.returncode != 0:
                raise ProductionOperationError(
                    "offline restore failed; output_digest="
                    + hashlib.sha256(restored.stdout).hexdigest()
                )
            recovery = _recovery_manifest(bundle)
            if not (destination / "admin-mutations.redb").is_file():
                raise ProductionOperationError(
                    "restore omitted the admin mutation coordinator"
                )
            bundle_digest, file_count, byte_count = _tree_digest(bundle)
        env = inherited_environment()
        process = subprocess.Popen(  # nosec B603 -- validated server and local args
            [
                server_bin,
                "--tcp-addr",
                f"127.0.0.1:{port}",
                "--persist-dir",
                str(destination),
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_port(process, port, timeout_s=120.0)
            await _probe_restored_engine(port)
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        return {
            "operation": "restore_validation",
            "ok": True,
            "bundle_digest": bundle_digest,
            "file_count": file_count,
            "byte_count": byte_count,
            "health_probe": "passed",
            **recovery,
        }
    finally:
        shutil.rmtree(destination, ignore_errors=True)


async def _provision_semantic_content(
    served_url: str, host: OneShotHost
) -> dict[str, Any]:
    """Provision Arbora's semantic packs under its own verified process session.

    The session and engine come from the same bootstrap the served process
    uses, so every EG call carries exactly the authority Arbora serves with.
    """

    from arbora.api.contracts import pack_import_authority
    from arbora.semantic_provisioning import provision_semantic_content

    with host.open() as (session, engine):
        report = await provision_semantic_content(
            engine=engine,
            session=session,
            served_url=served_url,
            # This one-shot process owns its own policy gates.
            action_policies=host.action_policies(session, engine),
            pack_import_authority=pack_import_authority,
        )
    return {"operation": "provision-semantic-content", "ok": True, **report}


def _pass_authority(session: Any, host: OneShotHost) -> Any:
    """The renewing hook a long pass renews its process credential with.

    ARBORA-FLEET-R041.20.1: a pass outliving the credential lease lifetime
    renews the one-shot process's own credential before the next import,
    through the host's refresh drive. A session holding no credential lease
    constructs without the hook and fails closed per connector exactly as
    before.
    """

    from arbora.security.process_authority import LeaseRenewalAuthority

    if getattr(getattr(session, "actor", None), "credential_lease", None) is None:
        return None
    return LeaseRenewalAuthority(session, host.renewer(session))


def _release_recorder(index: str | None, *, sandbox: bool) -> ReleaseRecorder:
    """The recorder over the public index; only a sandbox pass may name another."""
    from arbora.fleet.release_record import PackageIndex, ReleaseRecorder

    if index is None:
        return ReleaseRecorder()
    if not sandbox:
        raise ProductionOperationError("--sandbox-release-index needs --sandbox")
    return ReleaseRecorder(PackageIndex.on_loopback(index))


async def _onboard_fleet(
    served_url: str,
    host: OneShotHost,
    allow_mass_withdrawal: frozenset[str] = frozenset(),
    *,
    sandbox: bool = False,
    sandbox_release_index: str | None = None,
) -> dict[str, Any]:
    """Run one full fleet onboarding pass under Arbora's process session.

    ``allow_mass_withdrawal`` names the servers whose import the operator
    approved to withdraw more than half of the published pack surface.
    ``sandbox`` selects the declared sandbox fleet profile: only its
    connectors are onboarded, and only their failures (or a shared
    infrastructure failure) fail the run (ARBORA-FLEET-R085, R085.1).
    ``sandbox_release_index`` is the loopback index of a release that is not
    published yet; without ``sandbox`` it is refused (ARBORA-DEPLOY-R019.13).
    """

    from arbora.deployment.sandbox_fleet import (
        load_sandbox_profile,
        onboarding_ok,
        select_endpoints,
    )
    from arbora.fleet.declarations import Declarations
    from arbora.fleet.declared_addresses import bind_launch_addresses
    from arbora.fleet.host_composition import compose_definition_admission
    from arbora.fleet.onboarding import FleetOnboarding, onboard_fleet
    from arbora.fleet.onboarding_capture import (
        configured_fleet_endpoints,
        self_served_connectors,
    )
    from arbora.fleet.virtual_catalog import VirtualCatalog

    recorder = _release_recorder(sandbox_release_index, sandbox=sandbox)
    profile = load_sandbox_profile() if sandbox else None
    endpoints = configured_fleet_endpoints(exclude=self_served_connectors())
    if profile is not None:
        endpoints = select_endpoints(endpoints, profile)
    bind_launch_addresses((served_url, *map(attrgetter("url"), endpoints)))
    with host.open() as (session, engine):
        report = await onboard_fleet(
            FleetOnboarding(
                engine=engine,
                session=session,
                # This one-shot process owns its own projection.
                virtual_catalog=VirtualCatalog(),
                declarations=Declarations(),
                action_policies=host.action_policies(session, engine),
                allow_mass_withdrawal=allow_mass_withdrawal,
                release_recorder=recorder,
                # The checks of the running arbora (ARBORA-FLEET-R002.10).
                definition_admission=compose_definition_admission(engine, session),
                authority=_pass_authority(session, host),
            ),
            endpoints,
            served_url=served_url,
        )
    # Failure detail can name endpoints; the CLI prints only each error type.
    return {
        "operation": "onboard-fleet",
        "ok": onboarding_ok(report.failed, profile),
        **report.as_dict(private=True),
    }


async def _check_fleet_coverage(host: OneShotHost) -> dict[str, Any]:
    """Run the fleet coverage gate as an operator command.

    The org registry (``workspace.yml``) and the deployed endpoints
    (``mcp_config.json``) are read locally; admission and the per-server
    admitted tool counts come from the verified EG catalog under the process
    session. The report is the gate's own verdict: it exits non-zero when
    ``ok`` is false (ARBORA-FLEET-R060.3).
    """
    from arbora.api.domain.fleet.catalog_reader import FleetCatalogReader, ReadContext
    from arbora.fleet.coverage import check_fleet_coverage, registered_connectors
    from arbora.fleet.epistemic_adapter import GeneratedFleetCatalogPort
    from arbora.fleet.onboarding_capture import (
        configured_fleet_endpoints,
        self_served_connectors,
    )
    from arbora.security.anonymous import session_context
    from arbora.security.session import use_session

    exclude = self_served_connectors()
    registered = registered_connectors(exclude=exclude)
    endpoints = configured_fleet_endpoints(exclude=exclude)

    with host.open() as (session, engine):
        claims = session_context(session)
        context = ReadContext(
            tenant_id=str(claims["tenant"]),
            principal_id=str(claims["principal"]),
            agent_id=str(claims["agent_id"]),
            audience=str(claims["audience"]),
            policy_version=str(claims["policy_version"]),
        )
        tenant_graph = str(session.graph)
        compute = engine.graph_compute
        reader = FleetCatalogReader(
            GeneratedFleetCatalogPort(
                tenant_client=compute.for_graph(tenant_graph).async_client,
                commons_client=compute.for_graph("__commons__").async_client,
                context=context,
                tenant_graph=tenant_graph,
                bind_graph=lambda graph: use_session(session.with_graph(graph)),
            )
        )
        with use_session(session.with_graph(tenant_graph)):
            snapshot = await reader.read()

    # Every admitted server appears, with zero for one holding no tool item;
    # a server with no admitted component is absent, so the gate reads it as
    # ``not_admitted`` rather than ``zero_tools``.
    tool_counts: dict[str, int] = {}
    for server in snapshot.servers:
        name = server.component.server_name
        if not name:
            continue
        if name not in tool_counts:
            tool_counts[name] = 0
        for provided in server.provides:
            if provided.entry.kind == "tool":
                tool_counts[name] += 1
    report = check_fleet_coverage(
        registered,
        endpoints,
        tool_counts,
        unadmitted=snapshot.unadmitted,
    )
    return {
        "operation": "check_fleet_coverage",
        "ok": report.ok,
        "registered": list(report.registered),
        "covered": list(report.covered),
        "missing": [dict(offender) for offender in report.missing],
        "zero_tools": list(report.zero_tools),
    }


def _server_names(values: list[str]) -> frozenset[str]:
    """Repeatable, comma-separated server names as one set."""
    return frozenset(
        name.strip() for value in values for name in value.split(",") if name.strip()
    )


def _served_url_argument(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument(
        "--served-url",
        default=str(read_env("ARBORA_SERVED_MCP_URL") or ""),
        help=help_text,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arbora-production-ops")
    subparsers = parser.add_subparsers(dest="operation", required=True)
    backup = subparsers.add_parser("backup")
    backup.add_argument("--archive-root", type=Path, required=True)
    restore = subparsers.add_parser("restore-validate")
    restore.add_argument("--archive-root", type=Path, required=True)
    restore.add_argument("--scratch-root", type=Path, required=True)
    _served_url_argument(
        subparsers.add_parser("provision-semantic-content"),
        "MCP URL Arbora serves its content at (registered when absent).",
    )
    onboard = subparsers.add_parser("onboard-fleet")
    _served_url_argument(
        onboard, "MCP URL Arbora serves at; renews its own registrations when set."
    )
    onboard.add_argument(
        "--allow-mass-withdrawal",
        action="append",
        default=[],
        metavar="SERVER",
        help=(
            "Approve this server's pack import even when it withdraws more than"
            " half of the published surface (repeatable, or comma-separated)."
        ),
    )
    onboard.add_argument(
        "--sandbox",
        action="store_true",
        help=(
            "Onboard only the declared sandbox fleet profile; only its failures"
            " fail the run."
        ),
    )
    onboard.add_argument(
        "--sandbox-release-index",
        metavar="URL",
        help=(
            "With --sandbox only: the http loopback package index that serves a"
            " release that is not published yet."
        ),
    )
    _served_url_argument(
        subparsers.add_parser(
            "check-fleet-coverage",
            help=(
                "Verify every registered connector is multiplexed (workspace.yml "
                "versus the deployed MCP config and the admitted catalog)."
            ),
        ),
        "Local MCP URL Arbora serves at; the anonymous-mode startup check reads it.",
    )
    deliver = subparsers.add_parser(
        "deliver-registry-manifest",
        help=(
            "Deliver the canonical workspace.yml to the deployed configuration "
            "and verify its digest and its connectors group."
        ),
    )
    deliver.add_argument("--source", required=True, type=Path)
    return parser


def _provision(args: argparse.Namespace, host: OneShotHost) -> dict[str, Any]:
    if not args.served_url:
        raise ProductionOperationError(
            "--served-url (or ARBORA_SERVED_MCP_URL) is required"
        )
    return asyncio.run(_provision_semantic_content(args.served_url, host))


_OPERATIONS: Mapping[str, Any] = MappingProxyType(
    {
        "backup": lambda args, host: asyncio.run(_backup(args.archive_root)),
        "restore-validate": lambda args, host: asyncio.run(
            _restore_validate(args.archive_root, args.scratch_root)
        ),
        "provision-semantic-content": _provision,
        "onboard-fleet": lambda args, host: asyncio.run(
            _onboard_fleet(
                args.served_url,
                host,
                _server_names(args.allow_mass_withdrawal),
                sandbox=args.sandbox,
                sandbox_release_index=args.sandbox_release_index,
            )
        ),
        "check-fleet-coverage": lambda args, host: asyncio.run(
            _check_fleet_coverage(host)
        ),
        "deliver-registry-manifest": lambda args, host: deliver_registry_manifest(
            args.source, platform_config_file("workspace.yml").parent
        ),
    }
)


def _run(args: argparse.Namespace, host: OneShotHost) -> dict[str, Any]:
    return _OPERATIONS[args.operation](args, host)


def _exit_status(report: dict[str, Any]) -> int:
    """A report that names its own failure exits non-zero."""

    return 0 if report.get("ok", True) else 1


_MESSAGE_LIMIT = 400
_CODE = re.compile(r"^([A-Z][A-Z0-9_]{2,63})\b")
_REDACTIONS = (
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"(?i)://[^/\s:@]+:[^/\s@]+@"), "://[redacted]@"),
    (re.compile(r"(?i)\bsecret://\S+"), "[redacted-reference]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"),
        "[redacted]",
    ),
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_.-]*(?:token|secret|password|passwd|api[_-]?key|"
            r"authorization|credential)[A-Za-z0-9_.-]*)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
        ),
        r"\1\2[redacted]",
    ),
)


def refusal_detail(exc: BaseException) -> dict[str, str]:
    """The type, stable code and bounded message of a refusal, secrets removed.

    The code is the exception's own ``code``, else the upper-case name that
    starts its message. The message is redacted (bearer tokens, URL
    credentials, secret references, credential-named values) and cut to a
    fixed length, so an operator sees why a step was refused without the
    command ever printing a credential (ARBORA-DEPLOY-R019.4).
    """
    text = str(exc)
    code = getattr(exc, "code", None)
    if not isinstance(code, str) or not _CODE.match(code):
        match = _CODE.match(text.strip())
        code = match.group(1) if match else ""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    text = " ".join(text.split())
    if len(text) > _MESSAGE_LIMIT:
        text = text[: _MESSAGE_LIMIT - 1] + "\u2026"
    detail = {"error_type": type(exc).__name__, "error_message": text}
    if code:
        detail["error_code"] = code
    return {**detail, **_rate_limit_detail(exc)}


def _rate_limit_detail(exc: BaseException) -> dict[str, Any]:
    """The PROVISIONING_RATE_LIMITED mapping: the limit, the window and the wait.

    ARBORA-DEPLOY-R019.3: provisioning allows a fixed number of runs per window
    for each target; the refusal names all three numbers.
    """
    from arbora.api.contracts.provisioning import ProvisioningRateLimited

    if not isinstance(exc, ProvisioningRateLimited):
        return {}
    return {
        "limit": exc.limit,
        "window_seconds": int(exc.window_s),
        "retry_after_seconds": int(exc.retry_after_s) + 1,
    }


def main(argv: list[str] | None = None, *, host: OneShotHost) -> int:
    from arbora.core.settings import load_config

    args = _parser().parse_args(argv)
    try:
        # CLI operations run synchronously; diagnostics must not corrupt the report.
        with redirect_stdout(sys.stderr):
            # The same shared config.json the served process reads.
            load_config()
            runtime = RuntimeConfig()
            if runtime.arbora_auth_mode == "none":
                from argparse import Namespace
                from urllib.parse import urlsplit

                from arbora.security.anonymous import validate_startup

                endpoint = urlsplit(getattr(args, "served_url", "") or "")
                if endpoint.scheme != "http" or endpoint.username or endpoint.password:
                    raise ValueError(
                        "Anonymous provisioning requires a local HTTP served URL"
                    )
                validate_startup(
                    Namespace(host=endpoint.hostname, auth_type="none"), runtime
                )
            report = _run(args, host)
    except PROBE_FAULTS as exc:  # CLI returns one privacy-safe failure
        detail = refusal_detail(exc)
        if "error_code" not in detail:
            # A refusal shows its code and message (ARBORA-DEPLOY-R019.4); an
            # internal failure without a stable code stays private in the
            # report, keeping only its type and digest (ARBORA-FLEET-R027.9).
            detail = {k: v for k, v in detail.items() if k != "error_message"}
        report = {
            "operation": args.operation,
            "ok": False,
            **detail,
            "error_digest": "sha256:"
            + hashlib.sha256(str(exc).encode("utf-8")).hexdigest(),
        }
        print(json.dumps(report, sort_keys=True))
        return 1
    print(json.dumps(report, sort_keys=True))
    return _exit_status(report)
