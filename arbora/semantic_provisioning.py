"""Deploy-time provisioning of Arbora's own semantic content packs.

Arbora serves the ``arbora`` and ``meristem`` ConnectorContent packs
in process, so it is a *self-served* catalog producer: medulla issues
the catalog binding for each pack through ``attest_self_served_catalog``,
pinned to the exact server entry the import then carries. Every step runs under
Arbora's own verified process session and is idempotent, so this command is
safe to re-run on every deploy:

1. ensure the session's tenant graph exists;
2. ensure each connector's served registration exists in ``__commons__``;
3. per provider: build the pack, obtain EG's binding, import it through the
   SDK sink under AU's policy-gated ``pack_import_authority``;
4. reproject the pack head and attach its schema to the tenant graph;
5. prove the result with :func:`arbora.semantic_content.verify_semantic_content`.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import secrets
import threading
import time
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import AbstractContextManager
from operator import attrgetter, methodcaller
from typing import Any

from medulla import EngineResponseError

from arbora.access.action_policy import ActionPolicies
from arbora.core.turns import in_turn, turns_of
from arbora.observability.boot_phases import boot_phase
from arbora.security.anonymous import session_context
from arbora.semantic_content import (
    ContentProvider,
    ImportTerms,
    default_content_providers,
    read_pack_status,
    verify_semantic_content,
)

#: The pack index URI prefix of a seed part (``seed://identity``, ``seed://catalog``).
SEED_URI_PREFIX = "seed://"
#: How many servers are registered at the same time.
REGISTRATIONS_AT_ONCE = 16
COMMONS_GRAPH = "__commons__"
COMMONS_GRAPH_TYPE = "Commons"
#: The only type whose members the engine admits by their tenant role; it records the
#: creator's verified tenant as the owner (ARBORA-HOST-R045).
TENANT_GRAPH_TYPE = "Tenant"
#: The system graph that durable WorkItems (leases, queues, dispatch) live on.
#: A fresh store has no such graph, and every WorkItem read then fails.
CONTROL_GRAPH = "__control__"
CONTROL_GRAPH_TYPE = "Global"
#: The longest lease ``RegisterServer`` accepts; provisioning only needs the
#: registration live while it attests, and the serving process heartbeats it.
REGISTRATION_TTL_SECS = 86_400
_PLACEHOLDER_DIGEST = "sha256:" + "0" * 64

GraphBinder = Callable[[str], AbstractContextManager[object]]


class SemanticProvisioningError(RuntimeError):
    """A provisioning step was refused or answered inconsistently."""


class ConnectorPackRejected(SemanticProvisioningError):
    """The engine rejected a pack; the message names every entry and what is wrong."""

    #: With a stable code the one-shot command prints the message (ARBORA-DEPLOY-R019.4).
    code = "CONNECTOR_PACK_REJECTED"

    def __init__(self, message: str, violations: Iterable[Any] = ()) -> None:
        self.args = (message,)
        #: The engine's code of each violation; who decides reads these, not the message.
        self.violations = tuple(map(str, violations))


def bind_session_graph(graph: str) -> AbstractContextManager[object]:
    """Run one engine call under the verified session narrowed to ``graph``."""

    from arbora.security.session import resolve_session, use_session

    return use_session(resolve_session().with_graph(graph))


def _sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def registration_config_digest(url: str, resources: Any) -> str:
    """EG's identity of a registration's served configuration (URL + resources)."""

    return _sha256_json({"resources": resources, "url": url})


def catalog_content_digest(pack: Any) -> str:
    """Digest of every served entry (tools, prompts, resources, templates)."""

    entries = sorted(
        (entry.model_dump(mode="json") for entry in pack.archive.entries),
        key=lambda entry: entry["uri"],
    )
    return _sha256_json(entries)


def shell_context(tenant_id: str, key: str) -> Any:
    """A request-body context shell; EG re-binds every field from the session."""

    from medulla.generated.connector_pack import AgentLibraryMutationContext

    return AgentLibraryMutationContext(
        request_id=secrets.randbits(63),
        principal="bound-by-engine",
        caller_principal="bound-by-engine",
        attempt_nonce=secrets.token_hex(32),
        tenant_id=tenant_id,
        actor_scope="bound-by-engine",
        purpose_id="mcp-catalog:reconcile",
        policy_revision="bound-by-engine",
        policy_digest=_PLACEHOLDER_DIGEST,
        policy_decision_id="bound-by-engine",
        idempotency_key=key,
        expected_revision=None,
        trace_id=None,
        created_at_ms=int(time.time() * 1000),
    )


async def ensure_tenant_graph(
    client: Any, graph: str, graph_type: str = TENANT_GRAPH_TYPE
) -> bool:
    """Create the graph when absent; return whether it was created.

    An existing graph that should be a tenant graph and is not stops the start: the
    engine would refuse every person of the tenant there, without naming the cause.
    """

    from medulla.generated.cluster import send_create_graph

    if found := await _type_of(client, graph):
        _require_tenant_type(graph, found, graph_type)
        return False
    await send_create_graph(
        client,
        {"graph_name": graph, "graph_type": graph_type},
        graph,
        idempotency_key=f"arbora:create-graph:{graph}",
    )
    return True


async def _type_of(client: Any, graph: str) -> str:
    """The type of an existing graph, and nothing for one that does not exist."""
    from medulla.generated.cluster import decode_list_graphs, send_list_graphs

    listed = decode_list_graphs(await send_list_graphs(client, {}, graph))
    return next((item.type.value for item in listed if item.name == graph), "")


def _require_tenant_type(graph: str, found: str, wanted: str) -> None:
    """Refuse an existing graph that its tenant's people could not use."""
    if wanted == TENANT_GRAPH_TYPE and found != wanted:
        raise SemanticProvisioningError(
            f"graph {graph!r} exists with the type {found!r}, but a tenant's graph must "
            f"have the type {wanted!r}: the people of the tenant could not use it. It was "
            "created by an earlier arbora; the upgrade notes say how to replace it."
        )


