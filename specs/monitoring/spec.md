# ARBORA-MONITORING — Native monitoring, triage and governed remediation

Owner: arbora. Cross-repo IDs: `MEDULLA-DECISION-ENGINE-R704` (playbook triage and the `AlertCase` machine, owned by medulla), `CONN-LGTM-MCP-TELEMETRY` (query tools, owned by the lgtm connector), `PIPE-ALERT-RULES` (rule standard, owned by pipelines), `RM-GOVERNANCE` and `RM-RELEASE` (lane and release signals, owned by repository-manager).

## Delivery mapping

Component: Native monitoring loop
Part: arbora.host — Host Composition

Cross-repo: `MEDULLA-ORCH-VOCAB-R821` and `ARBORA-OPS-R997` (the governed action door, parked on the governed actions branch), `PIPE-ALERT-RULES-R003.1` (which severities escalate) and `PIPE-ALERT-RULES-R003.6` (the dead-man notice).

Depends-on: `ARBORA-OPS-R069` (no local incident authority), `ARBORA-OPS-R022.2.6` (schedules), `ARBORA-A2A-R013` (push delivery), `ARBORA-BUILTIN-R001` (built-in agents).

References: [ecosystem boundaries](https://github.com/Knuckles-Team/pipelines/blob/main/reference/ecosystem-boundaries.md).

Code: ../../arbora/gateway/fleet_events.py (edit), ../../arbora/monitoring/ (new), ../../arbora/observability/gateway_metrics.py (edit)

## Why a new spec

No spec owns the loop from an alert to a verified fix. `ARBORA-OPS-R069` says arbora decides no incident state. `ARBORA-A2A-R013` delivers push messages. `ARBORA-BUILTIN` lists agents. This spec owns the arbora side of the loop: ingest, dispatch, evidence, governed remediation, notification and standing jobs. The case machine stays in medulla.

## User Scenarios & Testing

### User Story 1 - Every alert becomes exactly one stored event (Priority: P1)

An operator wants no alert lost and none counted twice, whether the alert manager pushes it or arbora pulls it.

**Acceptance Scenarios**:

1. **Given** the alert manager posts a firing alert, **When** the receiver handles it, **Then** one event and one triage task exist.
2. **Given** a webhook was lost, **When** the 5 minute reconcile job runs, **Then** the missing alert is stored once.
3. **Given** the same alert arrives by both paths, **When** both finish, **Then** one event exists.

### User Story 2 - Silence of the monitoring path is itself an alert (Priority: P1)

An operator wants to know within 15 minutes when alerts can no longer reach arbora, and when arbora itself is unready or its engine reports a storage fault.

**Acceptance Scenarios**:

1. **Given** the heartbeat stops, **When** two intervals pass, **Then** `MONITORING_BLIND` is raised 10 to 15 minutes after the last beat and the owner is notified through arbora's messaging, and with arbora down the dead-man notifier reports it.
2. **Given** the engine reports a storage fault, **When** the metrics store scrapes arbora, **Then** `arbora_engine_fault` reads 1.

### User Story 3 - An agent investigates with cited evidence (Priority: P1)

An operator wants a triage agent to correlate alerts and gather logs, metrics and traces, so a person reads findings instead of raw alerts.

**Acceptance Scenarios**:

1. **Given** an open case, **When** the agent runs, **Then** each finding cites its query, window and result digest.
2. **Given** a query over the bound, **When** the agent issues it, **Then** it is refused and the case records the gap.

### User Story 4 - A fix runs only as an approved governed action (Priority: P1)

An operator wants every remediation approved, except a small declared list of low-risk playbooks.

**Acceptance Scenarios**:

1. **Given** a proposed restart of the engine store, **When** no human has approved, **Then** nothing runs.
2. **Given** a playbook on the closed low-risk list with three verified successes, **When** it is proposed, **Then** it starts at once.

### User Story 5 - The owner hears only what an agent escalates, as a question (Priority: P2)

An operator wants an agent to filter alerts first, and to be asked once per root cause: what happened, what is proposed, yes or no. A critical alert is decided or escalated within 5 minutes and a warning within 15 minutes, and a dead-man notice says when the triage path itself is down.

**Acceptance Scenarios**:

1. **Given** a noisy alert, **When** the agent decides `drop` or `merge`, **Then** nothing is sent to the owner chat and the digest lists it.
2. **Given** a critical alert that no agent decides on, **When** 5 minutes pass, **Then** the owner receives an escalation marked `untriaged`; for a warning the time is 15 minutes.
3. **Given** an escalation with a proposed action, **When** the owner replies yes from the linked chat identity within 30 minutes, **Then** that one plan is approved once and a follow-up reports the outcome and how to undo it.
4. **Given** a reply from another sender, an expired or replayed yes, or an ambiguous reply, **When** it arrives, **Then** it is refused, audited where relevant, and the owner is asked again.
5. **Given** the owner replies no, **When** it arrives, **Then** nothing runs and the case stays open with the owner.
6. **Given** arbora, the engine, the alert manager or the messaging send is down, **When** the dead-man window passes, **Then** one notice says the triage path is down since a time with N alerts pending, and nothing else bypasses the agent.

### User Story 6 - The loop runs on its own and improves itself (Priority: P2)

An operator wants the loop to run without prompts, to cover runtime, hosts, development, release and evolution, and to propose better rules each week.

**Acceptance Scenarios**:

1. **Given** a new tenant, **When** it is provisioned, **Then** three schedules exist.
2. **Given** a host is enabled, **When** the inventory changes, **Then** one governed change-set adds its exporter target.

### Edge Cases

- The alert manager is down: the heartbeat goes `Blind`, and the dead-man notifier tells the owner (`ARBORA-MONITORING-R041`).
- The engine is down: no agent can filter, arbora sends nothing of its own, and the dead-man notice tells the owner the triage path is down (`ARBORA-MONITORING-R030`).
- A reply that cannot be mapped to exactly one pending plan is refused and the owner is asked again (`ARBORA-MONITORING-R040`).
- The governed door is not served: no write runs and the case escalates (`ARBORA-MONITORING-R034`).
- The telemetry connector is not served: the reconcile job raises a degraded event and the case escalates with that reason.
- The engine lacks the triage-case methods: admission refuses `UNAVAILABLE` and the pull job keeps the events.
- A storm of alerts: the per-source cap, the root cause grouping and the tenant page cap bound the load.

## Requirements

- **FR-001**: The alert manager delivers to the arbora fleet events door. Rows: `ARBORA-MONITORING-R001`.
- **FR-002**: Fleet events carry a fingerprint, a playbook, an affected resource and a cause hint. Rows: `ARBORA-MONITORING-R002`.
- **FR-003**: A five-minute standing job reconciles the alert list with the stored events. Rows: `ARBORA-MONITORING-R003`.
- **FR-004**: A missing heartbeat from the alert manager is itself an event. Rows: `ARBORA-MONITORING-R004`.
- **FR-005**: Arbora tells the owner only through its own messaging, and only what the agent escalates. Rows: `ARBORA-MONITORING-R005`.
- **FR-006**: A stored event is admitted to the medulla triage case; arbora decides no case state. Rows: `ARBORA-MONITORING-R006`.
- **FR-007**: A durable task leases the alert-triage agent for each open case. Rows: `ARBORA-MONITORING-R007`.
- **FR-008**: Evidence comes from bounded connector queries and every claim cites its query. Rows: `ARBORA-MONITORING-R008`.
- **FR-009**: A remediation write exists only as a governed action. Rows: `ARBORA-MONITORING-R009`.
- **FR-010**: Arbora starts a heal without approval only when the engine answers that the declared low-risk playbook is eligible for the resolved target. Rows: `ARBORA-MONITORING-R010`.
- **FR-011**: Arbora sends escalation reminders by level and never escalates twice for one root cause on one level. Rows: `ARBORA-MONITORING-R011`.
- **FR-012**: A closed case yields one outcome that the engine writes; arbora requests it and writes no record. Rows: `ARBORA-MONITORING-R012`.
- **FR-013**: A five-minute standing schedule runs the reconcile job. Rows: `ARBORA-MONITORING-R013`.
- **FR-014**: Coverage of the whole lifecycle is data that maps each playbook to its domain. Rows: `ARBORA-MONITORING-R014`.
- **FR-015**: Arbora reports its own readiness, engine fault and authentication refusal as signals. Rows: `ARBORA-MONITORING-R015`.
- **FR-016**: Enabling or retiring a host changes its exporter target through a governed change-set. Rows: `ARBORA-MONITORING-R016`.
- **FR-017**: A weekly review turns outcomes into governed rule changes. Rows: `ARBORA-MONITORING-R017`.
- **FR-018**: Every enabled inventory host reports disk per filesystem, load per core, memory and out-of-memory kills. Rows: `ARBORA-MONITORING-R018`.
- **FR-019**: A host without an exporter is raised as a gap and never skipped. Rows: `ARBORA-MONITORING-R019`.
- **FR-020**: Arbora, the engine, the fleet connectors and the cluster workloads each have a service signal. Rows: `ARBORA-MONITORING-R020`.
- **FR-021**: The heal class restart_same_digest restarts one workload and returns a receipt. Rows: `ARBORA-MONITORING-R021`.
- **FR-022**: The heal class clear_tmp_older_than_24h removes only old files under declared paths. Rows: `ARBORA-MONITORING-R022`.
- **FR-023**: The heal class rerun_failed_cronjob reruns one failed scheduled job once. Rows: `ARBORA-MONITORING-R023`.
- **FR-024**: The heal class defect_file opens a defect for a code-caused failure. Rows: `ARBORA-MONITORING-R024`.
- **FR-025**: Every other fix goes through the governed action door. Rows: `ARBORA-MONITORING-R025`.
- **FR-026**: A heal is verified through the lgtm connector before the case resolves. Rows: `ARBORA-MONITORING-R026`.
- **FR-027**: A heal rolls back only when its playbook declares it reversible. Rows: `ARBORA-MONITORING-R027`.
- **FR-028**: A weekly standing schedule runs the quality review. Rows: `ARBORA-MONITORING-R028`.
- **FR-029**: A daily standing schedule sends the digest. Rows: `ARBORA-MONITORING-R029`.
- **FR-030**: When the engine is unavailable, arbora reports the fault in its heartbeat and the dead-man notifier tells the owner. Rows: `ARBORA-MONITORING-R030`.
- **FR-031**: A heal target resolves from the inventory and never from alert labels alone. Rows: `ARBORA-MONITORING-R031`.
- **FR-032**: Evidence and notices are redacted, and escalations carry the agent summary and citations only. Rows: `ARBORA-MONITORING-R032`.
- **FR-033**: Arbora silences and acknowledges only through the connector guard. Rows: `ARBORA-MONITORING-R033`.
- **FR-034**: A missing governed door escalates the case with a named refusal. Rows: `ARBORA-MONITORING-R034`.
- **FR-035**: A refired alert reopens the resolved case, within the engine reopen bound, or starts a new one, as the engine decides. Rows: `ARBORA-MONITORING-R035`.
- **FR-036**: A paused, overdue or missing schedule is a blind-class event. Rows: `ARBORA-MONITORING-R036`.
- **FR-0037**: An agent decides every alert before anything reaches the owner. Rows: `ARBORA-MONITORING-R037`.
- **FR-0038**: Triage has a deadline, and a missed deadline escalates the case marked untriaged. Rows: `ARBORA-MONITORING-R038`.
- **FR-0039**: An escalation is a question the owner can answer: what happened, what is proposed, yes or no. Rows: `ARBORA-MONITORING-R039`.
- **FR-0040**: A Yes is the owner's approval of exactly one plan, once, within 30 minutes, from the owner's chat identity only. Rows: `ARBORA-MONITORING-R040`.
- **FR-0041**: One dead-man notice is the only message that bypasses the agent, and it says the triage path is down. Rows: `ARBORA-MONITORING-R041`.
- **FR-0042**: After an action runs, a follow-up reports the outcome and how to undo it; the undo needs its own Yes. Rows: `ARBORA-MONITORING-R042`.

## Success Criteria

- **SC-001**: A latched engine storage fault reaches a stored event inside 1 minute of the alert. The owner hears of a critical alert within 5 minutes through arbora's messaging, decided or untriaged, and with the triage path down the dead-man notice arrives within 15 minutes. Rows: `ARBORA-MONITORING-R001`, `ARBORA-MONITORING-R038`, `ARBORA-MONITORING-R041`.
- **SC-002**: One root cause produces at most one escalation message per level per 60 minutes. Rows: `ARBORA-MONITORING-R011`.
- **SC-003**: No write reaches a host or workload without an approved governed action, except the closed low-risk list. Rows: `ARBORA-MONITORING-R009`, `ARBORA-MONITORING-R010`.
- **SC-004**: While arbora runs, a silent alert path is reported within 15 minutes of the last beat; with arbora down, the dead-man notifier reports it. Rows: `ARBORA-MONITORING-R004`, `ARBORA-MONITORING-R041`, `ARBORA-MONITORING-R036`.

## Assumptions

- The metrics store and the alert manager stay the sources of alerts; arbora does not replace them.
- Medulla serves the triage-case methods before the cutover; until then the pull job keeps events.
- The telemetry connector serves bounded query tools (`CONN-LGTM-MCP-TELEMETRY`).

## Traceability

| Label | Rows | Design section | Test ID | Evidence |
|---|---|---|---|---|
| FR-001 | `ARBORA-MONITORING-R001` | Phase 1 | T-001, T-002, T-063, T-064 | |
| FR-002 | `ARBORA-MONITORING-R002` | Phase 1 | T-003, T-004 | |
| FR-003 | `ARBORA-MONITORING-R003` | Phase 1 | T-005, T-006 | |
| FR-004 | `ARBORA-MONITORING-R004` | Phase 1 | T-007, T-008, T-009, T-065, T-066, T-067 | |
| FR-005 | `ARBORA-MONITORING-R005` | Phase 1 | T-010, T-011, T-068 | |
| FR-006 | `ARBORA-MONITORING-R006` | Phase 1 | T-012, T-013 | |
| FR-007 | `ARBORA-MONITORING-R007` | Phase 1 | T-014, T-015 | |
| FR-008 | `ARBORA-MONITORING-R008` | Phase 1 | T-016, T-017, T-018, T-069, T-070 | |
| FR-009 | `ARBORA-MONITORING-R009` | Phase 1 | T-019, T-020, T-071 | |
| FR-010 | `ARBORA-MONITORING-R010` | Phase 1 | T-023, T-072, T-073, T-074, T-075, T-076 | |
| FR-011 | `ARBORA-MONITORING-R011` | Phase 1 | T-025, T-077, T-078, T-079, T-080, T-081 | |
| FR-012 | `ARBORA-MONITORING-R012` | Phase 1 | T-082, T-083 | |
| FR-013 | `ARBORA-MONITORING-R013` | Phase 1 | T-029, T-030, T-084 | |
| FR-014 | `ARBORA-MONITORING-R014` | Phase 1 | T-031, T-032, T-033, T-085 | |
| FR-015 | `ARBORA-MONITORING-R015` | Phase 1 | T-034, T-035 | |
| FR-016 | `ARBORA-MONITORING-R016` | Phase 1 | T-036, T-037, T-086, T-087 | |
| FR-017 | `ARBORA-MONITORING-R017` | Phase 1 | T-038, T-039 | |
| FR-018 | `ARBORA-MONITORING-R018` | Phase 1 | T-040, T-041 | |
| FR-019 | `ARBORA-MONITORING-R019` | Phase 1 | T-042, T-043 | |
| FR-020 | `ARBORA-MONITORING-R020` | Phase 1 | T-044, T-045 | |
| FR-021 | `ARBORA-MONITORING-R021` | Phase 1 | T-046, T-047, T-088, T-089 | |
| FR-022 | `ARBORA-MONITORING-R022` | Phase 1 | T-049, T-090, T-091, T-092 | |
| FR-023 | `ARBORA-MONITORING-R023` | Phase 1 | T-050, T-051, T-093, T-094 | |
| FR-024 | `ARBORA-MONITORING-R024` | Phase 1 | T-052, T-053 | |
| FR-025 | `ARBORA-MONITORING-R025` | Phase 1 | T-054, T-055 | |
| FR-026 | `ARBORA-MONITORING-R026` | Phase 1 | T-057, T-095, T-096 | |
| FR-027 | `ARBORA-MONITORING-R027` | Phase 1 | T-058, T-059, T-097 | |
| FR-028 | `ARBORA-MONITORING-R028` | Phase 1 | T-060, T-098 | |
| FR-029 | `ARBORA-MONITORING-R029` | Phase 1 | T-061, T-062, T-099, T-100 | |
| FR-030 | `ARBORA-MONITORING-R030` | Phase 1 | T-101, T-102 | |
| FR-031 | `ARBORA-MONITORING-R031` | Phase 1 | T-103, T-104, T-105 | |
| FR-032 | `ARBORA-MONITORING-R032` | Phase 1 | T-106, T-107 | |
| FR-033 | `ARBORA-MONITORING-R033` | Phase 1 | T-108, T-109, T-110 | |
| FR-034 | `ARBORA-MONITORING-R034` | Phase 1 | T-111, T-112 | |
| FR-035 | `ARBORA-MONITORING-R035` | Phase 1 | T-113, T-114, T-118 | |
| FR-036 | `ARBORA-MONITORING-R036` | Phase 1 | T-115, T-116, T-117 | |
| FR-0037 | `ARBORA-MONITORING-R037` | Phase 1 | T-119, T-120, T-121, T-122 | |
| FR-0038 | `ARBORA-MONITORING-R038` | Phase 1 | T-123, T-124, T-125, T-126 | |
| FR-0039 | `ARBORA-MONITORING-R039` | Phase 1 | T-127, T-128 | |
| FR-0040 | `ARBORA-MONITORING-R040` | Phase 1 | T-129, T-130, T-131, T-132, T-133, T-134, T-135, T-136 | |
| FR-0041 | `ARBORA-MONITORING-R041` | Phase 1 | T-137, T-138, T-139 | |
| FR-0042 | `ARBORA-MONITORING-R042` | Phase 1 | T-140, T-141, T-142 | |
