"""Which rights the record of an agent run may carry (ARBORA-A2A-R001.2.2.5).

A run works under a delegation that names its rights. Each right that the engine serves is
declared here, one way or the other. A right that nobody declared is not carried, and a
test fails until somebody decides about it. Never carried is what administers, controls,
secures or observes the installation, what writes for everybody, what decides about a
request of somebody else, what moves money, and what gives rights or an identity.
"""

from __future__ import annotations

from collections.abc import Iterable

__all__ = ["CARRIED", "NOT_CARRIED", "carried"]

CARRIED: frozenset[str] = frozenset(
    """
    actions:read actions:write admin:cluster-read agent:assemble-read agent:belief-write
    agent:claim-read agent:claim-write agent:component-read agent:component-write
    agent:decision-evaluate agent:decision-read agent:decision-write
    agent:feature-ledger-read agent:feature-ledger-write agent:graph-read
    agent:graph-write agent:library-read agent:library-write agent:loop-read
    agent:loop-write agent:pack-read agent:template-read agent:template-write
    architecture:read architecture:write asr:transcribe blob:read blob:write bus:read
    bus:write catalog:access-request catalog:data-product cdc:read cep:read channel:read
    channel:write chats:own classification:write cluster:placement-read
    cluster:topology-read compute:datascience compute:finance compute:graph-algo
    compute:graph-read compute:numeric compute:parse compute:semantic compute:solve
    compute:vision contract:read dashboard:write distcompute:read domain:pack edge:read
    edge:write events:read explain:read federation:read finance:alerts finance:backfill
    finance:propose-order finance:read finance:records finance:track fleet:read gap:read
    gap:write glossary:write governance:propose governance:read graph:read graph:write
    graphlearn:read graphlearn:write harness:edit incident:read incident:write
    ingest:read ingest:write jobs:read jobs:write kg:read kg:write knowledge:curate
    knowledge:flag kv:read kv:write lane:read ledger:write lifecycle:read
    lifecycle:write loops:read matview:read mcp:delegate mcp:discover memory:read
    memory:write mining:read mining:write modality:read modality:write node:read
    node:write observation:state ontology:propose owl:read participant:read
    participant:write policy:capture-write policy:read profile:write quality:write
    quantum:run query:cypher query:decide query:graphql query:nl query:nl:certify
    query:read query:retrieval query:source-verify query:sql query:stream query:unified
    query:write rdf:read rdf:write reasoning:read reasoning:run reasoning:write
    registry:read registry:write replication:read resource:read retrieval:feedback
    scene:read scene:write scheduler:read schema:projections semantic:binding-read
    semantic:binding-write semantic:stage-read sessions:read skills:author skills:eval
    source:ingest source:quarantine:read source:read source:sync source:transcript:read
    sparql:read statechart:write stewardship:write stream:read stream:write swarm:read
    task:enqueue task:work telemetry:read telemetry:write timeseries:read trace:read
    trace:read-content txn:read txn:write udf:exec usage:read validation:read viz:render
    work:claim work:delegate work:offer-write work:read work:submit work:write
    worker:register workflow:read workflow:registry workflow:write workspace:read
    workspace:write workstream:read workstream:write
    """.split()
)
NOT_CARRIED: frozenset[str] = frozenset(
    """
    admin:backup admin:cluster admin:connector-pack admin:decision-catalog
    admin:decision-eval admin:decision-fit admin:decision-head admin:decision-log
    admin:decision-policy admin:fleet-catalog admin:ledger admin:model-policy-register
    admin:outbox admin:policy-capability admin:policy-evaluation-write
    admin:policy-evolution-store admin:sqlite-file admin:training-run-write
    agent:pack-control analytics:worker approvals:decide approvals:read audit:operator
    blob:admin broker:ack broker:admin broker:consume broker:publish capacity:admin
    capacity:lease capacity:read capacity:read:aggregate capacity:throttle
    catalog:access-decide catalog:usage:principals cdc:admin cep:admin channel:admin
    connector:catalog-attest connector:write-back connector:write-back-read
    decide:commit events:write federation:admin finance:admin finance:approve-live-order
    fleet:control fleet:events governance:approve-schema-repair
    governance:approve-source-authority graph:admin host:issue-start identity:admin
    identity:authenticate identity:delegate identity:provision identity:read
    identity:self kg:admin knowledge:approve kv:shared:write lane:cleanup lane:quota
    lane:reserve lease:read lease:write ledger:admin loops:control matview:admin
    mcp:admin memory:events node:admin observe:profile observe:read ops:admin ops:read
    rbac:approve-elevation rbac:elevation rbac:elevation-read record:retire
    repository:enrichment:submit request:cancel resource:host resource:read:aggregate
    resource:reserve retention:run runs:control scheduler:admin security:admin
    security:audit security:audit-write security:bootstrap security:check security:read
    semantic:source-admit semantic:stage-claim semantic:stage-complete service:admin
    service:control service:read skills:review source:approve-query
    source:reconcile-empty source:reconcile:override stream:admin telemetry:derive
    timeseries:write txn:control udf:admin usage:write webhook:manage webui:admin
    webui:maintainer webui:reader webui:user work:claim-capability
    """.split()
)


def carried(rights: Iterable[str]) -> frozenset[str]:
    """Those of ``rights`` that a run may carry."""
    return CARRIED.intersection(rights)
