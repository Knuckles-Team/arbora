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

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Literal

from scion_sdk.artifacts.delivered_pack import content_digest
from scion_sdk.manifest.release_digest import read_release_evidence

from arbora.access.action_policy import ActionPolicies
from arbora.access.shipped_publications import proven_import
from arbora.core.settings import RuntimeConfig
from arbora.core.turns import in_turn
from arbora.fleet.declarations import (
    Declarations,
    KnownBodies,
    tool_effects,
)
from arbora.fleet.fleet_import import GroupImport, Prepared, import_fleet
from arbora.fleet.handed_packs import HandedPacks, HandedSession
from arbora.fleet.kept_refusals import KeptRefusals, content_key
from arbora.fleet.onboarding_capture import (
    FleetEndpoint,
    OtherReleaseServed,
    _child_auth,
    capture_server_pack,
    open_release_session,
    pack_declaration,
    self_served_connectors,
    served_tools,
)
from arbora.fleet.onboarding_steps import (
    CATALOG_STEP,
    IMPORT_STEP,
    PACK_STEP,
    ProjectionFailed,
    failure_state,
    onboarding_step,
    run_time_failure,
)
from arbora.fleet.pack_overview import PackOverview
from arbora.fleet.pack_projection import (
    SCHEMA_TOO_LARGE,
    UNNAMED_FAILURE,
    Projection,
    failed_projection,
    projection_of,
)
from arbora.fleet.release_proof import (
    note_repair,
    proven_evidence,
    require_as_read,
)
from arbora.fleet.settled_effects import hold_effects, settle_effects
from arbora.fleet.surfaces import pack_surface_report
from arbora.security.anonymous import session_context
from arbora.semantic_content import ImportTerms, head_key, read_pack_status

if TYPE_CHECKING:
    from arbora.fleet.release_record import SourceCommit

logger = logging.getLogger(__name__)

#: Renew a registration whose lease lapses within this window.
RENEW_MARGIN_MS = 6 * 3600 * 1000

