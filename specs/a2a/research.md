# Research: A2A

## ARBORA-A2A-R001.3.1: fork a conversation

- Turn identity: the source turn is the task id the conversation storage issued for that turn. Authorship is read from the stored first message of the turn, never from an index, a cached id or a text match.
- Revision: the source revision is a digest of the task ids, states and history lengths of the conversation. The preview digest covers the context, the turn, the revision and the retained turn ids. A mismatch of either refuses `STALE_REVISION`.
- Prefix: only completed text user and assistant pairs strictly before the source turn are kept; anything else refuses `FORK_PREFIX_UNSUPPORTED`. The source context is never changed.
- Idempotency: one key binds one exact source and edit (`IDEMPOTENCY_CONFLICT` otherwise). The new task ids derive from the key, so a retry rewrites nothing.
- Lineage: a fork record holds the lineage pointer and moves along an explicit machine (`admitted`, `seeded`, `started`); a retry resumes from the stored state.
- Run: the run id is the task id of the edited turn, handed to the SDK worker through the broker of the mounted application, so a fork starts exactly one run.
- Layering: the operation lives in `arbora.api.ops` and the host side (storage and broker binding) in `arbora.a2a`, so the unit layers keep their direction.

## Grounding

- Retained revisions: the engine keeps the last 64 immutable revisions of a run checkpoint but serves only the head (`arbora/a2a/checkpoint.py:112`, row `ARBORA-A2A-R028`); older revisions are served and forked by rows `ARBORA-A2A-R028` and `ARBORA-A2A-R029`.
- Approval wait: `BrokerApprovalWaiter.decided` (`arbora/api/domain/processes/run_ports.py:37`) reads the approval record once a second while the run holds its lease, row `ARBORA-A2A-R030`.
- Signed resume: `confirm_dispatch` (`arbora/a2a/confirm.py:194`) verifies a detached signature and consumes a grant once, row `ARBORA-A2A-R005.2.5`.
- Tool-task receipt: `mark_effect_started` (`arbora/work_items.py:326`) is bound for tool tasks only, row `ARBORA-A2A-R002.2.3.4`.
- Conversation fork: the record machine of `arbora/api/ops/chats_fork.py:44`, row `ARBORA-A2A-R001.3.1`.

## Assumptions

- A-1: The engine and harness rows named in `spec.md` land before the rows here leave SPECIFIED. Status: decided D-1. Decision: the seams are written in `contracts/` and each row stays SPECIFIED until its provider row exists.
- A-2: A suspended run can be a deferred WorkItem, because the engine holds a deferred item until its time. Status: resolved-by-fact `arbora/work_items.py:387`. Decision: the interrupt record plus a deferral to the deadline replaces the polling hold.

## Decisions

- D-1: Seams are hand-written contracts naming the provider row on both sides, and cross-repository rows are cited in contracts and in the Outcome text rather than in `Depends:`, because the readiness checker resolves only same-repository and listed prefixes.
- D-2: No new engine item state `suspended`: the existing deferral already holds an item, so a new state would add an engine wire change for no behaviour.

## Gap sweep

- crud: ARBORA-A2A-R029
- consumers: ARBORA-A2A-R028
- config: n/a: the rows add no setting and read no configuration key
- docs: ARBORA-A2A-R030
- observability: ARBORA-A2A-R028
- security-privacy: ARBORA-A2A-R030
- performance: ARBORA-A2A-R028
- deploy: n/a: no deployment change; the operations register with the pin
- non-goals: n/a: graph branches for graph side effects, the person-initiated pause and retry policy stay out

## Contradictions

- same-repo: C-1 `ARBORA-A2A-R001.2` says the checkpoint resume stays open under that parent. Resolution: resolved ARBORA-A2A-R028, since this spec adds revisions and the effect journal beside it and leaves the parent text unchanged.
- cross-repo-index: none found; the provider rows are cited in `contracts/` by id and are written in the engine and harness repositories.
- constitution: none found; every operation serves through the registry and the one `invoke` chokepoint.
- ecosystem-boundaries: none found; the engine owns revisions and receipts, the harness owns the restore, and arbora owns serving, approval and the lease release.

## Alternatives

- A specialist graph runtime offers time travel by checkpoint id and a node that interrupts with a payload and resumes with a value, and it re-runs the interrupted node from its beginning on resume, so effects before the interrupt in that node run again. Rejected: our design journals each effect before it runs, so a resume never repeats it, at the cost of one extra engine call per effect bounded at 3 ms p95.
- A polling process per waiting run. Rejected: it holds a lease and a poll loop per run, while a deferral costs nothing per second for 1,000 waiting runs.
- A journal in the host's own store. Rejected: a restart on another replica could not read it.
- Arbora parses the checkpoint content for the fork preview or asks the harness for a new function. Rejected: the preview is built from the revision list and the plan's task list, and the snapshot content stays opaque to arbora.
- Targets are derived from the provider rows: a read adds at most the 15 ms door overhead to the engine time, a listing of 64 revisions is bounded by the engine's 10 ms listing target plus the door, and a fork is bounded by the engine's 20 ms fork plus the harness restore. Rejected: tighter numbers without a measurement, since a measurement on this platform replaces them.

## Review

- Author: spec author agent F
- Reviewer: pending independent read
- R-1: each row needs an author-independent read against the implementation-ready table before landing. Closed by: ARBORA-A2A-R028

## The agent graph and what the earlier one did

An earlier graph of agents lived in the run loop and was removed. Its behaviour was read again before the rows from `ARBORA-A2A-R043` on were written.

| Earlier behaviour | Now |
|---|---|
| Each step had its own agent, tools and model | Kept: `ARBORA-A2A-R043`, `ARBORA-A2A-R043.9` |
| Steps ran in rounds, and results went to the next round | Changed: a step starts as soon as the ones it needs have ended, `ARBORA-A2A-R043` |
| A large result was shortened by a model | Changed: the cut is said, and the whole stays readable, `ARBORA-A2A-R043` |
| A failed agent was tried again | Kept with a bound: only when nothing was changed, `ARBORA-A2A-R043.6` |
| An agent that kept failing was no longer called | Kept: `ARBORA-A2A-R043.7` |
| A result was checked and sent back | Kept: `ARBORA-A2A-R043.8` |
| A finished step was not repeated after a restart | Kept: `ARBORA-CAPACITY-R756.2` |
| An agent of another host did a step | Kept: `ARBORA-A2A-R042.5` |
| A budget was given to each agent | Changed: one budget for the tree, `ARBORA-A2A-R043.4` |

These parts are left out on purpose:

- **A similar agent takes over for one that failed.** The person would get the work of an agent that nobody chose. The engine may choose again, and the record says so.
- **The planner, the router and their scores in the run loop.** The choice belongs to the engine, so that each door and each front end gets the same one.
- **A store and a lock of the run loop.** The record of the run in the engine is the only one, and it survives a restart.
- **Raw tool results that were added when a model said that it found no data.** Arbora names missing data itself, `ARBORA-A2A-R046.1`.
- **Fixed forms of discussion between agents.** A use case can draw such a graph with ordinary steps.
