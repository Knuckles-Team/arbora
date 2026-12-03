# Contract — conversation fork

Provider: arbora ARBORA-A2A-R001.3.2
Consumer: overstory OVERSTORY-APPS-R051.1
Consumer: overstory OVERSTORY-APPS-R051.2
Consumer: overstory OVERSTORY-APPS-R051.3
Consumer: overstory OVERSTORY-APPS-R051.4

## Wire shape

- `chats.fork` takes `source_context_id`, `source_turn_id`, `source_revision`, `preview_digest`, `edited_text` and `idempotency_key` and returns `{context_id, lineage, run_id}`; `chats.fork.get` returns the same record for an owned context.

## Refusal codes

- `STALE_REVISION`, `FORK_PREFIX_UNSUPPORTED`, `FORK_SOURCE_NOT_OWN_USER_TURN`, `IDEMPOTENCY_CONFLICT`; a foreign context answers `NOT_FOUND`.

## Authoritative types

The fork record `{context_id, lineage {source_context_id, source_turn_id, source_revision}, run_id}`.

## Test vectors

`tests/a2a/test_conversation_fork.py`.
