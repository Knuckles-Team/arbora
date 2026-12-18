# Alert case and governed action seam

Seam between `ARBORA-MONITORING` and Medulla. Owner rows: `MEDULLA-DECISION-ENGINE-R704` in the medulla repository (children for the `AlertCase` machine and heal execution are filed by the medulla native monitoring spec; their ids are not fixed yet) and `ARBORA-MONITORING-R006` in this repository.

Provider: medulla MEDULLA-DECISION-ENGINE-R704
Consumer: arbora ARBORA-MONITORING-R006

## Wire shape

Arbora sends one stored event (fingerprint, playbook, affected, cause hint, domain, severity, status) to the engine triage-case method. The engine answers with the case id, the case state, the root cause key and whether the event was attached. Arbora reads the case and writes evidence findings. Arbora asks for a governed action of kind `playbook.heal` by case id and parameter digest. The engine owns the states `Received`, `Suppressed`, `Open`, `Investigating`, `Proposed`, `AwaitingApproval`, `Remediating`, `Verifying`, `Resolved`, `Escalated` and `Closed`.

## Refusal codes

- `CASE_DUPLICATE_ATTACHED`: the event joined a live case; no page.
- `CASE_RATE_LIMITED`: the source or root cause budget is spent.
- `CASE_TRANSITION_REFUSED`: the pair of state and event is illegal; the engine names machine, from and event.
- `PLAYBOOK_EVALUATE_ONLY`: an execute request on the evaluate-only triage family.

Arbora keeps the engine code unchanged. A release without the methods refuses `UNAVAILABLE` naming the method.

## Authoritative types

- Medulla playbook and correlation types of `MEDULLA-DECISION-ENGINE-R704.1`.
- Medulla governed action record (parked rows on the governed actions branch).

## Test vectors

- `tests/monitoring/test_cases.py::test_event_is_admitted_through_the_engine_only`.
- `tests/monitoring/test_remediation.py::test_write_without_an_approved_action_is_refused`.