TriggerReason = Literal[
    "registered", "config_pass", "release_changed", "list_changed", "handshake"
]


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
    ``imported_projection_failed``, ``imported_without_schema`` or
    ``onboarding_failed``.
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
    #: The connectors that one read of the catalog can cover now, and those whose pack
    #: this pass replaced or brought in.
    imported: set[str] = field(default_factory=set)
    changed: set[str] = field(default_factory=set)
    #: The connectors that this pass has finished, whatever came out.
    through: set[str] = field(default_factory=set)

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
    #: How the engine projected each unchanged pack, from the read that compared it.
    projections: dict[str, Projection] = field(default_factory=dict)
    #: What the engine holds of all packs, asked for once per pass.
    overview: PackOverview = field(default_factory=PackOverview)
    #: The head of each pack as last read, until its import is judged against it.
    heads: dict[str, Any] = field(default_factory=dict)
    #: The pack digest for which this process has requested a projection again.
    reprojected: dict[str, str] = field(default_factory=dict)
    #: The last captured connect contract per connector (ARBORA-FLEET-R036).
    contracts: dict[str, Any] = field(default_factory=dict)
    #: The verified graph authority a long pass renews between imports
    #: (ARBORA-FLEET-R041.20): ``near_expiry()`` and ``async renew()``.
    authority: Any = None
    #: Held while leases are renewed: a pass and a reconnect may both ask for it.
    renewing: threading.Lock = field(default_factory=threading.Lock)
    #: The digest of the tools that a server listed in its handshake, if it is known.
    listed_tools: Callable[[str], str | None] = lambda _connector: None
    #: What the engine holds of a compared pack, until its connector takes it.
    held: dict[str, Any] = field(default_factory=dict)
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
    #: Keeps the bodies of the captured packs for the catalog read.
    bodies: KnownBodies = field(default_factory=KnownBodies)
    #: The finished packs that the first handshakes of this start left.
    handed: HandedPacks = field(default_factory=HandedPacks)
    #: What the engine refused before, so the same pack is not sent to it again.
    refusals: KeptRefusals = field(default_factory=KeptRefusals)
    #: Whether a server answered its first handshake of this start; ``None`` asks nobody.
    first_answer: Callable[[str], Awaitable[bool]] | None = None
    #: Waits for a server that did not answer at first; ``False`` when none comes.
    later_answer: Callable[[str], Awaitable[bool]] | None = None
    #: Seconds since the epoch; replaced in tests.
    clock: Callable[[], float] = time.time

    async def pinned_digests(self, distribution: str, version: str) -> frozenset[str]:
        """The recorded digests of one release, read as the host.

        Reads that arrive together share one request, so all of them are the host's.
        """
        from arbora.fleet.release_record import RecordedPins

        with self._as_process() as graph:
            reads = self.release_recorder.reads
            pins = RecordedPins(self.tenant_client, graph, reads)
            return await pins.pinned_digests(distribution, version)

    @property
    def tenant_client(self) -> Any:
        return self.engine.graph_compute.for_graph(str(self.session.graph)).async_client

    @property
    def commons_client(self) -> Any:
        from arbora.semantic_provisioning import COMMONS_GRAPH

        return self.engine.graph_compute.for_graph(COMMONS_GRAPH).async_client

    async def renew(
        self,
        endpoints: Mapping[str, str],
        *,
        now_ms: int | None = None,
        refused: dict[str, Exception] | None = None,
    ) -> tuple[str, ...]:
        """Register every endpoint whose lease is absent or lapses soon.

        With ``refused`` a server that is not registered is noted there, and the others
        are registered; without it the first fault is raised.
        """

        from arbora.semantic_provisioning import (
            COMMONS_GRAPH,
            bind_session_graph,
            ensure_server_registrations,
        )

        # The next caller finds what this one registered.
        async with in_turn(self.renewing):
            with bind_session_graph(COMMONS_GRAPH):
                return await ensure_server_registrations(
                    self.commons_client,
                    endpoints,
                    renew_margin_ms=RENEW_MARGIN_MS,
                    now_ms=now_ms,
                    refused=refused,
                )

    @contextlib.contextmanager
    def _as_process(self) -> Iterator[str]:
        """The host's own authority on the connector's graph, whoever is calling.

        A person's call may be the first that opens a connector. The release record
        belongs to the host, and that person can neither read nor write it.
        """
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session
        from arbora.semantic_provisioning import bind_session_graph

        graph = str(self.session.graph)
        with (
            use_actor(self.session.actor),
            use_session(self.session),
            bind_session_graph(graph),
        ):
            yield graph

    async def _send_release(self, request: dict[str, Any]) -> Any:
        """Send one ``RecordRelease`` as the process authority, in the connector's graph."""
        from medulla import EngineResponseError
        from medulla.generated import send_by_id

        from arbora.api.ops.engine_calls import refusal_code
        from arbora.fleet.release_record import ReleaseRecordRefused

        with self._as_process() as graph:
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
        with self._as_process() as graph:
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
        from arbora.fleet.release_gate import ReleaseGate

        if self.release_recorder is None:
            return None
        return ReleaseGate(
            recorder=self.release_recorder,
            send=self._send_release,
            source_index=self._index_source_commit,
            pins=self,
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

    async def _import_pack(
        self,
        endpoint: FleetEndpoint,
        pack: Any,
        decisions: Any = None,
        components: Mapping[str, Any] | None = None,
        terms: ImportTerms | None = None,
    ) -> str:
        """Import one pack and return the digest that the engine gave it.

        An engine contract refusal marks the connector.
        """
        from arbora.api.contracts import pack_import_authority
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
                decisions=decisions,
                components=components,
                terms=terms,
            )
        except Exception as exc:
            self._note_contract(endpoint.name, exc)
            raise
        self._record_import_receipt(endpoint.name, result)
        held = _head_of(result)
        digest = str(getattr(held, "pack_digest", ""))
        self._remember_deployed(
            endpoint.name, pack, getattr(held, "binding_revision", None), digest
        )
        return digest

    def _note_contract(self, connector: str, refusal: Exception) -> None:
        """An engine contract refusal marks the connector's report."""
        from arbora.fleet.connect_contract import contract_rejection_code

        code = contract_rejection_code(refusal)
        if code is not None:
            contract = self.surfaces[connector]["contract"]
            contract["outcome"] = "contract_rejected"
            contract["reason"] = code

    def _judge_head(self, item: Prepared, same: bool) -> None:
        """Whether this pack is sent now.

        One that this engine refused before stops with the refusal it got then. A pack of
        which the engine holds a damaged record is sent in any case (ARBORA-FLEET-R051.3).
        """
        item.changed = note_repair(item.name) or not same
        if same:
            return
        content = partial(content_key, item.pack)
        refusal = self.refusals.of(IMPORT_STEP, item.name, content)
        # The operator who approves a mass withdrawal has it tried in any case.
        if refusal is not None and item.name not in self.allow_mass_withdrawal:
            self._note_contract(item.name, refusal)
            raise refusal

    def _remember_deployed(
        self, connector: str, pack: Any, revision: Any, digest: str
    ) -> None:
        """Take a pack over that the engine holds: its revision and what it declares.

        The conformance check (ARBORA-OPS-R067.10) and the execution door read it.
        """
        from arbora.api.domain.fleet.conformance import (
            DeployedPack,
            live_tool_fingerprints,
        )

        if revision is None or not digest:
            return
        self.declarations.take_over(
            connector,
            deployed=DeployedPack(
                revision=int(revision),
                pack_digest=digest,
                tool_fingerprints=live_tool_fingerprints(pack.archive.entries),
            ),
            declaration=pack_declaration(connector, pack),
            effects=tool_effects(pack.archive.entries),
        )

    def _record_import_receipt(self, connector: str, result: Any) -> None:
        """Record the import answer and the engine's seed digest on the contract surface."""
        from arbora.semantic_provisioning import seed_content_digest

        contract = self.surfaces[connector]["contract"]
        held = _head_of(result)
        contract["import_receipt"] = {
            "result": str(getattr(result, "result", "")),
            "pack_digest": str(getattr(held, "pack_digest", "")),
            "binding_revision": getattr(held, "binding_revision", None),
        }
        engine_seed = seed_content_digest(result)
        if engine_seed:
            contract["seed_content_digest"] = engine_seed

    def _tenant(self) -> str:
        from arbora.semantic_provisioning import session_context

        return str(session_context(self.session)["tenant"])

    async def projection_state(self, connector: str) -> Projection:
        """The engine pack status read: the projection state and its stable code."""
        from medulla.generated.connector_pack import ConnectorPackStatusRequest

        status = await read_pack_status(
            self.tenant_client,
            ConnectorPackStatusRequest(connector=connector, tenant_id=self._tenant()),
            str(self.session.graph),
        )
        return projection_of(status)

    async def reproject(self, connector: str) -> None:
        from arbora.semantic_provisioning import reproject_connector

        await reproject_connector(
            self.tenant_client,
            tenant_id=self._tenant(),
            graph=str(self.session.graph),
            connector=connector,
        )

    async def _check_projection(
        self, connector: str, found: Projection
    ) -> ProjectionFailed | None:
        """A held pack whose projection failed is reported with its cause.

        ARBORA-FLEET-R041.19: nobody finds the tools of such a pack, so it is not
        onboarded, also when a later pass meets it unchanged. The pass requests the
        served reproject once per process and pack, and if it still failed marks the
        connector ``imported_projection_failed`` with the engine's stable code
        and the graph name, never a bare refusal. The caller finishes the pass, so the
        tools stay served. The answer is the failure of a server that somebody added
        at run time; for a server that the deployment names the note is all.

        A schema that is only too large fails no server. The note names what is
        missing, and it does not say that the tools are found: the engine decides that.
        """
        found = await self._reprojected(connector, found)
        if found.state != "failed":
            return None
        graph = str(self.session.graph)
        self.surfaces[connector] |= failed_projection(connector, found, graph)
        if found.code in SCHEMA_TOO_LARGE:
            return None
        return run_time_failure(connector, found.code or UNNAMED_FAILURE)

    async def _reprojected(self, connector: str, found: Projection) -> Projection:
        """Project a failed pack again, once per process and pack; what holds then."""
        if found.state != "failed":
            return found
        deployed = self.declarations.deployed_pack(connector)
        digest = str(getattr(deployed, "pack_digest", ""))
        if self.reprojected.get(connector) == digest:
            return found
        self.reprojected[connector] = digest
        await self.reproject(connector)
        late = await self.projection_state(connector)
        return late if late.code or late.state == "applied" else found

    async def ensure_authority(self) -> None:
        """Renew the graph authority before the next import when it nears expiry."""
        authority = self.authority
        if authority is not None and authority.near_expiry():
            await authority.renew()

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
        prepared = await self.prepare(endpoint, auth=auth, trigger=trigger)
        if prepared is None:
            return False
        try:
            await self._require_through(self.import_group, prepared)
            await self._require_through(self.store_group, prepared)
        finally:
            await self.keep_refusals()
        return prepared.sent

    @staticmethod
    async def _require_through(
        step: Callable[[list[Prepared]], Awaitable[dict[str, Exception]]],
        prepared: Prepared,
    ) -> None:
        for fault in (await step([prepared])).values():
            raise fault

    async def answered(self, endpoint: FleetEndpoint) -> bool:
        """Whether the server has answered, once this start has asked it."""
        return self.first_answer is None or await self.first_answer(endpoint.name)

    async def answers_later(self, endpoint: FleetEndpoint) -> bool:
        """Wait for a server that did not answer at first; it is asked again and again."""
        return self.later_answer is not None and await self.later_answer(endpoint.name)

    async def import_group(self, group: list[Prepared]) -> dict[str, Exception]:
        """Import several prepared packs together; return the connectors that failed."""
        await self.refusals.load(self._own_graph)
        return await self._with_authority(group, GroupImport.bring_in)

    def _own_graph(self) -> tuple[Any, str]:
        return self.tenant_client, str(self.session.graph)

    async def keep_refusals(self) -> None:
        """Write down what the engine refused in this pass, if that is something new."""
        await self.refusals.save(self._own_graph)

    async def store_group(self, group: list[Prepared]) -> dict[str, Exception]:
        """Write the catalogs of imported packs together; return those that failed."""
        return await self._with_authority(group, GroupImport.store)

    async def _with_authority(
        self,
        group: list[Prepared],
        step: Callable[[GroupImport], Awaitable[dict[str, Exception]]],
    ) -> dict[str, Exception]:
        """Run one step; a graph authority that lapses on the way is renewed.

        The connectors that it stopped are tried once more (ARBORA-FLEET-R041.20).
        """
        await self.ensure_authority()
        failed = self._marked(await step(GroupImport(self, group)))
        lapsed = [item for item in group if self._lapsed(item.name, failed)]
        if not lapsed or self.authority is None:
            return failed
        await self.authority.renew()
        again = self._marked(await step(GroupImport(self, lapsed)))
        names = {item.name for item in lapsed}
        return {k: v for k, v in failed.items() if k not in names} | again

    def _lapsed(self, connector: str, failed: Mapping[str, Exception]) -> bool:
        cause = self.surfaces.get(connector, {}).get("cause")
        return connector in failed and cause == "authority_expired"

    def _marked(self, failed: dict[str, Exception]) -> dict[str, Exception]:
        for connector, fault in failed.items():
            self._mark_failed(connector, fault)
        return failed

    def _mark_failed(self, connector: str, error: Exception) -> None:
        report = self.surfaces.setdefault(connector, {})
        state, cause = failure_state(report, error)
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

    async def prepare(
        self,
        endpoint: FleetEndpoint,
        *,
        auth: Any,
        trigger: OnboardingTrigger | None = None,
    ) -> Prepared | None:
        """Read one connector's pack and run every check that needs no write.

        ``None`` means that the pack waits for a proven release. A refusal marks only
        this connector and is raised.
        """
        try:
            return await self._prepared(endpoint, auth=auth, trigger=trigger)
        except Exception as exc:
            self._mark_failed(endpoint.name, exc)
            raise

    async def _prepared(
        self, endpoint: FleetEndpoint, *, auth: Any, trigger: OnboardingTrigger | None
    ) -> Prepared | None:
        _announce(endpoint, trigger)
        release, pack = await self._captured(endpoint, auth=auth)
        if pack is None:
            self._pack_waits(endpoint, release)
            return None
        self.bodies.keep(pack.archive)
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
        evidence = proven_evidence(endpoint.name)
        item = Prepared(endpoint, pack, receipts, evidence=evidence)
        item.differences = await self._differences(endpoint, pack, auth)
        return item

    async def _differences(
        self, endpoint: FleetEndpoint, pack: Any, auth: Any
    ) -> Sequence[Any]:
        """The tools in which the running server and its pack differ (R041.29).

        The handshake left the digest of what the server lists. Only when it is not the
        one of the pack are the names read.
        """
        from arbora.fleet.pack_statement import pack_tools, tool_differences
        from arbora.fleet.tool_rows import tools_digest

        listed = self.listed_tools(endpoint.name)
        if listed is None or listed == tools_digest(pack_tools(pack)):
            return ()
        found = tool_differences(pack, await served_tools(endpoint, auth=auth))
        self.surfaces[endpoint.name]["differs_from_pack"] = [t["tool"] for t in found]
        return found

    async def _captured(
        self, endpoint: FleetEndpoint, *, auth: Any
    ) -> tuple[Mapping[str, Any], Any]:
        """The proven release and the pack of the same release; no pack without a proof.

        The start has proven most releases already. Then one session is enough: it
        shows the same evidence again and gives the pack (ARBORA-FLEET-R101.27).
        """
        from arbora.fleet.release_proof import proven_report

        evidence = proven_evidence(endpoint.name)
        if evidence and self.capture is None:
            try:
                with onboarding_step("capture"):
                    pack = await self._proven_pack(endpoint, auth, evidence)
                return proven_report(evidence), pack
            except OtherReleaseServed:
                logger.info("%s serves another release; it is proven", endpoint.name)
        release = await self._admit_release(endpoint, auth=auth)
        if not release["verified"]:
            return release, None
        with onboarding_step("capture"):
            if self.capture is not None:
                return release, await self.capture(endpoint, auth=auth)
            evidence = proven_evidence(endpoint.name)
            return release, await self._pack_of(endpoint, auth, evidence)

    async def _proven_pack(
        self, endpoint: FleetEndpoint, auth: Any, evidence: str
    ) -> Any:
        """The pack of the handshake, else the one that a session of its own gives."""
        handed = await self._handed(endpoint, evidence)
        return handed or await self._pack_of(endpoint, auth, evidence)

    async def _handed(self, endpoint: FleetEndpoint, evidence: str) -> Any:
        """The finished pack that the handshake of this start brought (R041.30).

        ``None`` when it brought none, or when the release names no pack.
        """
        from arbora.fleet.delivered import delivered_pack

        packed = self.handed.take(endpoint.name, evidence)
        if packed is None:
            return None
        served = read_release_evidence(evidence)
        with onboarding_step(PACK_STEP):
            return await delivered_pack(
                endpoint.name,
                HandedSession(packed),
                await self._release_digests(served),
                partial(self._wheel_document, served),
            )

    async def _pack_of(self, endpoint: FleetEndpoint, auth: Any, evidence: str) -> Any:
        """The finished pack of the proven release, else the one read from the server."""
        served = read_release_evidence(evidence) if evidence else None
        return await capture_server_pack(
            endpoint,
            auth=auth,
            evidence=evidence,
            pins=await self._release_digests(served),
            wheel=partial(self._wheel_document, served),
        )

    async def _release_digests(self, served: Any) -> frozenset[str]:
        recorder = self.release_recorder
        if served is None or recorder is None:
            return frozenset()
        return recorder.checked_digests(served) or await self.pinned_digests(
            served.distribution, served.version
        )

    async def _wheel_document(self, served: Any) -> bytes | None:
        return await self.release_recorder.pack_document(served)

    async def compare_head(self, item: Prepared) -> None:
        """Note whether the engine already holds exactly this pack.

        An unchanged pack is not attested again: the same content under a new request is
        refused as ``IDEMPOTENCY_CONFLICT`` (ARBORA-FLEET-R027).
        """
        with onboarding_step("ConnectorPackStatus"):
            same = await self.pack_unchanged(item.endpoint, item.pack)
        item.terms.head = self.heads.pop(item.name, None)
        item.held = self.held.pop(item.name, None)
        item.pack_digest = str(
            getattr(getattr(item.held, "head", None), "pack_digest", "")
        )
        self._judge_head(item, same)

    def decide_imports(self, connectors: Sequence[str]) -> Any:
        """The policy's verdict on the import of each of these proven connectors."""
        from arbora.api.contracts import decide_pack_imports

        with proven_import(*connectors):
            return decide_pack_imports(
                self.engine,
                self.session.with_graph(str(self.session.graph)),
                connectors,
                action_policies=self.action_policies,
            )

    async def published_components(self) -> Mapping[str, Any]:
        """The published server component of every connector, in one read."""
        from arbora.semantic_provisioning import (
            bind_session_graph,
            published_server_components,
        )

        return await published_server_components(
            self.tenant_client,
            tenant_id=self._tenant(),
            graph=str(self.session.graph),
            bind_graph=bind_session_graph,
        )

    async def import_prepared(
        self, item: Prepared, decisions: Any, components: Mapping[str, Any]
    ) -> None:
        hold_effects(item.name)
        noted = self.refusals.noting(item.name, partial(content_key, item.pack))
        with noted, onboarding_step(IMPORT_STEP), proven_import(item.name):
            require_as_read(item.name, item.endpoint.url, item.evidence)
            item.pack_digest = await self._import_pack(
                item.endpoint, item.pack, decisions, components, item.terms
            )
        item.projection_failure = await self._check_projection(
            item.name, await self.projection_state(item.name)
        )

    async def keep_projection(self, item: Prepared) -> None:
        """An unchanged pack that nobody can find is projected again (R041.19)."""
        found = self.projections.pop(item.name, Projection())
        item.projection_failure = await self._check_projection(item.name, found)

    async def keep_receipt(self, item: Prepared) -> None:
        """Renew what only ages while the pack stays the same."""
        with onboarding_step("receipt"):
            await self.renew_stale_receipt(item.pack)

    async def take_over(self, item: Prepared) -> None:
        """Register the source mappings of an imported pack, before it is served.

        They replace those of the pack before and stay held until ``finish``.
        """
        item.mappings = self.register_contracts(item.endpoint, item.pack) or ()

    async def finish(self, item: Prepared) -> None:
        """Approve the source mappings of a stored pack; a refused one changes none (R123)."""
        with onboarding_step("contracts"):
            await self.approve_contracts(item.endpoint, item.pack, item.mappings)
        self._finish_report(item.name, item.projection_failure)
        settle_effects(item.name)

    def _finish_report(self, connector: str, failure: Exception | None) -> None:
        """Close the report of a pass, or raise what fails a run-time server."""
        if failure is not None:
            raise failure
        report = self.surfaces[connector]
        # A failed projection of a configured server stays readable as its note.
        report.setdefault("onboarding_state", "onboarded")
        report["counts"] = asdict(
            PackSurfaceCounts.build(report, report.get("contract", {}))
        )

    async def describe(self, group: Sequence[Prepared]) -> dict[str, Exception]:
        """State what the engine needs beside the packs to derive their catalogs.

        A connector of which the engine has this statement sends nothing. A refused
        statement fails its connector only, which is then not onboarded; its report
        keeps the engine's code (ARBORA-FLEET-R041.17.2).
        """
        from arbora.fleet.pack_statement import describe_packs, record_decisions
        from arbora.semantic_provisioning import bind_session_graph

        graph = str(self.session.graph)
        due = [found for item in group if (found := self._statement(item)) is not None]
        with bind_session_graph(graph), onboarding_step(CATALOG_STEP):
            await record_decisions(
                self.tenant_client, graph, (r for item in group for r in item.receipts)
            )
            refused = await describe_packs(
                self.tenant_client, tenant=self._tenant(), graph=graph, statements=due
            )
        for connector, cause in refused.items():
            self.surfaces[connector]["catalog_error"] = _failure(cause)
        return refused

    def _statement(self, item: Prepared) -> dict[str, Any] | None:
        """The statement about this connector; ``None`` when the engine has it.

        The surface report names what the catalog cannot hold.
        """
        from arbora.fleet.catalog_graph import catalog_gaps
        from arbora.fleet.pack_statement import (
            catalog_fault,
            evidence_digest,
            is_described,
            statement_of,
        )

        version = self._release_version(item.name) or "unreported"
        evidence = evidence_digest(
            self._tenant(), item.name, version, item.receipts, item.differences
        )
        report = self.surfaces.setdefault(item.name, {})
        report.update(catalog_gaps(item.pack))
        if not item.sent and is_described(item.held, evidence):
            report.update(catalog_fault(item.held))
            return None
        return statement_of(
            item.name,
            pack_digest=item.pack_digest,
            version=version,
            evidence=evidence,
            differences=item.differences,
        )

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

        Compares the content digest of the pack with the one of the head that EG
        holds; both are reads, never a mutation. A mismatch (new content) or an
        absent head (never onboarded) both mean "not unchanged", so the caller
        proceeds to a real attest and import.
        """
        status = await self._held_pack(endpoint.name)
        head = status.head
        self.held[endpoint.name] = status
        self.heads[endpoint.name] = head_key(head)
        if head is None:
            return False
        self.projections[endpoint.name] = projection_of(status)
        return self._head_matches(endpoint.name, pack, status)

    async def _held_pack(self, connector: str) -> Any:
        """What the engine holds: from the answer for all connectors, else read alone."""
        held = await self.overview.take(connector)
        return held if held is not None else await self._pack_status(connector)

    async def _pack_status(self, connector: str) -> Any:
        from medulla.generated.connector_pack import ConnectorPackStatusRequest

        from arbora.semantic_provisioning import bind_session_graph

        graph = str(self.session.graph)
        request = ConnectorPackStatusRequest(
            connector=connector, tenant_id=self._tenant()
        )
        with bind_session_graph(graph):
            return await read_pack_status(self.tenant_client, request, graph)

    @contextlib.contextmanager
    def one_overview(self, pending: Collection[FleetEndpoint]) -> Iterator[None]:
        """Ask once for the state of every pack; the comparisons of a pass use it."""
        from arbora.semantic_provisioning import bind_session_graph

        if pending:
            graph = str(self.session.graph)
            with bind_session_graph(graph):
                self.overview.ask(self.tenant_client, self._tenant(), graph)
        try:
            yield
        finally:
            self.overview.close()

    def _head_matches(self, connector: str, pack: Any, status: Any) -> bool:
        """Compare what the pack declares; an unchanged head is what is deployed.

        The digest of the content leaves out the catalog binding, which the engine
        attests at the import, so a pack that was built at a release has it too.
        """
        head = status.head
        unchanged = _same_pack(status, pack)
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


def _failure(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:512]


class _RegistryUnavailable(Exception):
    """No server can be registered now, so the pass ends."""


def _name_unregistered(report: Any, refused: Mapping[str, Exception]) -> None:
    for name, fault in refused.items():
        report.failed.setdefault(name, _failure(fault))
        logger.warning("%s is not registered: %s", name, fault, exc_info=fault)


async def _renew_all(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str,
    report: OnboardingReport,
) -> None:
    targets = await onboarding.self_endpoints(self_served_connectors(), served_url)
    targets.update({item.name: item.url for item in endpoints})
    refused: dict[str, Exception] = {}
    report.renewed.extend(await onboarding.renew(targets, refused=refused))
    _name_unregistered(report, refused)


async def _renew_or_end(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str,
    report: OnboardingReport,
) -> None:
    try:
        await _renew_all(onboarding, endpoints, served_url=served_url, report=report)
    except Exception as exc:  # the registry may be briefly unavailable
        report.failed["registry"] = _failure(exc)
        logger.warning("fleet registration renewal failed: %s", exc, exc_info=True)
        raise _RegistryUnavailable from exc


async def _onboard_all(
    onboarding: FleetOnboarding,
    pending: Sequence[FleetEndpoint],
    report: OnboardingReport,
    progress: Callable[[], None] = lambda: None,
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
    async for outcomes in import_fleet(
        onboarding,
        pending,
        auth=auth,
        imported=partial(_note_names, report.changed, lambda item: item.sent),
        readable=partial(_note_names, report.imported, lambda _item: True),
    ):
        for endpoint, changed, fault in outcomes:
            _report(onboarding, report, endpoint.name, changed, fault)
        progress()


def _note_names(
    names: set[str], which: Callable[[Prepared], bool], group: Iterable[Prepared]
) -> None:
    names.update(item.name for item in group if which(item))


def _report(
    onboarding: FleetOnboarding,
    report: OnboardingReport,
    connector: str,
    changed: bool,
    fault: Exception | None,
) -> None:
    """Note how the pass ended for one connector."""
    report.through.add(connector)
    if fault is not None:
        report.failed[connector] = _failure(fault)
        logger.warning(
            "fleet onboarding of %s failed: %s", connector, fault, exc_info=fault
        )
    else:
        (report.onboarded if changed else report.renewed).append(connector)
    surfaces = onboarding.surfaces.get(connector)
    if surfaces is not None:
        report.surfaces[connector] = surfaces


def _head_of(result: Any) -> Any:
    """A committed import states its head in the receipt, an unchanged one beside it."""
    return getattr(result, "receipt", result)


def _same_pack(status: Any, pack: Any) -> bool:
    """Whether the engine holds this pack and would let it be imported now.

    One that nobody may import is sent again, and the import says what is wrong.
    """
    approved = getattr(status, "approved", True)
    return bool(approved and status.head.content_digest == content_digest(pack))


async def onboard_fleet(
    onboarding: FleetOnboarding,
    endpoints: Sequence[FleetEndpoint],
    *,
    served_url: str = "",
    admitted: Collection[str] = (),
    progress: Callable[[OnboardingReport], None] = lambda _report: None,
) -> OnboardingReport:
    """Run one idempotent pass: renew every lease, onboard every new server.

    ``admitted`` names servers the serving catalog already holds; a pass
    skips their capture and import but still renews their leases. ``progress`` is
    called with the report so far whenever a group of connectors is through.
    """

    report = OnboardingReport()
    pending = [item for item in endpoints if item.name not in admitted]
    # Beside the reads of the servers; the first import waits for its registration.
    with contextlib.suppress(_RegistryUnavailable), onboarding.one_overview(pending):
        async with asyncio.TaskGroup() as steps:
            steps.create_task(
                _renew_or_end(
                    onboarding, endpoints, served_url=served_url, report=report
                )
            )
            steps.create_task(
                _onboard_all(onboarding, pending, report, lambda: progress(report))
            )
        await onboarding.keep_refusals()
    return report


__all__ = [
    "PackSurfaceCounts",
    "ProjectionFailed",
    "FleetOnboarding",
    "OnboardingReport",
    "OnboardingTrigger",
    "onboard_fleet",
]