def session_graph_type(graph: str) -> str:
    """The type of a session's graph: a tenant's own one, or the shared commons."""
    return COMMONS_GRAPH_TYPE if graph == COMMONS_GRAPH else TENANT_GRAPH_TYPE


async def ensure_base_graphs(
    *, engine: Any, session: Any, bind_graph: GraphBinder | None = None
) -> dict[str, bool]:
    """Create the session's tenant graph and the WorkItem control graph if absent.

    A fresh store has neither. Arbora runs this at every boot, before leases,
    queues, or workers read them, so a new deployment needs no manual step.
    """
    compute = getattr(engine, "graph_compute", None)
    if compute is None:  # lightweight/non-native engines own no graphs
        return {}
    bind = bind_graph or bind_session_graph
    created: dict[str, bool] = {}
    own = str(session.graph)
    for graph, graph_type in (
        (own, session_graph_type(own)),
        (CONTROL_GRAPH, CONTROL_GRAPH_TYPE),
    ):
        with bind(graph):
            created[graph] = await ensure_tenant_graph(
                compute.for_graph(graph).async_client, graph, graph_type
            )
    return created


async def registry_page(commons: Any) -> Any:
    from medulla.generated.cluster import send_list_registered_servers

    return await send_list_registered_servers(commons, {"request": {}}, COMMONS_GRAPH)


def _lasts(entry: Any, needed_until_ms: int) -> bool:
    return entry is not None and not (
        0 < needed_until_ms >= int(entry.lease_expires_at_ms)
    )


def _registration(name: str, url: str, entry: Any) -> dict[str, Any]:
    """What to register: a listed server at the same address keeps all it says.

    Somebody else may have registered it. Then arbora may renew it, but not change it.
    """
    said = {
        "resources_json": "{}",
        "transport": "streamable_http",
        "desired": "enabled",
    }
    if entry is not None and entry.url == url:
        said = {
            "resources_json": json.dumps(entry.resources or {}, sort_keys=True),
            "transport": entry.transport.value,
            "desired": entry.desired.value,
        }
    return {"name": name, "url": url, "ttl_secs": REGISTRATION_TTL_SECS, **said}


