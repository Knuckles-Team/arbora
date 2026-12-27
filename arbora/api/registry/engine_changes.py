"""What each changing engine method does to stored data (ARBORA-OPS-R867.13).

The engine catalog says that a method changes data, not whether something is lost. This
table says it, with the reason. What cannot be brought back, or takes a right from
somebody, is a removal: it needs a plan and an approver. What adds, sets or keeps the
history is an ordinary write. Where the arguments decide, a judge reads them.

The table is complete by construction: a method that is not in it counts as a removal, and
so does an inner action that its judge does not know. A test compares both with the engine
contract. ``arbora.api.registry.offer`` holds the methods that are not offered at all.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from arbora.api.registry.argument_judges import (
    batch,
    chosen,
    empty,
    first_of,
    graph_batches,
    inner,
    listed,
    update,
)

__all__ = ["ENGINE_CHANGES", "EngineChange", "is_removal", "judged_removal"]

#: Names the removal inside the arguments, or answers empty.
Judge = Callable[[Mapping[str, Any]], str]


@dataclass(frozen=True, slots=True)
class EngineChange:
    """One entry: why the method is what it is, and who reads its arguments."""

    reason: str
    removes: bool = False
    judge: Judge | None = None
    #: What to call for the milder half of it; the preview of a plan says it.
    instead: str = ""


def _group(
    reason: str, names: str, *, removes: bool = False
) -> Mapping[str, EngineChange]:
    entry = EngineChange(reason, removes)
    return MappingProxyType(dict.fromkeys(names.split(), entry))


def _judged(reason: str, judge: Judge, instead: str = "") -> EngineChange:
    return EngineChange(reason, judge=judge, instead=instead)


_UPSERT = "to add a node or change single fields of it, use upsert_node in the batch"


_WRITES: Mapping[str, EngineChange] = MappingProxyType(
    {
        **_group(
            "adds a record, or merges fields into the one that is named",
            "ActionRegister ActionSubmit AddEdge AddEmbedding AppendStep"
            " ArgumentMapPut BeliefRevise ConnectorRunRecord Consolidate"
            " CreateNodeIfAbsent CreateSummaryNode DataPrepDeclare DataProductRegister"
            " DecisionCommit DeployRecordPut EncodeDocument"
            " ApproveEntityLink FileDefect GapUpsert IncidentCorrelate"
            " IncidentRecordAnomaly KgDelegate LineageIngest MediaPut"
            " MeetingSummaryCommit MeetingSummaryContext MemoryRemember NlQueryCorrect"
            " OntologySample PutObservation QualityRulePut RecordDeployment"
            " RecordEffectReceipt RecordGateVerdict RecordRelease"
            " RetrievalFeedbackRecord StartTrajectory VerifyIngestReadback"
            " WorkOfferPut AccessRequestOpen CompetencyCheck DeliveryFeedback",
        ),
        **_group(
            "sets the value that the caller names; to set it is the request",
            "CompareAndSetNodeFields KvCas KvDeclareNamespace KvPut LandingPolicyPut"
            " ProjectModeSet Reinforce DecayMemories DecayNode LiveArtifactPut"
            " LiveArtifactRefresh GoalPut RecomputeMaterialization",
        ),
        **_group(
            "stores a new version or a later record; the earlier one stays",
            "ArchitectureModelImport FinanceAlertRaise FinanceFactorRecord"
            " FinanceOrderPromote FinanceOrderStage FinanceReceiptTransition"
            " FinanceRecordPut MeetingTranscriptRevision ProcessDocumentImport"
            " ProcessModelDeploy ProcessModelImport ProcessCompile PublishCurrentPlan"
            " PublishSkillPackage StoredQueryPut"
            " SyncMemorySnapshot MiningPipelineServe MiningPipelineTrain",
        ),
        **_group(
            "closes the edge at a time; its history stays readable",
            "InvalidateEdge SupersedeEdge",
        ),
        **_group(
            "appends to the source history; every earlier state can be read and restored",
            "ImportGitHistory SubmitChangeset SubmitSymbolEdit",
        ),
        **_group(
            "projects a source that can be read again",
            "IngestEnqueue SqlSourceBatch",
        ),
        # Followed to its end: it only sends upsert_node, which keeps every other field, and
        # upsert_edge between the parts of the one record that the source owns.
        **_group("merges the rows of a source into its own records", "SourceSync"),
        **_group(
            "imports beside what is there; an existing graph is refused or skipped",
            "BundleImport",
        ),
        **_group(
            "moves work along its states and keeps the record of it",
            "CancelWorkItem CasWorkItemMetadata ClaimNext ClaimWorkItem"
            " CommitWorkItemResult DeadLetterRedrive DeferWorkItem DeliveryOpen"
            " DeliveryReport DeliveryRespond DeliveryRetry DeliveryStop GapSettle"
            " GapTransition IncidentSetStatus IndexHarnessSessionBatch"
            " MarkWorkItemEffectStarted ProposalDecide ProposalPut ProposalRevise"
            " RenewWorkItemLease SubmitAdmittedRequest SubmitWorkItem SubmitWorkItems"
            " TaskQueueAck TaskQueueClaim TaskQueueEnqueue TaskQueueRenew"
            " TransitionDefect TriageDefect AccessRequestDecide",
        ),
        **_group(
            "computes and at most adds its findings",
            "GraphLearnFit GraphLearnPredict MineAnomaly MineAssociate MineCausalImpact"
            " MineClassifyPredict MineCluster MineCommunity MineEntityResolve"
            " MineForecast MineOntologyGap MineProcess MineReduce MineRetrievalQuality"
            " MineRiskPropagation MineRootCause MineSequence MineSubgraph MineText"
            " MiningPipelinePredict RunDatalogReasoning RunTemporalRules"
            " StoredQueryCall TelemetryDerive",
        ),
        **_group(
            "sends a message, or tells that somebody is there",
            "BusHeartbeat BusRegister Publish PublishConfirmed PublishEx"
            " PublishIdempotent RegisterServer SendMessage StreamPublish",
        ),
        **_group(
            "stages data that a commit applies; no removal can be staged through arbora",
            "BeginTxn BlobBegin BlobChunkPut BlobCommit BlobRef Commit RdfStageChunk"
            " Rollback TxnAddEdge TxnAddEmbedding TxnAddMeasurement TxnAxiom"
            " TxnBlobRef TxnCas TxnConstruct TxnMaterializeBelief TxnPlanWriteback",
        ),
        **_group(
            "a queue or a series of the service; the message or the setting can be sent again",
            "BindQueue BrokerAck BrokerAckTag BrokerConsume BrokerNackTag BrokerReject"
            " BrokerRenewTag DeclareExchange DeclareQueue SweepExpired TsAppend"
            " TsDefineSeries TsDefineStateSpace UnbindQueue",
        ),
        **_group(
            "the service counts and lends capacity; the lease of nobody ends early",
            "AcquireCapacity ApproveSourceQuery CleanupDevelopmentLane"
            " FinishDevelopmentLane IssueHostStartGrant MintWorkItemClaimCapability"
            " ObserveDevelopmentLane ReclaimExpiredCapacity ReclaimWorkItemResources"
            " ReleaseCapacity ReleaseWorkItemResources RenewCapacity"
            " RenewDevelopmentLane ReserveDevelopmentLane ReserveWorkItemResources"
            " StartCapacity ThrottleCapacityCell UpdateCapacityCell"
            " UpdateDevelopmentLaneQuota UpdateResourceHost",
        ),
        **_group(
            "appends to a record that nobody rewrites", "AuditAppend ObserverAppend"
        ),
        **_group("arbora sends only its reads (see hidden_removals)", "GraphQl"),
        **_group(
            "its closed list of operations creates, claims and sets, and removes nothing",
            "Batch",
        ),
    }
)

_CARRIERS = _group(
    "carries other methods; each is judged by its own entry, and a removal is refused",
    "ApplyChangeEnvelope ApplyChangeEnvelopeDraft ApplyChangeEnvelopeDrafts"
    " ApplyChangeEnvelopes BranchWrite",
)

_REMOVALS: Mapping[str, EngineChange] = MappingProxyType(
    {
        "AddNode": EngineChange(
            "replaces every field of a node that is there already",
            removes=True,
            instead="to create a node call eg.graph.CreateNodeIfAbsent, and to change"
            " single fields call eg.graph.CompareAndSetNodeFields",
        ),
        **_group(
            "deletes what is named, and nothing brings it back",
            "DeleteExchange DeleteRunCheckpoints DocumentDelete DropNamedGraph KvDelete MediaTombstone"
            " RemoveEdge RemoveNode RemoveTriples TsDeleteSeries TsEvict",
            removes=True,
        ),
        **_group(
            "forgets the weak members of a set, which the caller does not see one by one",
            "EvictBelow",
            removes=True,
        ),
        **_group(
            "takes a query from everybody who calls it",
            "StoredQueryRetire",
            removes=True,
        ),
        **_group(
            "a blob without a reference is deleted by the next cleaning",
            "BlobUnref",
            removes=True,
        ),
        **_group(
            "takes a lease from its holder",
            "RevokeCapacity RecoverWorkItemLease",
            removes=True,
        ),
        **_group(
            "a merge can delete on the target what the source deleted",
            "BranchMerge",
            removes=True,
        ),
        **_group(
            "takes back the work of somebody else on a branch",
            "RevertChangeset",
            removes=True,
        ),
        **_group(
            "replays lines that can remove nodes and edges", "ApplyLedger", removes=True
        ),
    }
)

_ACTIONS = "the inner action decides"
_BY_ARGUMENT: Mapping[str, EngineChange] = MappingProxyType(
    {
        "AddTriples": _judged(
            "replaces the named graphs when it is told to",
            chosen("replace_named", False, None),
        ),
        # ``status`` with the kind ``retire`` only reads how an earlier retirement ended.
        "AgentComponent": _judged(
            _ACTIONS,
            inner(
                "publish current history status search content admit_skill_upgrade"
                " edit_skill_source export_blueprint import_blueprint store_proposal"
                " render verify_render record_source_effect"
            ),
        ),
        "AgentGraph": _judged(_ACTIONS, inner("publish current history status")),
        "AgentLibrary": _judged(
            _ACTIONS, inner("publish current history status list get")
        ),
        "AgentTemplate": _judged(
            _ACTIONS, inner("publish current history status instantiate list")
        ),
        "ApplyMutation": _judged("the text of the update decides", update),
        "AssistantProfile": _judged(
            _ACTIONS,
            inner(
                "put_profile put_document_set get_profile get_document_set list_profiles"
                " list_document_sets"
            ),
        ),
        "BatchUpdate": _judged("the packed operations decide", batch, _UPSERT),
        "Claims": _judged(
            _ACTIONS,
            inner("propose advance record_evidence compile_artifact proven_claims get"),
        ),
        "ClassificationClaim": _judged(_ACTIONS, inner("propose promote reject")),
        "ConceptLineage": _judged(_ACTIONS, inner("claim add_edge read")),
        # ``unbind``, ``retire`` and ``revoke_conformance_evidence`` take a connector away.
        "ConnectorPack": _judged(
            _ACTIONS,
            first_of(
                inner(
                    "status overview import approve_source bind describe reproject reconcile_bodies"
                    " reconcile_catalog attest_self_served_catalog catalog_authority_status"
                    " catalog_owner_principal catalog_binding_status"
                    " catalog_request_owner_principal catalog_reconciliation_receipt"
                    " conformance_evidence"
                ),
                chosen("op.request.allow_mass_withdrawal", False, None),
            ),
        ),
        "CorrectionRecord": _judged(_ACTIONS, inner("record nearest get outcomes")),
        "CredentialReceipt": _judged(_ACTIONS, inner("record")),
        # A restored asset gets its rows back; ``revoke`` takes a right from somebody.
        "DashboardAsset": _judged(_ACTIONS, inner("save share grant restore get")),
        "DeclareEmbeddingSpace": _judged(
            "drops the stored vectors of the space when it is told to",
            chosen("replace_vectors", False, None),
        ),
        # ``compact`` drops the bodies of old decisions. A revoked rule stays in the record
        # and can be promoted again.
        "DecisionLog": _judged(
            _ACTIONS,
            inner(
                "commit evaluate get aggregate verify resolve learn approve harness_adoption"
                " harness_lessons pointer review lifecycle_record lifecycle_records list"
                " provenance why_not promote_rule propose_rule approve_rule revoke_rule"
                " policy_activation capability_outcome generation_space run_record"
                " writeback writeback_audit feedback_continuation"
            ),
        ),
        "DomainPack": _judged(_ACTIONS, inner("preview run")),
        "EdgeIndex": _judged(_ACTIONS, inner("create refresh status")),
        "FailureIngest": _judged(_ACTIONS, inner("ingest mark_addressed get")),
        "FeatureLedger": _judged(_ACTIONS, inner("open plan close get")),
        # A cleared override can be set again.
        "FleetCatalog": _judged(
            _ACTIONS, inner("record_discovery set_override clear_override list lookup")
        ),
        "FrictionReport": _judged(_ACTIONS, inner("report transition group get")),
        "Glossary": _judged(
            _ACTIONS,
            inner(
                "put_scheme put_term transition bind propose_description review_description"
            ),
        ),
        "GoalControl": _judged(_ACTIONS, inner("create run cancel finish")),
        "GovernedChange": _judged(_ACTIONS, inner("propose approve get list")),
        "HarnessEdit": _judged(_ACTIONS, inner("create transition get")),
        # The files can be indexed again, but the marks take them from everybody at once.
        "IndexRepository": _judged(
            "the marks of deleted files and branches decide",
            first_of(
                empty("scope.tombstones"), listed("scope.refs", "status", "deleted")
            ),
        ),
        "KnowledgeCuration": _judged(_ACTIONS, inner("inputs propose status metrics")),
        "KnowledgeFlag": _judged(_ACTIONS, inner("raise resolve get list")),
        "Loops": _judged(
            _ACTIONS,
            inner(
                "claim release beacon file_gap offer settle record_sample ratchet mine get"
            ),
        ),
        "Maintain": _judged(
            "marks the weak members as forgotten, or deletes them",
            chosen("delete", False),
        ),
        "MultiGraphBatchUpdate": _judged(
            "the packed operations decide", graph_batches, _UPSERT
        ),
        "ObservationState": _judged(_ACTIONS, inner("put get")),
        "Participant": _judged(
            _ACTIONS,
            inner("put add_member put_scope set_observation complete_derivation"),
        ),
        "PolicyEvolution": _judged(
            _ACTIONS,
            inner(
                "put_capability commit_capture register_model_policy_version"
                " commit_training_run commit_policy_evaluation get"
            ),
        ),
        "RbacElevation": _judged(_ACTIONS, inner("request approve list")),
        "RdfStageCommit": _judged(
            "adds to the graph, or replaces it", chosen("mode", "merge")
        ),
        # ``full`` and ``reconcile`` withdraw what the source does not name any more.
        "StartSourceDrain": _judged(
            "a drain of everything withdraws what is missing", chosen("mode", "delta")
        ),
        "SchemaProjections": _judged(_ACTIONS, inner("put list")),
        "SemanticEnrich": _judged(
            _ACTIONS, inner("card rank_proposals classify project fit_topics")
        ),
        # A reconcile and a replacement drop the records that they do not name.
        "SemanticIndex": _judged(
            _ACTIONS,
            first_of(
                inner(
                    "admit_binding refresh_binding transition_binding install_model_config"
                    " admit_source_record admit_source_page subscribe_stage_consumer"
                    " claim_stage_leases validate_stage_lease stage_status complete_stage"
                    " complete_generation_stage complete_sql_source_stage"
                    " replay_completed_sql_source_stage record_probe_measurement"
                    " release_stage_lease get_binding_request binding sql_source_manifest"
                    " list_bindings live_generation"
                ),
                empty("op.next_state", "dropping"),
            ),
        ),
        "SkillTelemetry": _judged(
            _ACTIONS, inner("ingest measures rank peers traces_by_eval")
        ),
        "SourceConnectionControl": _judged(_ACTIONS, inner("put")),
        "SourceIngest": _judged(
            "withdraws what it names, and as a full snapshot what it does not name",
            first_of(chosen("full", False, None), empty("request.withdrawals")),
        ),
        "SourceMappingControl": _judged(_ACTIONS, inner("propose approve")),
        "Stewardship": _judged(
            _ACTIONS,
            inner(
                "assign open_change_request review apply certify mark_critical"
                " set_trust_flag"
            ),
        ),
        "Usage": _judged(_ACTIONS, inner("append put_price read")),
        "WorkflowRegistry": _judged(
            "registers a workflow, or withdraws it from everybody",
            first_of(
                inner("register read timetable"),
                empty("op.registration.lifecycle", "withdrawn", "stale"),
            ),
        ),
        "WriteBack": _judged(
            _ACTIONS, inner("create get record_attempt record_reconciliation receipts")
        ),
    }
)

ENGINE_CHANGES: Mapping[str, EngineChange] = MappingProxyType(
    {**_WRITES, **_CARRIERS, **_REMOVALS, **_BY_ARGUMENT}
)
_UNKNOWN = EngineChange("nobody has judged this method yet", removes=True)


def is_removal(method: str) -> bool:
    """Whether the method always takes data or a right away; an unknown one does."""
    return ENGINE_CHANGES.get(method, _UNKNOWN).removes


def judged_removal(method: str, params: Mapping[str, Any]) -> str:
    """The removal that the arguments of ``method`` hold, or empty."""
    judge = ENGINE_CHANGES.get(method, _UNKNOWN).judge
    return judge(params) if judge is not None else ""
