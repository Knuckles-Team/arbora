"""Onboard the configured fleet MCP servers into medulla's catalog.

The fleet catalog joins live ``RegisterServer`` rows with current
``mcp_server`` components. A registration alone admits nothing. Onboarding
therefore does three things for every streamable-HTTP server in the MCP
config:

1. register the server, and renew any lease that lapses soon;
2. capture its served tools, prompts, skills and pack resources as a
   ConnectorPack through the connector SDK;
3. attest that catalog with EG and import the pack under EG's binding;
4. register its access contracts as held virtual mappings; an admitted,
   read-only contract may then ask EG's owner-scoped approval operation for a
   receipt before the local projection becomes selectable.

Arbora observes each child catalog over MCP, as the multiplexer does.
EG issues the binding through ``attest_self_served_catalog``; Arbora must be
the bound importer of each fleet connector. One server's failure never stops
the others. A pass is idempotent, so the boot thread and the operator command
share it.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

from arbora.access.action_policy import ActionPolicies
from arbora.access.shipped_publications import proven_import
from arbora.core.settings import RuntimeConfig
from arbora.fleet.declarations import (
    Declarations,
)
from arbora.fleet.onboarding_capture import (
    FleetEndpoint,
    _child_auth,
    _remember_declaration,
    capture_server_pack,
    open_release_session,
    self_served_connectors,
)
from arbora.fleet.surfaces import pack_surface_report
from arbora.security.anonymous import session_context
from arbora.semantic_content import read_pack_status

if TYPE_CHECKING:
    from arbora.fleet.release_record import SourceCommit

logger = logging.getLogger(__name__)

#: Renew a registration whose lease lapses within this window.
RENEW_MARGIN_MS = 6 * 3600 * 1000

TriggerReason = Literal[
    "registered", "config_pass", "release_changed", "list_changed", "handshake"
]


class ProjectionFailed(RuntimeError):
    """A pack import committed and its projection did not apply (R041.19)."""

    def __init__(self, connector: str, code: str) -> None:
        super().__init__(f"{connector}: imported_projection_failed: {code}")
        self.connector = connector
        self.code = code


def _run_time_failure(connector: str, code: str) -> ProjectionFailed | None:
    """The failed projection, unless the deployment names the server: then a note."""
    from arbora.fleet.configured_fleet import is_configured

    return None if is_configured(connector) else ProjectionFailed(connector, code)


@dataclass(frozen=True, slots=True)
class OnboardingTrigger:
    """Why one onboarding pass runs for one connector (ARBORA-FLEET-R041)."""

    connector: str
    reason: TriggerReason
    release_digest: str = ""


@dataclass(frozen=True, slots=True)
class PackSurfaceCounts:
    """What one onboarding pass found a connector serving (ARBORA-FLEET-R041.1).

    Built from the existing ``pack_surface_report`` and the pass's connect
    contract; ``contract_state`` is ``imported``, ``contract_rejected``,
    ``imported_projection_failed`` or ``onboarding_failed``.
    """

    tools: int = 0
    prompts: int = 0
    skills: int = 0
    resources: int = 0
    ontologies: int = 0
    contracts: int = 0
    contract_state: str = "imported"

    @classmethod
    def build(
        cls, report: Mapping[str, Any], contract: Mapping[str, Any] | None = None
    ) -> PackSurfaceCounts:
        served = report.get("surfaces", {})

        def count(name: str) -> int:
            return int(served.get(name, {}).get("count", 0))

        contract = contract or {}
        contracts = (
            (1 if contract.get("manifest_digest") else 0)
            + len(contract.get("ontology_digests") or ())
            + (1 if contract.get("seed_digest") else 0)
        )
        return cls(
            tools=count("tools"),
            prompts=count("prompts"),
            skills=count("skills"),
            resources=count("resources"),
            ontologies=count("ontology"),
            contracts=contracts,
            contract_state=str(contract.get("outcome", "imported")),
        )


@dataclass(slots=True)
class OnboardingReport:
    """What one onboarding pass did, per server name."""

    renewed: list[str] = field(default_factory=list)
    onboarded: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    #: Per-connector surface counts and ``surface_gap`` entries (R040).
    surfaces: dict[str, dict[str, Any]] = field(default_factory=dict)

    def as_dict(self, *, private: bool = False) -> dict[str, Any]:
        """Render the report; ``private`` keeps only each failure's error type."""

        failed = {
            name: detail.partition(":")[0] if private else detail
            for name, detail in sorted(self.failed.items())
        }
        return {
            "renewed": sorted(self.renewed),
            "onboarded": sorted(self.onboarded),
            "failed": failed,
            "surfaces": {name: self.surfaces[name] for name in sorted(self.surfaces)},
        }


def _unproven(refusal: Any) -> dict[str, Any]:
    """The status note of a missing proof; serving another package stays a refusal."""
    from arbora.fleet.server_class import ServerClassConflict

    if isinstance(refusal, ServerClassConflict):
        raise refusal
    return {"state": "unproven", "code": refusal.code, "verified": False}


def _announce(endpoint: FleetEndpoint, trigger: OnboardingTrigger | None) -> None:
    if trigger is not None:
        logger.info("%s: onboarding pass (%s)", endpoint.name, trigger.reason)