def _registration_key(name: str, url: str, renew_margin_ms: int, now: int) -> str:
    """The idempotency key of one issue, never of a server.

    The engine refuses a key whose receipt an earlier issue has committed
    (IDEMPOTENCY_CONFLICT). Each renewal window therefore carries its own key, and
    every other registration, also one after a lapsed lease, gets a fresh one.
    """
    issue = now // renew_margin_ms if renew_margin_ms else secrets.token_hex(8)
    return f"arbora:register-server:{name}:{url}:{issue}"


async def _register_all(
    commons: Any,
    due: Mapping[str, dict[str, Any]],
    key_of: Callable[[str, str], str],
) -> dict[str, Exception]:
    """Register these servers side by side; the faults by server."""
    from medulla.generated.cluster import send_register_server

    slots = asyncio.Semaphore(REGISTRATIONS_AT_ONCE)

    async def register(name: str, registration: dict[str, Any]) -> None:
        async with slots:
            await send_register_server(
                commons,
                registration,
                COMMONS_GRAPH,
                idempotency_key=key_of(name, registration["url"]),
            )

    answers = await asyncio.gather(
        *(register(name, registration) for name, registration in due.items()),
        return_exceptions=True,
    )
    return {
        name: answer
        for name, answer in zip(due, answers, strict=True)
        if isinstance(answer, Exception)
    }


def _due(
    entries: Iterable[Any],
    endpoints: Mapping[str, str],
    now_ms: int,
    renew_margin_ms: int,
) -> dict[str, dict[str, Any]]:
    """The registrations to send: every endpoint whose lease does not last."""
    listed = {entry.name: entry for entry in entries}
    needed_until = now_ms + renew_margin_ms if renew_margin_ms else 0
    return {
        name: _registration(name, url, listed.get(name))
        for name, url in endpoints.items()
        if not _lasts(listed.get(name), needed_until)
    }


def _registered(
    due: Iterable[str],
    faults: dict[str, Exception],
    refused: dict[str, Exception] | None,
) -> tuple[str, ...]:
    """The names without a fault. The faults go to ``refused``, or the first is raised."""
    if refused is not None:
        refused.update(faults)
    elif faults:
        raise next(iter(faults.values()))
    return tuple(name for name in due if name not in faults)


async def ensure_server_registrations(
    commons: Any,
    endpoints: Mapping[str, str],
    *,
    renew_margin_ms: int = 0,
    now_ms: int | None = None,
    refused: dict[str, Exception] | None = None,
) -> tuple[str, ...]:
    """Register each ``name -> URL`` endpoint without a sufficiently live lease.

    Returns the names that are registered now. With ``refused`` a server that the
    engine does not register is noted there and the others go on; without it the first
    such fault is raised.

    EG lists only live registrations. With ``renew_margin_ms`` zero, any
    listed registration is left untouched. A positive margin re-registers a
    lease that lapses within that window.
    """

    now = int(time.time() * 1000) if now_ms is None else now_ms
    entries = (await registry_page(commons)).entries
    due = _due(entries, endpoints, now, renew_margin_ms)
    faults = await _register_all(
        commons,
        due,
        lambda name, url: _registration_key(name, url, renew_margin_ms, now),
    )
    return _registered(due, faults, refused)


async def ensure_registrations(
    commons: Any, connectors: Sequence[str], served_url: str
) -> tuple[str, ...]:
    """Register every connector Arbora serves that has no live registration.

    A live registration is left untouched: its URL and desired state belong to
    the operator, and re-registering would move the registry for no reason.
    """

    return await ensure_server_registrations(
        commons, dict.fromkeys(connectors, served_url)
    )


