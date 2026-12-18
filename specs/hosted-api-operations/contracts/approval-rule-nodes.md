# Approval rule nodes

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-BUSINESS-OPS-R004` in the medulla repository, and `ARBORA-OPS-R918.8` in this repository.

Provider: medulla MEDULLA-BUSINESS-OPS-R004
Consumer: arbora ARBORA-OPS-R918.8

## Wire shape

The engine answers an approval gate from the `ApprovalRule` nodes of the tenant graph. A node names its operation in `approvalActionKind` and carries the role, quorum, gate class and expiry; a node whose `approvalActionKind` is blank is read as no rule. Arbora also stores `ruleActionKind` and the machine state `rule_state` on the node, which the engine ignores.

## Refusal codes

- `unresolved`: no rule answers the operation; arbora then applies the strict default gate.

## Authoritative types

- Medulla `ApprovalRule::from_node` and `ApprovalGateResolve`.
- `arbora/api/invoke/approval_rules.py`: `rule_properties`, `stripped_properties`.

## Test vectors

- `tests/api/test_single_person_approvals.py::test_the_first_start_seeds_the_gated_operations`.
- `tests/api/test_approval_rule_machine.py::test_a_removed_rule_is_never_reseeded`.