@dataclass(frozen=True, slots=True)
class FleetOnboarding:
    """The EG authority one pass runs under."""

    engine: Any
    session: Any
    #: The fleet's captured ``connector://resources`` declarations.
    declarations: Declarations
    #: The host's policy gates; the pack import is gated through them.
    action_policies: ActionPolicies
    #: Replaces :func:`capture_server_pack`, for example in tests.
    capture: Any = None
    #: The virtual catalog that access contracts register into.
    virtual_catalog: Any = None
    #: Servers whose next import the operator approved to withdraw more than
    #: half of the published surface (a move to one tool per operation).
    allow_mass_withdrawal: frozenset[str] = frozenset()
    #: The last captured surface report per connector, read by the pass.
    surfaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: The ``(content digest,)`` last onboarded per connector.
    seen: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: The last captured connect contract per connector (ARBORA-FLEET-R036).
    contracts: dict[str, Any] = field(default_factory=dict)
    #: The verified graph authority a long pass renews between imports
    #: (ARBORA-FLEET-R041.20): ``near_expiry()`` and ``async renew()``.
    authority: Any = None
    #: The handshake pass record per connector (state, attempts, last error).
    handshake: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Local policy decisions and native EG receipts, keyed by connector.
    source_decisions: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    source_receipts: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    #: Admits versioned definitions before the pack import (ARBORA-FLEET-R002.5);
    #: ``None`` leaves definitions unversioned, as before the engine port is wired.
    definition_admission: Any = None
    #: The host's configuration view (the service credential is read through it).
    config: RuntimeConfig = field(default_factory=RuntimeConfig)
    #: Records each onboarded connector version's release from the package index
    #: (ARBORA-HOST-R037); ``None`` records nothing.
    release_recorder: Any = None
    #: Replaces :func:`open_release_session`, for example in tests.
    release_session: Any = None
    #: Seconds since the epoch; replaced in tests.
    clock: Callable[[], float] = time.time

    @property
    def tenant_client(self) -> Any:
        return self.engine.graph_compute.for_graph(str(self.session.graph)).async_client

    @property
    def commons_client(self) -> Any:
        from arbora.semantic_provisioning import COMMONS_GRAPH

        return self.engine.graph_compute.for_graph(COMMONS_GRAPH).async_client

    async def renew(
        self, endpoints: Mapping[str, str], *, now_ms: int | None = None
    ) -> tuple[str, ...]:
        """Register every endpoint whose lease is absent or lapses soon."""

        from arbora.semantic_provisioning import (
            COMMONS_GRAPH,
            bind_session_graph,
            ensure_server_registrations,
        )

        with bind_session_graph(COMMONS_GRAPH):
            return await ensure_server_registrations(
                self.commons_client,
                endpoints,
                renew_margin_ms=RENEW_MARGIN_MS,
                now_ms=now_ms,
            )

    async def _send_release(self, request: dict[str, Any]) -> Any:
        """Send one ``RecordRelease`` as the process authority, in the connector's graph."""
        from medulla import EngineResponseError
        from medulla.generated import send_by_id

        from arbora.api.ops.engine_calls import refusal_code
        from arbora.fleet.release_record import ReleaseRecordRefused
        from arbora.semantic_provisioning import bind_session_graph

        graph = str(self.session.graph)
        with bind_session_graph(graph):
            try:
                return await send_by_id(
                    self.tenant_client, "RecordRelease", {"release": request}, graph
                )
            except EngineResponseError as exc:
                raise ReleaseRecordRefused(refusal_code(exc.code, exc.detail)) from exc

    async def _index_source_commit(self, source: SourceCommit) -> None:
        """Index the source commit one wheel names, before ``RecordRelease`` names it.

        ARBORA-HOST-R037.1: the engine refuses a release whose ``changeset_head``
        it has not indexed, so the commit the wheel's METADATA names is indexed
        first through the real engine — ``IndexRepository`` with a commits-only
        scope, no files — under this host's own session, in the connector's
        graph. An engine refusal is a recorded failure (``ReleaseRecordRefused``
        with the engine's code), never a raised one.
        """
        import msgpack
        from medulla import EngineResponseError
        from medulla.generated import send_by_id
        from medulla.generated.index_repository import IndexCommit, IndexRepositoryScope

        from arbora.api.ops.engine_calls import refusal_code
        from arbora.fleet.release_record import ReleaseRecordRefused
        from arbora.semantic_provisioning import bind_session_graph

        commit = IndexCommit(
            author=source.repository,
            changes=[],
            digest=source.digest,
            parents=[],
            timestamp_ms=source.timestamp_ms,
        )
        scope = IndexRepositoryScope(
            repository_id=source.repository, refs=[], commits=[commit]
        )
        graph = str(self.session.graph)
        with bind_session_graph(graph):
            try:
                await send_by_id(
                    self.tenant_client,
                    "IndexRepository",
                    {
                        "files_msgpack": msgpack.packb([], use_bin_type=True),
                        "scope": scope.model_dump(mode="json"),
                    },
                    graph,
                )
            except EngineResponseError as exc:
                raise ReleaseRecordRefused(refusal_code(exc.code, exc.detail)) from exc

    def release_gate(self) -> Any:
        """The gate every connector this host launches or attaches passes.

        It records the release a connector serves, then verifies the installed
        content digest against the recorded pin (ARBORA-HOST-R037.3). ``None``
        when this host composes no recorder: the gate then refuses.
        """
        from scion_sdk.runner.release_pins import MedullaReleasePins

        from arbora.fleet.release_gate import ReleaseGate

        if self.release_recorder is None:
            return None
        return ReleaseGate(
            recorder=self.release_recorder,
            send=self._send_release,
            source_index=self._index_source_commit,
            pins=MedullaReleasePins(self.tenant_client, str(self.session.graph)),
        )

    async def _verified_release(
        self, endpoint: FleetEndpoint, *, auth: Any
    ) -> dict[str, Any]:
        """Record, then verify, the release the connector serves, before its pack is read.

        A refusal raises ``ReleaseVerificationError`` with its typed code and the
        pass stops: no pack is captured or imported. A release that cannot be
        recorded stays unrecorded and is refused with ``RELEASE_PIN_MISSING``;
        the next pass tries again.
        """
        from arbora.fleet.release_gate import admit_release
        from arbora.fleet.release_proof import keep_proof, read_evidence

        opener = self.release_session or open_release_session
        async with opener(endpoint, auth=auth) as session:
            evidence = await read_evidence(endpoint.name, session)
            report = dict(
                await admit_release(session, endpoint.name, gate=self.release_gate())
            )
        keep_proof(endpoint.name, evidence)
        return report

    async def _admit_release(
        self, endpoint: FleetEndpoint, *, auth: Any
    ) -> dict[str, Any]:
        """What the release check says; a fault stops only a server added at run time.

        A server that the deployment names stays served, and the reason is a note in the
        status (ARBORA-FLEET-R101.30). Serving another package stays a refusal.
        """
        from scion_sdk.runner.errors import ReleaseVerificationError

        from arbora.fleet.configured_fleet import is_configured
        from arbora.fleet.release_proof import release_refused

        tolerated = {True: (ReleaseVerificationError,), False: ()}
        try:
            return await self._verified_release(endpoint, auth=auth)
        except tolerated[is_configured(endpoint.name)] as refusal:
            await release_refused(endpoint.name, refusal.code)
            return _unproven(refusal)

    def _record_contract(self, connector: str, pack: Any) -> None:
        """Digest the captured pack and report which resource keys moved.

        The engine decides what to replace and answers ``unchanged`` for equal
        digests; this keeps no second diff authority (ARBORA-FLEET-R036.2).
        """
        from arbora.fleet.connect_contract import contract_delta, contract_from_pack

        current = contract_from_pack(
            connector, pack, observed_at_ms=int(time.time() * 1000)
        )
        changed = contract_delta(self.contracts.get(connector), current)
        self.contracts[connector] = current
        self.surfaces[connector]["contract"] = {
            **current.as_dict(),
            "changed": sorted(changed),
        }

    def _check_contract(self, connector: str, pack: Any) -> None:
        """Refuse an oversized resource before any engine call (R036.4)."""
        from arbora.fleet.connect_contract import ContractRefused, check_resource_sizes

        contract = self.surfaces[connector]["contract"]
        contract["seed"] = "present" if contract.get("seed_digest") else "seed_absent"
        try:
            check_resource_sizes(pack)
        except ContractRefused as exc:
            contract["outcome"] = "contract_rejected"
            contract["reason"] = exc.code
            raise

    async def _admit_definitions(
        self, endpoint: FleetEndpoint, pack: Any
    ) -> tuple[Any, ...]:
        """Admit the pack's versioned definitions before any import (R002.5)."""
        if self.definition_admission is None:
            return ()
        with onboarding_step("DefinitionAdmission"):
            return await self.definition_admission.admit(
                str(self.session.tenant),
                endpoint.name,
                pack,
                release=self._release_version(endpoint.name),
            )

    def _release_version(self, connector: str) -> str:
        """The version of the release this pass verified, empty when it names none."""
        release = self.surfaces.get(connector, {}).get("release") or {}
        return str(release.get("version") or "")

    async def _record_definitions(self, receipts: tuple[Any, ...]) -> None:
        """Write the admission receipts after the import (R002.7)."""
        if self.definition_admission is None:
            return
        with onboarding_step("DefinitionReceipt"):
            await self.definition_admission.record(str(self.session.tenant), receipts)

    async def _import_pack(self, endpoint: FleetEndpoint, pack: Any) -> None:
        """Import one pack; an engine contract refusal marks the connector."""
        from arbora.api.contracts import pack_import_authority
        from arbora.fleet.connect_contract import contract_rejection_code
        from arbora.semantic_provisioning import import_attested_pack

        try:
            result = await import_attested_pack(
                self.engine,
                self.session,
                client=self.tenant_client,
                commons=self.commons_client,
                pack=pack,
                action_policies=self.action_policies,
                pack_import_authority=pack_import_authority,
                allow_mass_withdrawal=endpoint.name in self.allow_mass_withdrawal,
            )
        except Exception as exc:
            code = contract_rejection_code(exc)
            if code is not None:
                contract = self.surfaces[endpoint.name]["contract"]
                contract["outcome"] = "contract_rejected"
                contract["reason"] = code
            raise
        self._record_import_receipt(endpoint.name, result)
        self._remember_deployed(
            endpoint.name,
            pack,
            getattr(result, "binding_revision", None),
            str(getattr(result, "pack_digest", "")),
        )

    def _remember_deployed(
        self, connector: str, pack: Any, revision: Any, digest: str
    ) -> None:
        """Keep what is deployed for the conformance check (ARBORA-OPS-R067.10)."""
        from arbora.api.domain.fleet.conformance import (
            DeployedPack,
            live_tool_fingerprints,
        )

        if revision is None or not digest:
            return
        self.declarations.remember_deployed(
            connector,
            DeployedPack(
                revision=int(revision),
                pack_digest=digest,
                tool_fingerprints=live_tool_fingerprints(pack.archive.entries),
            ),
        )

    def _record_import_receipt(self, connector: str, result: Any) -> None:
        """Record the import answer and the engine's seed digest on the contract surface."""
        from arbora.semantic_provisioning import seed_content_digest

        contract = self.surfaces[connector]["contract"]
        contract["import_receipt"] = {
            "result": str(getattr(result, "result", "")),
            "pack_digest": str(getattr(result, "pack_digest", "")),
            "binding_revision": getattr(result, "binding_revision", None),
        }
        engine_seed = seed_content_digest(result)
        if engine_seed:
            contract["seed_content_digest"] = engine_seed

    def _tenant(self) -> str:
        from arbora.semantic_provisioning import session_context

        return str(session_context(self.session)["tenant"])

    async def projection_state(self, connector: str) -> tuple[str, str]:
        """The engine pack status read: the projection state and its stable code."""
        from medulla.generated.connector_pack import ConnectorPackStatusRequest

        status = await read_pack_status(
            self.tenant_client,
            ConnectorPackStatusRequest(connector=connector, tenant_id=self._tenant()),
            str(self.session.graph),
        )
        projection = status.projection
        return (
            str(getattr(projection, "projection", "none")),
            str(getattr(projection, "code", "") or ""),
        )

    async def reproject(self, connector: str) -> None:
        from arbora.semantic_provisioning import reproject_connector

        await reproject_connector(
            self.tenant_client,
            tenant_id=self._tenant(),
            graph=str(self.session.graph),
            connector=connector,
        )

    async def _check_projection(self, connector: str) -> ProjectionFailed | None:
        """A committed import whose projection failed is reported with its cause.

        ARBORA-FLEET-R041.19: the pass reads the pack status, requests the
        served reproject once, and if the projection still failed marks the
        connector ``imported_projection_failed`` with the engine's stable code
        and the graph name, never a bare refusal. The caller finishes the pass, so the
        tools stay served. The answer is the failure of a server that somebody added
        at run time; for a server that the deployment names the note is all.
        """
        state, code = await self.projection_state(connector)
        if state != "failed":
            return None
        await self.reproject(connector)
        state, code2 = await self.projection_state(connector)
        if state == "applied":
            return None
        report = self.surfaces[connector]
        report["onboarding_state"] = "imported_projection_failed"
        report["projection"] = {
            "connector": connector,
            "code": code2 or code or "PROJECTION_FAILED",
            "graph_name": str(self.session.graph),
        }
        return _run_time_failure(connector, report["projection"]["code"])

    async def ensure_authority(self) -> None:
        """Renew the graph authority before the next import when it nears expiry."""
        authority = self.authority
        if authority is not None and authority.near_expiry():
            await authority.renew()

    async def onboard_renewing(self, endpoint: FleetEndpoint, *, auth: Any) -> bool:
        """Onboard one connector, renewing a lapsing graph authority first.

        An authority that lapses mid-import is renewed and the pass retried
        once; a connector that still fails is ``onboarding_failed`` with the
        cause ``authority_expired`` (ARBORA-FLEET-R041.20).
        """
        await self.ensure_authority()
        try:
            return await self.onboard(endpoint, auth=auth)
        except Exception:
            cause = self.surfaces.get(endpoint.name, {}).get("cause")
            if cause != "authority_expired" or self.authority is None:
                raise
        await self.authority.renew()
        return await self.onboard(endpoint, auth=auth)

    async def onboard(
        self,
        endpoint: FleetEndpoint,
        *,
        auth: Any,
        trigger: OnboardingTrigger | None = None,
    ) -> bool:
        """One onboarding pass; a failure marks only this connector (R041.4).

        A failed pass records ``onboarding_failed`` (or ``contract_rejected``
        for an engine contract refusal, or ``release_refused`` for a release the
        gate refused) with a typed cause and re-raises, so
        the pass loop reports it and goes on to the next connector.
        """
        try:
            return await self._onboard_pass(endpoint, auth=auth, trigger=trigger)
        except Exception as exc:
            self._mark_failed(endpoint.name, exc)
            raise

    def _mark_failed(self, connector: str, error: Exception) -> None:
        report = self.surfaces.setdefault(connector, {})
        state, cause = _failure_state(report, error)
        report["onboarding_state"] = state
        report["cause"] = cause
        report["counts"] = asdict(PackSurfaceCounts.build(report, {"outcome": state}))

    def _pack_waits(self, endpoint: FleetEndpoint, release: Mapping[str, Any]) -> bool:
        """Note an unproven release; every pass tries it again.

        The tools are served. The pack is not imported, because it decides scopes,
        identity and effects (ARBORA-FLEET-R101.27).
        """
        self.surfaces[endpoint.name] = {
            "release": release,
            "onboarding_state": "release_unproven",
        }
        return False

    async def _onboard_pass(
        self,
        endpoint: FleetEndpoint,
        *,
        auth: Any,
        trigger: OnboardingTrigger | None = None,
    ) -> bool:
        """Capture one server's catalog; attest and import only when it changed.

        Returns whether EG's catalog actually changed. A server already
        admitted with an unchanged pack is never re-attested: re-attesting
        unchanged content reuses attest's digest-derived idempotency key
        under a freshly randomized request (``request_id``, ``attempt_nonce``,
        ``created_at_ms``), which EG refuses as ``IDEMPOTENCY_CONFLICT``
        (ARBORA-FLEET-R027). Instead it renews the server's own
        registration lease (the same margin-gated call ``_renew_all`` makes
        for every endpoint, so this is a real but usually-idempotent renewal
        opportunity, not a bare skip) and the caller treats it as renewed
        rather than re-onboarded.
        """

        _announce(endpoint, trigger)
        release = await self._admit_release(endpoint, auth=auth)
        if not release["verified"]:
            return self._pack_waits(endpoint, release)
        capture = self.capture or capture_server_pack
        with onboarding_step("capture"):
            pack = await capture(endpoint, auth=auth)
        self.surfaces[endpoint.name] = pack_surface_report(pack)
        self.surfaces[endpoint.name]["release"] = release
        self._record_contract(endpoint.name, pack)
        self._check_contract(endpoint.name, pack)
        if trigger is not None:
            self.surfaces[endpoint.name]["trigger"] = {
                "reason": trigger.reason,
                "release_digest": trigger.release_digest,
            }
        receipts = await self._admit_definitions(endpoint, pack)
        with onboarding_step("ConnectorPackStatus"):
            changed = not await self.pack_unchanged(endpoint, pack)
        failure: ProjectionFailed | None = None
        if changed:
            with onboarding_step("ConnectorPackImport"), proven_import(endpoint.name):
                await self._import_pack(endpoint, pack)
            await self._record_definitions(receipts)
            failure = await self._check_projection(endpoint.name)
        else:
            with onboarding_step("renew"):
                await self.renew({endpoint.name: endpoint.url})
            with onboarding_step("receipt"):
                await self.renew_stale_receipt(pack)
        # The declaration binds only after the engine admitted this release
        # (ARBORA-FLEET-R123): a refused release leaves the last good one.
        _remember_declaration(self.declarations, endpoint.name, pack)
        # Keep the hook-compatible ``None`` return accepted for lightweight
        # callers that override the pre-approval registration step.
        with onboarding_step("contracts"):
            decisions = self.register_contracts(endpoint, pack) or ()
            await self.approve_contracts(endpoint, pack, decisions)
        await self.write_catalog(endpoint, pack)
        self._finish_report(endpoint.name, failure)
        return changed

    def _finish_report(self, connector: str, failure: ProjectionFailed | None) -> None:
        """Close the report of a pass, or raise what fails a run-time server."""
        if failure is not None:
            raise failure
        report = self.surfaces[connector]
        # A failed projection of a configured server stays readable as its note.
        report.setdefault("onboarding_state", "onboarded")
        report["counts"] = asdict(
            PackSurfaceCounts.build(report, report.get("contract", {}))
        )

    async def write_catalog(self, endpoint: FleetEndpoint, pack: Any) -> None:
        """Write the pack's agent-library catalog nodes (ARBORA-FLEET-R041.17).

        Runs on every pass, imported or renewed: ``AddTriples`` of the same
        set is idempotent, and a store that predates the catalog gains it on
        the next pass. The surface report names what the catalog cannot hold. A
        failed write fails this connector: it is not onboarded, and its report
        keeps the engine's code (ARBORA-FLEET-R041.17.2).
        """

        from arbora.fleet.catalog_graph import catalog_gaps, write_catalog
        from arbora.semantic_provisioning import (
            bind_session_graph,
            catalog_content_digest,
        )

        report = self.surfaces.setdefault(endpoint.name, {})
        try:
            report.update(catalog_gaps(pack))
            graph = str(self.session.graph)
            with onboarding_step(CATALOG_STEP), bind_session_graph(graph):
                count = await write_catalog(
                    self.tenant_client,
                    graph,
                    endpoint.name,
                    pack,
                    tenant=self._tenant(),
                    importer=str(getattr(self.session.actor, "actor_id", "")),
                    version=catalog_content_digest(pack),
                )
        except Exception as exc:
            report["catalog_error"] = _failure(exc)
            raise
        report["catalog_triples"] = count

    async def handshake_pass(
        self,
        endpoint: FleetEndpoint,
        *,
        auth: Any,
        trigger: OnboardingTrigger,
        server_version: str,
    ) -> str:
        """Run one handshake-triggered pass; return ``onboarded`` or ``renewed``.

        A reconnect that shows the same content digest of the served lists and
        resources as the last onboarded pack captures nothing and only renews
        the lease (ARBORA-FLEET-R041.8). The ``serverInfo`` version is
        recorded, never compared. Any other handshake goes through the one
        :meth:`onboard`, which still compares with the pack EG holds.
        """

        key = (trigger.release_digest,)
        # An import needs a live registration: renew first (margin-gated).
        await self.renew({endpoint.name: endpoint.url})
        if self.seen.get(endpoint.name) == key:
            return "renewed"
        changed = await self.onboard(endpoint, auth=auth, trigger=trigger)
        self.seen[endpoint.name] = key
        return "onboarded" if changed else "renewed"

    async def renew_stale_receipt(self, pack: Any) -> bool:
        """Ask EG for a fresh reconciliation receipt when the last one has aged out.

        A restart with an unchanged catalog imports nothing, so no receipt is
        issued and the last one only ages. Past the freshness bound the publication
        gate (``ARBORA-MCP-RESOURCES-R003.2``) refuses it, as it must for a catalog
        that was withdrawn. EG alone issues a receipt, and it does so on an attest,
        so the unchanged pack is attested again, once per stale receipt
        (``ARBORA-FLEET-R027.10``). Returns whether it attested.
        """
        from medulla.generated.connector_pack import (
            McpCatalogReconciliationReceiptRequest,
        )
        from medulla.generated.storage import (
            send_connector_pack_catalog_reconciliation_receipt,
        )

        from arbora.api.domain.fleet.catalog_reader import receipt_max_age_ms
        from arbora.semantic_provisioning import (
            attest_self_served_catalog,
            bind_session_graph,
        )

        tenant_id = self._tenant()
        graph = str(self.session.graph)
        with bind_session_graph(graph):
            receipt = await send_connector_pack_catalog_reconciliation_receipt(
                self.tenant_client,
                McpCatalogReconciliationReceiptRequest(tenant_id=tenant_id),
                graph,
            )
        if receipt is not None and (
            0 <= int(self.clock() * 1000) - receipt.issued_at_ms <= receipt_max_age_ms()
        ):
            return False
        await attest_self_served_catalog(
            self.tenant_client,
            self.commons_client,
            tenant_id=tenant_id,
            graph=graph,
            pack=pack,
            bind_graph=bind_session_graph,
            renews_receipt_issued_at_ms=(
                0 if receipt is None else receipt.issued_at_ms
            ),
        )
        return True

    async def pack_unchanged(self, endpoint: FleetEndpoint, pack: Any) -> bool:
        """True when EG already holds ``pack`` unchanged under its current head.

        Reads EG's durable ``ConnectorPack.status`` for the connector -- a
        status read, never a mutation -- and recomputes the pack digest with
        the catalog binding the head itself carries. A mismatch (new content)
        or an absent head (never onboarded) both mean "not unchanged", so the
        caller proceeds to a real attest and import.
        """

        from medulla.connector_pack import pack_digest
        from medulla.generated.connector_pack import ConnectorPackStatusRequest

        from arbora.semantic_provisioning import bind_session_graph

        tenant_id = str(session_context(self.session)["tenant"])
        graph = str(self.session.graph)
        with bind_session_graph(graph):
            status = await read_pack_status(
                self.tenant_client,
                ConnectorPackStatusRequest(
                    connector=endpoint.name, tenant_id=tenant_id
                ),
                graph,
            )
        head = status.head
        if head is None:
            return False
        digest = pack_digest(
            endpoint.name, head.catalog, pack.archive.server, pack.archive.entries
        )
        return self._head_matches(endpoint.name, pack, head, digest)

    def _head_matches(self, connector: str, pack: Any, head: Any, digest: str) -> bool:
        """Compare the head's digest; an unchanged head is what is deployed."""
        unchanged = head.pack_digest == digest
        if unchanged:
            self._remember_deployed(
                connector, pack, head.binding_revision, str(head.pack_digest)
            )
        return unchanged

    def register_contracts(
        self, endpoint: FleetEndpoint, pack: Any
    ) -> tuple[Any, ...] | None:
        """Register candidates and evaluate the local admission policy.

        The returned decisions are policy intent only.  ``approve_contracts``
        must obtain and validate an EG receipt before a mapping is selectable.
        """

        from arbora.fleet.access_contracts import register_access_contracts

        if self.virtual_catalog is None:
            # Direct CLI/unit callers may construct FleetOnboarding without
            # the process composition root.  Give that isolated pass its own
            # metadata projection; only ``start_fleet_onboarding`` installs
            # the process singleton used by the served server.
            from arbora.fleet.virtual_catalog import VirtualCatalog

            catalog = VirtualCatalog()
            object.__setattr__(self, "virtual_catalog", catalog)
        decisions: list[Any] = []
        added = register_access_contracts(
            pack,
            connector=endpoint.name,
            catalog=self.virtual_catalog,
            admitted=True,
            decisions=decisions,
        )
        from arbora.fleet.access_contracts import pack_contract_resources

        digests = {
            str(getattr(contract, "contract_iri", "")): digest
            for contract, _resource_uri, digest in pack_contract_resources(pack)
        }
        result = tuple(
            replace(
                decision,
                contract_digest=digests.get(str(getattr(decision, "contract_iri", ""))),
            )
            if hasattr(decision, "contract_digest")
            else decision
            for decision in decisions
        )
        self.source_decisions[endpoint.name] = result
        if added:
            logger.info("%s: %d unapproved access mappings", endpoint.name, added)
        return result

    async def approve_contracts(
        self, endpoint: FleetEndpoint, pack: Any, decisions: Sequence[Any]
    ) -> None:
        """Project native EG source-approval receipts onto this catalog.

        A failed approval leaves the mapping held and records the typed reason;
        no local flag or synthetic caller can make it readable.
        """

        approved = {
            str(getattr(decision, "contract_iri", "")): decision
            for decision in decisions
            if getattr(decision, "outcome", None) == "approved"
        }
        if not approved:
            self._record_source_approvals(endpoint.name, decisions, ())
            return
        from medulla.generated.connector_pack import (
            ConnectorPackOpApproveSource,
            ConnectorPackSourceApprovalRequest,
            ConnectorPackStatusRequest,
            PackHeadRef,
        )
        from medulla.generated.models import ConnectorPackSourceApprovalResult

        from arbora.api.errors import ArboraRefusal
        from arbora.semantic_provisioning import bind_session_graph, shell_context

        tenant_id = str(session_context(self.session)["tenant"])
        graph = str(self.session.graph)
        try:
            with bind_session_graph(graph):
                status = await read_pack_status(
                    self.tenant_client,
                    ConnectorPackStatusRequest(
                        connector=endpoint.name, tenant_id=tenant_id
                    ),
                    graph,
                )
        except Exception as exc:
            logging.getLogger(__name__).debug("retry on the next pass", exc_info=True)
            self._record_source_approvals(
                endpoint.name, decisions, (), pending=_failure(exc)
            )
            return
        head = getattr(status, "head", None)
        if head is None:
            self._record_source_approvals(
                endpoint.name,
                decisions,
                (),
                pending="connector pack has no current head for source approval",
            )
            return
        expected_head = PackHeadRef(
            binding_revision=int(head.binding_revision),
            pack_digest=str(head.pack_digest),
        )
        receipts: list[Any] = []
        resolved = list(decisions)
        from arbora.fleet.access_contracts import (
            bind_approved_mapping,
            pack_contract_resources,
        )

        for contract, resource_uri, contract_digest in pack_contract_resources(pack):
            decision = approved.get(str(getattr(contract, "contract_iri", "")))
            if decision is None:
                continue
            key = (
                f"arbora:source-approval:{tenant_id}:{endpoint.name}:"
                f"{getattr(contract, 'contract_iri', '')}:"
                f"{head.binding_revision}:{contract_digest}"
            )
            try:
                context = shell_context(tenant_id, key)
                request = ConnectorPackSourceApprovalRequest(
                    connector=endpoint.name,
                    context=context,
                    contract_digest=contract_digest,
                    contract_iri=str(getattr(contract, "contract_iri", "")),
                    expected_head=expected_head,
                    resource_uri=resource_uri,
                )
                operation = ConnectorPackOpApproveSource(
                    op="approve_source", request=request
                )
                with bind_session_graph(graph):
                    payload = await self.tenant_client._send(
                        "ConnectorPack",
                        {"op": operation.model_dump(mode="json")},
                        graph,
                        idempotency_key=key,
                    )
                receipt = ConnectorPackSourceApprovalResult.model_validate(payload)
                receipt_head = getattr(receipt, "head", None)
                if (
                    str(getattr(receipt, "connector", "")) != endpoint.name
                    or str(getattr(receipt, "tenant_id", "")) != tenant_id
                    or str(getattr(receipt, "contract_digest", "")) != contract_digest
                    or receipt_head is None
                    or int(getattr(receipt_head, "binding_revision", -1))
                    != int(expected_head.binding_revision)
                    or str(getattr(receipt_head, "pack_digest", ""))
                    != str(expected_head.pack_digest)
                ):
                    logger.warning(
                        "%s: native source approval receipt failed identity/CAS validation",
                        endpoint.name,
                    )
                    continue
                bound = bind_approved_mapping(
                    self.virtual_catalog,
                    contract,
                    receipt,
                    connector=endpoint.name,
                    resource_uri=resource_uri,
                    policy_id=decision.policy_id,
                    scope=(tenant_id, graph),
                )
                if bound.outcome == "approved":
                    receipts.append(receipt)
                    for index, decision_item in enumerate(resolved):
                        if decision_item is decision and hasattr(
                            decision_item, "receipt"
                        ):
                            resolved[index] = replace(
                                decision_item,
                                contract_digest=contract_digest,
                                receipt=receipt,
                            )
                            break
                else:
                    logger.warning(
                        "%s: native source approval did not match catalog: %s",
                        endpoint.name,
                        bound.reason,
                    )
            except ArboraRefusal as exc:
                self.source_decisions[endpoint.name] = tuple(resolved)
                self._record_source_approvals(
                    endpoint.name, resolved, tuple(receipts), pending=str(exc)
                )
                return
            except Exception as exc:  # retry the source next pass
                logger.warning(
                    "%s: source approval for %s is pending: %s",
                    endpoint.name,
                    getattr(contract, "contract_iri", ""),
                    type(exc).__name__,
                    exc_info=True,
                )
        self.source_decisions[endpoint.name] = tuple(resolved)
        self._record_source_approvals(endpoint.name, resolved, tuple(receipts))

    def _record_source_approvals(
        self,
        connector: str,
        decisions: Sequence[Any],
        receipts: Sequence[Any],
        *,
        pending: str | None = None,
    ) -> None:
        self.source_receipts[connector] = tuple(receipts)
        record = getattr(self.virtual_catalog, "record_source_decisions", None)
        if callable(record):
            record(connector, decisions)
        report = self.surfaces.setdefault(connector, {})
        if not isinstance(report, dict):
            return
        report["source_approvals"] = {
            "approved": sum(
                1 for item in decisions if getattr(item, "outcome", None) == "approved"
            ),
            "held": sum(
                1 for item in decisions if getattr(item, "outcome", None) == "held"
            ),
            "receipts": len(receipts),
        }
        if pending:
            report["sources_pending"] = pending[:256]

    async def self_endpoints(
        self, connectors: Sequence[str], served_url: str
    ) -> dict[str, str]:
        """Self-served registrations to renew, at their configured or live URL."""

        from arbora.semantic_provisioning import (
            COMMONS_GRAPH,
            bind_session_graph,
            registry_page,
        )

        with bind_session_graph(COMMONS_GRAPH):
            page = await registry_page(self.commons_client)
        live = {entry.name: entry.url for entry in page.entries}
        urls = {name: served_url or live.get(name, "") for name in connectors}
        return {name: url for name, url in urls.items() if url}


