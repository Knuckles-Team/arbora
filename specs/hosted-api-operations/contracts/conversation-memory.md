# Conversation memory

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-DECISION-ENGINE-R651.11`, `MEDULLA-DECISION-ENGINE-R651.12`, `MEDULLA-DECISION-ENGINE-R651.13`, `MEDULLA-DECISION-ENGINE-R617.10`, `MEDULLA-DECISION-ENGINE-R617.11` and `MEDULLA-DECISION-ENGINE-R617.12` in the medulla repository, and `ARBORA-OPS-R897.11` and `ARBORA-OPS-R897.12` in this repository.

Provider: medulla MEDULLA-DECISION-ENGINE-R617.10
Provider: medulla MEDULLA-DECISION-ENGINE-R617.11
Provider: medulla MEDULLA-DECISION-ENGINE-R617.12
Provider: medulla MEDULLA-DECISION-ENGINE-R651.11
Provider: medulla MEDULLA-DECISION-ENGINE-R651.12
Provider: medulla MEDULLA-DECISION-ENGINE-R651.13
Consumer: arbora ARBORA-OPS-R897.11
Consumer: arbora ARBORA-OPS-R897.12

## Wire shape

The engine puts one task on the queue `memory.derive` for each conversation, subject and observer of a stored turn. Arbora claims the task, reads its input and answers with claims that cite turn ids. The engine keeps the turns, the claims, the members of a conversation and the memory scopes. Arbora reads the scopes of the caller and shares a turn by name.

## Refusal codes

Arbora forwards the engine's stable refusal code unchanged: `DERIVE_CONCLUSION_LIMIT`, `DERIVE_ORDER_HELD`, `DERIVE_BACKLOG_FULL`, `PARTICIPANT_NOT_VISIBLE` and `SCOPE_NOT_VISIBLE`.

## Authoritative types

- The engine's `ParticipantOp`, `ParticipantReadOp`, `MemoryScope` and the task of the queue `memory.derive`.
- `arbora/api/ops/participants.py`, and `arbora/fleet/turn_conclusions.py` (planned).

## Test vectors

- `tests/api/test_turn_conclusions_real_engine.py` and `tests/api/test_shared_turns_real_engine.py` (planned).

## Owner rows

- Medulla: `MEDULLA-DECISION-ENGINE-R651.11`, `MEDULLA-DECISION-ENGINE-R651.12`, `MEDULLA-DECISION-ENGINE-R651.13`, `MEDULLA-DECISION-ENGINE-R617.10`, `MEDULLA-DECISION-ENGINE-R617.11` and `MEDULLA-DECISION-ENGINE-R617.12`.
- Arbora: `ARBORA-OPS-R897.11` and `ARBORA-OPS-R897.12`.