async def published_server_components(
    client: Any,
    *,
    tenant_id: str,
    graph: str,
    bind_graph: GraphBinder,
    connector: str | None = None,
) -> dict[str, dict[str, Any]]:
    """The revision and digest of each connector's published server component.

    Read from the engine's component search (kind ``mcp_server``); a connector without
    one is missing (ARBORA-FLEET-R041.21). One read serves a whole group, because the
    engine looks at every component whether or not ``connector`` narrows the answer.
    """

    from medulla.generated.agent_component import (
        AgentComponentKind,
        AgentComponentSearchRequest,
    )
    from medulla.generated.storage import send_agent_component_search

    found: dict[str, dict[str, Any]] = {}
    cursor: str | None = None
    while True:
        request = AgentComponentSearchRequest(
            tenant_id=tenant_id,
            kinds=[AgentComponentKind.MCP_SERVER],
            server_name=connector,
            limit=256,
            cursor=cursor,
        )
        with bind_graph(graph):
            page = await send_agent_component_search(client, request, graph)
        for entry in page.entries:
            owner = (entry.attributes or {}).get("pack.connector")
            if owner:
                found.setdefault(
                    str(owner),
                    {
                        "entry_revision": entry.entry_revision,
                        "definition_digest": entry.definition_digest,
                    },
                )
        cursor = page.next_cursor
        if cursor is None:
            return found


async def _published_component(
    components: Mapping[str, Mapping[str, Any]] | None,
    client: Any,
    *,
    connector: str,
    **scope: Any,
) -> Mapping[str, Any] | None:
    """The published server component; an empty reading by the caller counts too."""
    if components is None:
        components = await published_server_components(
            client, connector=connector, **scope
        )
    return components.get(connector)


async def attest_self_served_catalog(
    client: Any,
    commons: Any,
    *,
    tenant_id: str,
    graph: str,
    pack: Any,
    bind_graph: GraphBinder,
    renews_receipt_issued_at_ms: int | None = None,
    components: Mapping[str, Mapping[str, Any]] | None = None,
) -> Any:
    """Ask EG for the binding of ``pack``'s catalog, fenced by the last generation.

    ``renews_receipt_issued_at_ms`` names the stale receipt this attest replaces. It
    joins the idempotency key, so an unchanged pack is attested again under a new
    key (and EG issues a new receipt) once per stale receipt, never once per call.
    ``components`` are the published server components when the caller has read them.
    """

    from medulla.generated.connector_pack import (
        McpCatalogAuthorityStatusRequest,
        McpSelfServedCatalogAttestRequest,
    )
    from medulla.generated.storage import (
        send_connector_pack_attest_self_served_catalog,
        send_connector_pack_catalog_authority_status,
    )

    connector = pack.connector
    with bind_graph(COMMONS_GRAPH):
        page = await registry_page(commons)
    view = next((entry for entry in page.entries if entry.name == connector), None)
    if view is None:
        raise SemanticProvisioningError(
            f"served registration for {connector!r} is not live"
        )
    with bind_graph(graph):
        current = await send_connector_pack_catalog_authority_status(
            client,
            McpCatalogAuthorityStatusRequest(
                tenant_id=tenant_id, server_name=connector
            ),
            graph,
        )
    observed = {
        "connector": connector,
        "server_name": connector,
        "server_entry_digest": pack.archive.server.body.sha256,
        "registry_revision": page.registry_revision,
        "registry_digest": page.registry_digest,
        "registration_config_digest": registration_config_digest(
            view.url, view.resources
        ),
        "four_family_digest": catalog_content_digest(pack),
        "expected_catalog_generation": (
            None if current is None else current.catalog_generation
        ),
    }
    component = await _published_component(
        components,
        client,
        tenant_id=tenant_id,
        graph=graph,
        connector=connector,
        bind_graph=bind_graph,
    )
    # The key covers the published server component too: a moved component is a
    # new key, an unmoved one replays the same key (ARBORA-FLEET-R041.21).
    digest = _sha256_json(
        {
            **observed,
            "server_component": component,
            **(
                {}
                if renews_receipt_issued_at_ms is None
                else {"renews_receipt": renews_receipt_issued_at_ms}
            ),
        }
    )
    key = f"mcp-catalog:self-served:{connector}:{digest[:32]}"
    request = McpSelfServedCatalogAttestRequest(
        context=shell_context(tenant_id, key), **observed
    )
    with bind_graph(graph):
        return await send_connector_pack_attest_self_served_catalog(
            client, request, graph, idempotency_key=key
        )


