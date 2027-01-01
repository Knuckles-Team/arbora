# ARBORA-MONITORING — Implementation tasks

Governing spec: [spec.md](spec.md). Design: [plan.md](plan.md). Rows: [requirements.md](requirements.md).

Each task line reads `- [ ] T001 [P] [US1] <ID>-R012.4 description`. The task number and the row ID are required.
`[P]` marks a task that may run in parallel. `[US1]` names the user story. Order tasks producer first.

- [ ] T001 [US1] ARBORA-MONITORING-R001 Build and prove: The alert manager delivers to the arbora fleet events door.
- [ ] T002 [US1] ARBORA-MONITORING-R002 Build and prove: Fleet events carry a fingerprint, a playbook, an affected resource and a cause hint.
- [ ] T003 [US1] ARBORA-MONITORING-R003 Build and prove: A five-minute standing job reconciles the alert list with the stored events.
- [ ] T004 [US2] ARBORA-MONITORING-R004 Build and prove: A missing heartbeat from the alert manager is itself an event.
- [ ] T005 [US2] ARBORA-MONITORING-R005 Build and prove: Arbora tells the owner only through its own messaging, and only what the agent escalates.
- [ ] T006 [US3] ARBORA-MONITORING-R006 Build and prove: A stored alert has one durable case in the engine before the door answers.
- [ ] T007 [US3] ARBORA-MONITORING-R007 Build and prove: A durable task leases the alert-triage agent for each open case.
- [ ] T008 [US3] ARBORA-MONITORING-R008 Build and prove: Evidence comes from bounded connector queries and every claim cites its query.
- [ ] T009 [US4] ARBORA-MONITORING-R009 Build and prove: A remediation write exists only as a governed action.
- [ ] T010 [US4] ARBORA-MONITORING-R010 Build and prove: Arbora starts a heal without approval only when the engine answers that the declared low-risk playbook is eligible for the resolved target.
- [ ] T011 [US5] ARBORA-MONITORING-R011 Build and prove: Arbora sends escalation reminders by level and never escalates twice for one root cause on one level.
- [ ] T012 [US5] ARBORA-MONITORING-R012 Build and prove: A closed case yields one outcome that the engine writes; arbora requests it and writes no record.
- [ ] T013 [US6] ARBORA-MONITORING-R013 Build and prove: A five-minute standing schedule runs the reconcile job.
- [ ] T014 [US6] ARBORA-MONITORING-R014 Build and prove: Coverage of the whole lifecycle is data that maps each playbook to its domain.
- [ ] T015 [US2] ARBORA-MONITORING-R015 Build and prove: Arbora reports its own readiness, engine fault and authentication refusal as signals.
- [ ] T016 [US6] ARBORA-MONITORING-R016 Build and prove: Enabling or retiring a host changes its exporter target through a governed change-set.
- [ ] T017 [US6] ARBORA-MONITORING-R017 Build and prove: A weekly review turns outcomes into governed rule changes.
- [ ] T018 [US6] ARBORA-MONITORING-R018 Build and prove: Every enabled inventory host reports disk per filesystem, load per core, memory and out-of-memory kills.
- [ ] T019 [US6] ARBORA-MONITORING-R019 Build and prove: A host without an exporter is raised as a gap and never skipped.
- [ ] T020 [US6] ARBORA-MONITORING-R020 Build and prove: Arbora, the engine, the fleet connectors and the cluster workloads each have a service signal.
- [ ] T021 [US4] ARBORA-MONITORING-R021 Build and prove: The heal class restart_same_digest restarts one workload and returns a receipt.
- [ ] T022 [US4] ARBORA-MONITORING-R022 Build and prove: The heal class clear_tmp_older_than_24h removes only old files under declared paths.
- [ ] T023 [US4] ARBORA-MONITORING-R023 Build and prove: The heal class rerun_failed_cronjob reruns one failed scheduled job once.
- [ ] T024 [US4] ARBORA-MONITORING-R024 Build and prove: The heal class defect_file opens a defect for a code-caused failure.
- [ ] T026 [US4] ARBORA-MONITORING-R026 Build and prove: A heal is verified through the lgtm connector before the case resolves.
- [ ] T027 [US4] ARBORA-MONITORING-R027 Build and prove: A heal rolls back only when its playbook declares it reversible.
- [ ] T028 [US6] ARBORA-MONITORING-R028 Build and prove: A weekly standing schedule runs the quality review.
- [ ] T029 [US6] ARBORA-MONITORING-R029 Build and prove: A daily standing schedule sends the digest.
- [ ] T030 [US2] ARBORA-MONITORING-R030 Build and prove: When the engine is unavailable, arbora reports the fault in its heartbeat and the dead-man notifier tells the owner.
- [ ] T032 [US3] ARBORA-MONITORING-R032 Build and prove: Evidence and notices are redacted, and escalations carry the agent summary and citations only.
- [ ] T033 [US4] ARBORA-MONITORING-R033 Build and prove: Arbora silences and acknowledges only through the connector guard.
- [ ] T034 [US4] ARBORA-MONITORING-R034 Build and prove: A missing governed door escalates the case with a named refusal.
- [ ] T035 [US5] ARBORA-MONITORING-R035 Build and prove: An alert that fires again after its end gets a new case that names the earlier one.
- [ ] T036 [US6] ARBORA-MONITORING-R036 Build and prove: A paused, overdue or missing schedule is a blind-class event.
- [ ] T037 [US1] ARBORA-MONITORING-R001 Run the focused tests, the pre-commit files run and the spec hook; fix every finding.
- [ ] T038 [US5] ARBORA-MONITORING-R037 Build and prove: An agent decides every alert before anything reaches the owner.
- [ ] T039 [US5] ARBORA-MONITORING-R038 Build and prove: Triage has a deadline, and a missed deadline escalates the case marked untriaged.
- [ ] T040 [US5] ARBORA-MONITORING-R039 Build and prove: An escalation is a question the owner can answer: what happened, what is proposed, yes or no.
- [ ] T041 [US5] ARBORA-MONITORING-R040 Build and prove: A yes in the chat approves one recoverable step of one plan, once.
- [ ] T042 [US2] ARBORA-MONITORING-R041 Build and prove: One dead-man notice is the only message that bypasses the agent, and it says the triage path is down.
- [ ] T043 [US4] ARBORA-MONITORING-R042 Build and prove: After an action runs, a follow-up reports the outcome and the way back.
- [ ] T044 [US1] ARBORA-MONITORING-R043 Use the alert case of the engine.
- [ ] T045 [US4] ARBORA-MONITORING-R025 Build and prove: Every other fix goes through the governed action door.
- [ ] T046 [US4] ARBORA-MONITORING-R031 Build and prove: A heal target resolves from the inventory and never from alert labels alone.
  - Files: `arbora/monitoring/cases.py`, new: `tests/monitoring/test_cases.py`.
  - Outcome: The test must send two alerts of one cause, a repeat after the end inside and outside the window, and one more than the engine allows.
  - Refusal triggers: CASE_RATE_LIMITED, CASE_TRANSITION_REFUSED, CASE_REOPEN_EXHAUSTED.
  - Accept: `pytest tests/monitoring/test_cases.py::test_two_alerts_of_one_cause_share_one_case -q`.
