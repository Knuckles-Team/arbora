# Research: A2A

## ARBORA-A2A-R001.3.1: fork a conversation

- Turn identity: the source turn is the task id the conversation storage issued for that turn. Authorship is read from the stored first message of the turn, never from an index, a cached id or a text match.
- Revision: the source revision is a digest of the task ids, states and history lengths of the conversation. The preview digest covers the context, the turn, the revision and the retained turn ids. A mismatch of either refuses `STALE_REVISION`.
- Prefix: only completed text user and assistant pairs strictly before the source turn are kept; anything else refuses `FORK_PREFIX_UNSUPPORTED`. The source context is never changed.
- Idempotency: one key binds one exact source and edit (`IDEMPOTENCY_CONFLICT` otherwise). The new task ids derive from the key, so a retry rewrites nothing.
- Lineage: a fork record holds the lineage pointer and moves along an explicit machine (`admitted`, `seeded`, `started`); a retry resumes from the stored state.
- Run: the run id is the task id of the edited turn, handed to the SDK worker through the broker of the mounted application, so a fork starts exactly one run.
- Layering: the operation lives in `arbora.api.ops` and the host side (storage and broker binding) in `arbora.a2a`, so the unit layers keep their direction.
