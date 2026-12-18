# Alert case and governed action seam

Seam between `ARBORA-MONITORING` and Medulla. Owner rows: `MEDULLA-DECISION-ENGINE-R704` in the medulla repository (children `MEDULLA-DECISION-ENGINE-R704.12` to `R704.18` for heal execution, inventory targets and the declared policy, and `MEDULLA-DECISION-ENGINE-R911.1` to `R911.8` for the `AlertCase` machine, its case record, its timeout, acknowledge, close, age-out and bounded reopen events, and the read lookup `case_exists_nonterminal`) and `ARBORA-MONITORING-R006` in this repository.

Provider: medulla MEDULLA-DECISION-ENGINE-R704
Provider: medulla MEDULLA-DECISION-ENGINE-R911.8
Provider: medulla MEDULLA-DECISION-ENGINE-R704.13
Provider: medulla MEDULLA-DECISION-ENGINE-R704.15
Provider: medulla MEDULLA-DECISION-ENGINE-R704.16
Provider: medulla MEDULLA-DECISION-ENGINE-R704.17
Provider: medulla MEDULLA-DECISION-ENGINE-R704.18
Provider: medulla MEDULLA-DECISION-ENGINE-R911.1
Provider: medulla MEDULLA-DECISION-ENGINE-R911.3
Provider: medulla MEDULLA-DECISION-ENGINE-R911.4
Provider: medulla MEDULLA-DECISION-ENGINE-R911.6
Provider: medulla MEDULLA-DECISION-ENGINE-R911.7
Provider: medulla MEDULLA-ORCH-VOCAB-R821
Consumer: arbora ARBORA-MONITORING-R006
Consumer: arbora ARBORA-MONITORING-R009
Consumer: arbora ARBORA-MONITORING-R010
Consumer: arbora ARBORA-MONITORING-R012
Consumer: arbora ARBORA-MONITORING-R026
Consumer: arbora ARBORA-MONITORING-R035
Consumer: arbora ARBORA-MONITORING-R033

## Wire shape

Arbora sends one stored event (fingerprint, playbook, affected, cause hint, domain, severity, status) to the engine triage-case method. The engine answers with the case id, the case state, the root cause key and whether the event was attached. Arbora reads the case and writes evidence findings. Arbora asks for a governed action of kind `playbook.heal` by case id and parameter digest. Arbora asks the engine to close a case and reads the `AlertOutcome`; it writes none. Cross-repo: the governed door rows are `MEDULLA-ORCH-VOCAB-R821` and `ARBORA-OPS-R997` on the governed actions branch. The engine owns `AlertOutcome` and the page limits (`alert.page_interval_secs`, `alert.tenant_pages_per_hour`) and the reopen window (`case.reopen_window_secs`, default 1800). A governed playbook declaration (`playbook.declare`, `MEDULLA-DECISION-ENGINE-R704.13`) holds the effect class, `auto_approve` and `data_bearing`. The engine owns the states `Received`, `Suppressed`, `Open`, `Investigating`, `Proposed`, `AwaitingApproval`, `Remediating`, `Verifying`, `Resolved`, `Escalated` and `Closed`.

## Refusal codes

- `CASE_DUPLICATE_ATTACHED`: the event joined a live case; no page.
- `CASE_RATE_LIMITED`: the source or root cause budget is spent.
- `CASE_TRANSITION_REFUSED`: the pair of state and event is illegal; the engine names machine, from and event.
- `PLAYBOOK_EVALUATE_ONLY`: an execute request on the evaluate-only triage family.
- `CASE_NOT_AUTO_APPROVABLE`, `CASE_APPROVAL_REQUIRED`, `CASE_ESCALATION_EXHAUSTED`, `CASE_ALREADY_PAGED`: engine codes that arbora passes on unchanged.

Arbora adds these refusals of its own: `HEAL_TARGET_UNKNOWN`, `HEAL_DATA_BEARING`, `HEAL_TARGET_NOT_PINNED`, `HEAL_PATH_NOT_DECLARED`, `GOVERNED_DOOR_UNAVAILABLE`, `SCHEDULE_PROTECTED`, `QUERY_TOOL_NOT_ALLOWED`, `MONITORING_BLIND` and `NOTIFY_PATH_UNAVAILABLE`.

Arbora keeps the engine code unchanged. A release without the methods refuses `UNAVAILABLE` naming the method.

## Authoritative types

- Medulla playbook and correlation types of `MEDULLA-DECISION-ENGINE-R704.1`.
- Medulla governed action record (parked rows on the governed actions branch).

## Test vectors

- `tests/monitoring/test_cases.py::test_event_is_admitted_through_the_engine_only`.
- `tests/monitoring/test_remediation.py::test_write_without_an_approved_action_is_refused`.