def _failure_state(report: Mapping[str, Any], error: Exception) -> tuple[str, str]:
    """The onboarding state and typed cause one failed pass records."""
    from scion_sdk.runner.errors import ReleaseVerificationError

    from arbora.fleet.connect_contract import ContractRefused

    contract = report.get("contract", {})
    if isinstance(error, ReleaseVerificationError):
        return "release_refused", error.code
    if contract.get("outcome") == "contract_rejected":
        return "contract_rejected", str(contract.get("reason", ""))
    if isinstance(error, ProjectionFailed):
        return "imported_projection_failed", error.code
    if isinstance(error, ContractRefused):
        return "contract_rejected", error.code
    return _step_state(error)


def _step_state(error: Exception) -> tuple[str, str]:
    """The state of a pass that a refused step or an unclassified fault ended."""
    if isinstance(error, OnboardingStepRefused) and error.step == CATALOG_STEP:
        return "catalog_refused", error.code
    if "expired" in str(error).lower():
        return "onboarding_failed", "authority_expired"
    return "onboarding_failed", type(error).__name__


def _failure(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:512]


#: The step that writes a connector's catalog nodes.
CATALOG_STEP = "catalog"

#: The engine's own detail when it could not classify a refusal.
_UNCLASSIFIED = "unclassified engine refusal"