async def _owner_principal(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> str:
    from medulla.generated.connector_pack import (
        ConnectorPackOpCatalogRequestOwnerPrincipal,
        McpCatalogAuthorityStatusRequest,
    )

    op = ConnectorPackOpCatalogRequestOwnerPrincipal(
        op="catalog_request_owner_principal",
        request=McpCatalogAuthorityStatusRequest(
            tenant_id=tenant_id, server_name=connector
        ),
    )
    payload = await client._send(
        "ConnectorPack", {"op": op.model_dump(mode="json")}, graph
    )
    if not isinstance(payload, str) or not payload.strip():
        raise SemanticProvisioningError("EG owner principal is unavailable")
    return payload


@contextlib.asynccontextmanager
async def _in_turn(method: str, blobs: threading.Lock) -> AsyncIterator[None]:
    """One blob write at a time; the threads of the start have loops of their own."""
    if not method.startswith("Blob"):
        yield
        return
    async with in_turn(blobs):
        yield


def _imports_a_pack(method: str, params: Any) -> bool:
    if method != "ConnectorPack" or not isinstance(params, Mapping):
        return False
    op = params.get("op")
    return isinstance(op, Mapping) and op.get("op") == "import"


class _ImportResultRecorder:
    """The engine client, keeping the raw answer of the last pack import.

    A refused import is sent only once. After a head conflict the SDK would read the new
    head and import over it, and nobody has judged that one: the next pass does
    (ARBORA-FLEET-R041.17.7). A commit that lost to another writer wrote nothing, so
    exactly that request is sent again (ARBORA-FLEET-R041.17.8). The import names the
    head that was judged, or it is not sent. Every other attribute and call passes
    through unchanged.
    """

    def __init__(self, client: Any, terms: ImportTerms | None = None) -> None:
        self._client = client
        self._blobs = turns_of(client).blobs
        self._terms = ImportTerms.or_new(terms)
        self.last_import: Any = None
        self._refused: Exception | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    async def _send(
        self, method: str, params: Any = None, *args: Any, **kwargs: Any
    ) -> Any:
        if not _imports_a_pack(method, params):
            return await self._until_written(method, params, *args, **kwargs)
        if self._refused is not None:
            raise self._refused
        try:
            self._terms.require_head(params["op"]["request"])
            self.last_import = await self._until_written(
                method, params, *args, **kwargs
            )
        except Exception as refusal:
            self._refused = refusal
            raise
        return self.last_import

    async def _until_written(self, method: str, *args: Any, **kwargs: Any) -> Any:
        while True:
            try:
                return await self._once(method, *args, **kwargs)
            except EngineResponseError as refusal:
                pause = self._pause_after(refusal)
                if pause is None:
                    raise
            await asyncio.sleep(pause)

    def _pause_after(self, refusal: EngineResponseError) -> float | None:
        """How long to wait before the same request; ``None`` when it is not repeated."""
        return self._terms.next_pause() if refusal.code == "WRITE_CONFLICT" else None

    async def _once(self, method: str, *args: Any, **kwargs: Any) -> Any:
        async with _in_turn(method, self._blobs):
            return await self._client._send(method, *args, **kwargs)


def _client_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("medulla")
    except PackageNotFoundError:
        return "unknown"


def _undecodable_rejection(
    payload: Any, connector: str
) -> SemanticProvisioningError | None:
    """A rejection the generated client could not decode, read from its raw answer.

    ``None`` when the raw answer is not a rejection with a violation list."""
    if not isinstance(payload, Mapping) or payload.get("result") != "rejected":
        return None
    raw = payload.get("violations")
    if not isinstance(raw, (list, tuple)):
        return None
    named = _mappings(raw)
    violations = [
        f"{item.get('code', '')}:{item.get('uri') or ''}:{item.get('detail', '')}"
        for item in named
    ]
    return ConnectorPackRejected(
        f"ConnectorPack import of {connector!r} was rejected "
        f"(engine_contract_mismatch: medulla client {_client_version()} "
        "cannot decode the engine's result): " + "; ".join(violations),
        map(methodcaller("get", "code", ""), named),
    )


def _mappings(raw: Iterable[Any]) -> list[Mapping[str, Any]]:
    return [item for item in raw if isinstance(item, Mapping)]


def _rejection(result: Any, connector: str) -> SemanticProvisioningError | None:
    if getattr(result, "result", None) != "rejected":
        return None
    found = tuple(getattr(result, "violations", ()))
    violations = [
        f"{violation.code.value}:{violation.uri or ''}:{violation.detail}"
        for violation in found
    ]
    return ConnectorPackRejected(
        f"ConnectorPack import of {connector!r} was rejected: " + "; ".join(violations),
        map(attrgetter("code.value"), found),
    )


def seed_part_entries(pack: Any) -> tuple[Any, ...]:
    """The pack's seed entries: the engine ``seed_part`` kind (MEDULLA-TYPED-PACKS-R104.3).

    The kind is the engine's own discriminator: ``SeedPart`` entries carry the
    ``seed://identity``, ``seed://catalog`` and ``seed://references`` URIs, while a
    ``resource`` entry whose URI merely starts with ``seed://`` is the connector's
    seed graph resource (R068.1), which every pinned release imports as a plain
    resource. Only the ``seed_part`` kind trips the pin-lag guard, so an ordinary
    connector seed resource never blocks provisioning on a release without it.
    """
    return tuple(
        entry
        for entry in pack.archive.entries
        if str(getattr(getattr(entry, "kind", ""), "value", getattr(entry, "kind", "")))
        == "seed_part"
    )


def seed_content_digest(result: Any) -> str:
    """The engine's seed content digest from one import result; empty without a seed."""
    receipt = getattr(result, "receipt", None)
    seed = getattr(receipt, "seed", None)
    return str(getattr(seed, "content_digest", "") or "")


async def import_attested_pack(
    engine: Any,
    session: Any,
    *,
    client: Any,
    commons: Any,
    pack: Any,
    action_policies: ActionPolicies,
    pack_import_authority: Callable[..., Any],
    bind_graph: GraphBinder = bind_session_graph,
    allow_mass_withdrawal: bool = False,
    decisions: Any = None,
    components: Mapping[str, Mapping[str, Any]] | None = None,
    terms: ImportTerms | None = None,
) -> Any:
    """Attest ``pack``'s catalog with EG, then import it under EG's binding.

    The seed travels as ``SeedPart`` entries of the pack index and the pack goes
    to the engine whole (ARBORA-FLEET-R054); there is no seed argument. The
    engine's ``SEED_*`` refusals propagate unchanged. Until the pinned engine
    carries ``SEED_PART`` entries and the seed receipt, a pack with seed entries
    refuses ``UNAVAILABLE`` naming the missing piece rather than dropping it.

    The caller owns projection and schema attachment. A rejected import
    raises :class:`SemanticProvisioningError` with every EG violation.
    ``allow_mass_withdrawal`` is the operator's decision to publish a pack
    that withdraws more than half of the published surface; EG then
    requires ``admin:connector-pack``.
    ``terms`` names the head that the import was judged against.
    """

    from scion_sdk.sinks.medulla import MedullaSink

    tenant_id = str(session_context(session)["tenant"])
    graph = str(session.graph)
    binding = await attest_self_served_catalog(
        client,
        commons,
        tenant_id=tenant_id,
        graph=graph,
        pack=pack,
        bind_graph=bind_graph,
        components=components,
    )
    with bind_graph(graph):
        owner = await _owner_principal(
            client, tenant_id=tenant_id, graph=graph, connector=pack.connector
        )
        recorder = _ImportResultRecorder(client, terms)
        sink = MedullaSink(
            recorder,
            pack_import_authority(
                engine,
                session.with_graph(graph),
                action_policies=action_policies,
                catalog_binding=lambda: binding,
                serving_principal=lambda: owner,
                decisions=decisions,
            ),
        )
        try:
            result = await sink.import_pack(
                pack, allow_mass_withdrawal=allow_mass_withdrawal
            )
        except ValueError as exc:
            # pydantic's ValidationError is a ValueError: the generated client
            # could not decode the engine's answer. Read the raw answer so a
            # rejection still names every violation (ARBORA-FLEET-R064.1).
            undecodable = _undecodable_rejection(recorder.last_import, pack.connector)
            if undecodable is None:
                raise
            raise undecodable from exc
    rejection = _rejection(result, pack.connector)
    if rejection is not None:
        raise rejection
    return result


#: How long one connector's automatic projection may take before provisioning
#: re-projects it; the projection worker runs right after the import commits.
PROJECTION_WAIT_SECS = 120.0
#: The engine has no wait for a projection that also ends when it fails. So the status is
#: read, soon at first and then once a second.
_PROJECTION_POLL_SECS = 0.1
_PROJECTION_POLL_MOST_SECS = 1.0


async def _projection_state(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> str:
    from medulla.generated.connector_pack import ConnectorPackStatusRequest

    status = await read_pack_status(
        client,
        ConnectorPackStatusRequest(connector=connector, tenant_id=tenant_id),
        graph,
    )
    return str(getattr(status.projection, "projection", "none"))


async def _await_projection(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> str:
    """Wait for the import's automatic projection to settle; return its state."""

    deadline = time.monotonic() + PROJECTION_WAIT_SECS
    pause = _PROJECTION_POLL_SECS
    while True:
        state = await _projection_state(
            client, tenant_id=tenant_id, graph=graph, connector=connector
        )
        if state in {"applied", "failed"} or time.monotonic() >= deadline:
            return state
        await asyncio.sleep(pause)
        pause = min(2 * pause, _PROJECTION_POLL_MOST_SECS)


async def reproject_connector(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> Any:
    context = shell_context(tenant_id, f"connector-pack:{connector}:reproject")
    return await client._send(
        "ConnectorPack",
        {
            "op": {
                "op": "reproject",
                "request": {
                    "context": context.model_dump(mode="json", exclude_none=True),
                    "connector": connector,
                },
            }
        },
        graph,
        idempotency_key=f"arbora:reproject:{connector}:{secrets.token_hex(8)}",
    )


async def _attached_at_head(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> bool:
    from arbora.semantic_content import SemanticContentNotReadyError

    try:
        await verify_semantic_content(
            client=client, tenant_id=tenant_id, graph=graph, connectors=(connector,)
        )
    except SemanticContentNotReadyError:
        return False
    return True


async def _project_and_attach(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> Any:
    """Let the import's projection apply, re-project only if it did not, attach."""

    state = await _await_projection(
        client, tenant_id=tenant_id, graph=graph, connector=connector
    )
    if state != "applied":
        await reproject_connector(
            client, tenant_id=tenant_id, graph=graph, connector=connector
        )
        state = await _await_projection(
            client, tenant_id=tenant_id, graph=graph, connector=connector
        )
    if state != "applied":
        raise SemanticProvisioningError(
            f"ConnectorPack projection of {connector!r} did not apply ({state})"
        )
    if await _attached_at_head(
        client, tenant_id=tenant_id, graph=graph, connector=connector
    ):
        # Re-attaching the head already attached is refused as a schema-source
        # regression, so an idempotent rerun stops here.
        return None
    return await _attach_head(
        client, tenant_id=tenant_id, graph=graph, connector=connector
    )


async def _attach_head(
    client: Any, *, tenant_id: str, graph: str, connector: str
) -> Any:
    """Attach the pack head; ``None`` when another process attached it meanwhile."""
    from medulla.generated.reasoning import send_graph_schema

    try:
        return await send_graph_schema(
            client,
            {"op": {"op": "attach_pack", "connector": connector}},
            graph,
            idempotency_key=f"arbora:attach-pack:{graph}:{connector}:{secrets.token_hex(8)}",
        )
    except Exception:
        # Two processes provision at a first start. The one that attaches second is
        # refused, and its work is done when the head is attached.
        if await _attached_at_head(
            client, tenant_id=tenant_id, graph=graph, connector=connector
        ):
            return None
        raise


async def _build_here(content: Any) -> Any:
    from scion_sdk.artifacts.pack import build_connector_content_pack

    return await build_connector_content_pack(content)


def _raise_first(ended: Iterable[BaseException | None]) -> None:
    for fault in filter(None, ended):
        raise fault


async def _project_all(
    client: Any,
    connectors: Iterable[str],
    *,
    tenant_id: str,
    graph: str,
    bind_graph: GraphBinder,
) -> None:
    """Wait for the projections and attach the packs side by side; raise the first fault."""

    async def one(connector: str) -> None:
        with bind_graph(graph), boot_phase("pack_projection", connector=connector):
            await _project_and_attach(
                client, tenant_id=tenant_id, graph=graph, connector=connector
            )

    ended = await asyncio.gather(*map(one, connectors), return_exceptions=True)
    _raise_first(ended)


async def provision_semantic_content(
    *,
    engine: Any,
    session: Any,
    served_url: str,
    action_policies: ActionPolicies,
    pack_import_authority: Callable[..., Any],
    providers: Sequence[ContentProvider] | None = None,
    bind_graph: GraphBinder = bind_session_graph,
    build: Callable[[Any], Awaitable[Any]] = _build_here,
    decide: Callable[[Sequence[str]], Any] = lambda _connectors: None,
) -> dict[str, Any]:
    """Run every provisioning step; raise unless the semantic content verifies.

    ``build`` makes the pack of one content; without it this process builds it.
    ``decide`` judges all imports at once; without it each one is judged on its own.
    """

    tenant_id = str(session_context(session)["tenant"])
    graph = str(session.graph)
    compute = engine.graph_compute
    client = compute.for_graph(graph).async_client
    commons = compute.for_graph(COMMONS_GRAPH).async_client
    contents = tuple(
        provider() for provider in (providers or default_content_providers())
    )
    connectors = tuple(content.connector for content in contents)
    with boot_phase("base_graphs"):
        base = await ensure_base_graphs(
            engine=engine, session=session, bind_graph=bind_graph
        )
    created, control_created = base[graph], base[CONTROL_GRAPH]
    with bind_graph(COMMONS_GRAPH), boot_phase("registrations"):
        registered = await ensure_registrations(commons, connectors, served_url)
    with boot_phase("pack_build"):
        packs = await asyncio.gather(*map(build, contents))
    decisions = decide(connectors)

    async def bring_in(pack: Any) -> str:
        with boot_phase("pack_import", connector=pack.connector):
            result = await import_attested_pack(
                engine,
                session,
                client=client,
                commons=commons,
                pack=pack,
                action_policies=action_policies,
                pack_import_authority=pack_import_authority,
                bind_graph=bind_graph,
                decisions=decisions,
            )
        return str(getattr(result, "result", type(result).__name__))

    imported = await asyncio.gather(*map(bring_in, packs))
    imports = {p.connector: r for p, r in zip(packs, imported, strict=True)}
    await _project_all(
        client, imports, tenant_id=tenant_id, graph=graph, bind_graph=bind_graph
    )
    with bind_graph(graph), boot_phase("verify_semantic_content"):
        await verify_semantic_content(
            client=client, tenant_id=tenant_id, graph=graph, connectors=connectors
        )
    return {
        "graph": graph,
        "graph_created": created,
        "control_graph_created": control_created,
        "registered": list(registered),
        "imports": imports,
        "verified": True,
    }


__all__ = [
    "SemanticProvisioningError",
    "attest_self_served_catalog",
    "published_server_components",
    "ensure_base_graphs",
    "catalog_content_digest",
    "ensure_registrations",
    "ensure_server_registrations",
    "import_attested_pack",
    "ensure_tenant_graph",
    "provision_semantic_content",
    "registration_config_digest",
]
