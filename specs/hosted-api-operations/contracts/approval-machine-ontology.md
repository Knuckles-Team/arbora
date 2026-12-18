# Approval machine ontology

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-ORCH-VOCAB-R811` in the medulla repository, and `ARBORA-OPS-R992`, `ARBORA-OPS-R992.2`, `ARBORA-OPS-R993` and `ARBORA-OPS-R993.1` in this repository.

Provider: medulla MEDULLA-ORCH-VOCAB-R811
Consumer: arbora ARBORA-OPS-R992
Consumer: arbora ARBORA-OPS-R992.2
Consumer: arbora ARBORA-OPS-R993
Consumer: arbora ARBORA-OPS-R993.1

## Wire shape

Each approval machine (the approval rule, the tenant seed, the confirmation receipt and the approval item) is declared in `arbora/ontology/state_machines.ttl` as one machine class with one class per state, event, guard and transition. Every class rolls up to the core classes `StateMachine`, `State`, `TerminalState`, `TransitionEvent`, `TransitionGuard` and `Transition`. Arbora declares and checks the classes; the engine reads the core classes only.

## Refusal codes

- `APPROVAL_RULE_TRANSITION_ILLEGAL`, `TENANT_SEED_TRANSITION_ILLEGAL`, `RECEIPT_TRANSITION_ILLEGAL` and `APPROVAL_TRANSITION_ILLEGAL`: an event fired in a state with no edge for it; the stored state does not change.
- `APPROVAL_RULE_STATE_INVALID`: a rule node of the tenant holds no valid `rule_state`; it is neither read nor rewritten.

## Authoritative types

- `arbora/api/invoke/approval_rules.py`: `RuleState`, `RULE_EDGES`, `SeedState`, `SEED_EDGES`.
- `arbora/api/ops/approval_receipts.py`: `ReceiptState`, `RECEIPT_EDGES`.
- `arbora/api/ops/approvals.py`: `ApprovalState`, `APPROVAL_EDGES`.

## Test vectors

- `tests/ontology/test_approval_rule_description.py::test_classes_roll_up_to_the_core_classes`.
- `tests/ontology/test_tenant_seed_description.py::test_classes_roll_up_to_the_core_classes`.
- `tests/ontology/test_approval_receipt_description.py::test_classes_roll_up_to_the_core_classes`.
- `tests/ontology/test_approval_item_description.py::test_classes_roll_up_to_the_core_classes`.