class OnboardingStepRefused(Exception):
    """One onboarding step's refusal, with the engine refusal code (R064)."""

    def __init__(self, step: str, code: str, detail: str) -> None:
        self.step = step
        self.code = code
        self.detail = detail
        hint = " (engine-side classification gap)" if _UNCLASSIFIED in detail else ""
        super().__init__(f"{step} refused {code}: {detail}{hint}")


@contextlib.contextmanager
def onboarding_step(step: str) -> Iterator[None]:
    """Label an engine refusal with the onboarding step that met it.

    The engine refusal code (``EngineResponseError.code``) is kept as is,
    never folded into a generic message (ARBORA-FLEET-R064).
    """

    try:
        yield
    except OnboardingStepRefused:
        raise
    except Exception as exc:
        code = getattr(exc, "code", None)
        if not isinstance(code, str) or not code:
            raise
        detail = str(getattr(exc, "detail", None) or getattr(exc, "message", "") or "")
        if not detail:
            detail = str(exc).removeprefix(f"{code}: ")
        raise OnboardingStepRefused(step, code, detail[:400]) from exc


async def _renew_all(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str,
    report: OnboardingReport,
) -> None:
    targets = await onboarding.self_endpoints(self_served_connectors(), served_url)
    targets.update({item.name: item.url for item in endpoints})
    report.renewed.extend(await onboarding.renew(targets))


async def _onboard_all(
    onboarding: FleetOnboarding,
    pending: Sequence[FleetEndpoint],
    report: OnboardingReport,
) -> None:
    if not pending:
        return
    try:
        auth = _child_auth(onboarding.config)
    except Exception as exc:  # no service identity: nothing can be captured
        report.failed["child-auth"] = _failure(exc)
        logger.warning(
            "fleet onboarding has no child credential: %s", exc, exc_info=True
        )
        return
    for endpoint in pending:
        try:
            changed = await onboarding.onboard_renewing(endpoint, auth=auth)
        except Exception as exc:  # one child must not stop the fleet
            report.failed[endpoint.name] = _failure(exc)
            logger.warning(
                "fleet onboarding of %s failed: %s", endpoint.name, exc, exc_info=True
            )
        else:
            (report.onboarded if changed else report.renewed).append(endpoint.name)
        surfaces = onboarding.surfaces.get(endpoint.name)
        if surfaces is not None:
            report.surfaces[endpoint.name] = surfaces


async def onboard_fleet(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str = "",
    admitted: Collection[str] = (),
) -> OnboardingReport:
    """Run one idempotent pass: renew every lease, onboard every new server.

    ``admitted`` names servers the serving catalog already holds; a pass
    skips their capture and import but still renews their leases.
    """

    report = OnboardingReport()
    try:
        await _renew_all(onboarding, endpoints, served_url=served_url, report=report)
    except Exception as exc:  # the registry may be briefly unavailable
        report.failed["registry"] = _failure(exc)
        logger.warning("fleet registration renewal failed: %s", exc, exc_info=True)
        return report
    pending = [item for item in endpoints if item.name not in admitted]
    await _onboard_all(onboarding, pending, report)
    return report


async def refresh_serving_catalog(
    multiplexer: Any, report: OnboardingReport, fleet: Collection[str]
) -> bool:
    """Re-read the EG catalog when a pass changed what it can admit.

    The multiplexer refuses a refresh once a child runs. Then the new
    servers wait for the next restart, and the refusal is logged. The
    refresh runs on the onboarding thread; it swaps the catalog only while
    no child session exists.
    """

    current = multiplexer.admitted_connectors()
    changed = (set(report.onboarded) | set(report.renewed)) & set(fleet)
    if not changed - current:
        return False
    try:
        await multiplexer.refresh_engine_catalog()
    except Exception as exc:  # serving continues on the prior catalog
        logger.warning(
            "fleet catalog refresh after onboarding refused: %s", exc, exc_info=True
        )
        return False
    return True


__all__ = [
    "PackSurfaceCounts",
    "ProjectionFailed",
    "FleetOnboarding",
    "OnboardingReport",
    "OnboardingTrigger",
    "onboard_fleet",
    "refresh_serving_catalog",
]
