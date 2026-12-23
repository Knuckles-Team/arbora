---
name: graph-research-and-analysis
skill_type: skill
description: >-
  Run hypothesis-driven, scoped research, graph learning, and evaluation in
  Arbora. Use for reproducible multi-source studies, comparative analysis,
  evaluation, feedback, report persistence, or grounded proposals. Not for
  one bounded lookup or cited explanation (use graph-query-and-explanation).
---

# Graph research and analysis

Build an evidence set someone else can rebuild, use the lightest analysis that
answers the question, and keep results and hypotheses apart.

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. The tables name operations by
id. Read the parameters of one with `find(op="<operation id>")` before the first
call, and use the tool its `verb` names. An operation this list does not name may
exist: search with `find(intent="...")`.

## Choose the operation

| Need | Operation |
|---|---|
| Gather from the graph and the web | `retrieval.search`, `retrieval.space`, `research.web`, `query.uql` |
| Compare retrieval methods | `retrieval.evaluation.compare` |
| One report across sources | `query.cross_source_report` |
| Structure and influence in the graph | `eg.compute.PageRank`, `eg.compute.BetweennessCentrality` |
| Effect of an intervention, or a what-if | `eg.query.CausalEstimate`, `eg.query.CausalCounterfactual` |
| Weigh sources by quality | `eg.query.RankByProvenance`, `eg.query.ResolveConflict` |
| Long text beyond one context | `rlm.run` |
| Data quality of a target | `quality.evaluate`, `quality.scores` |
| Impact of a column | `lineage.columns` |
| Market studies | `market.backtest_run`, `market.distribution_shift`, `market.performance` |
| Give feedback on a retrieved document | `retrieval.feedback` |
| Report a wrong or missing fact | `knowledge.flag.raise` |
| Improve the platform from findings | `evolution.proposals.list`, `evolution.proposals.decide`, `evolution.loops.run` |

## Workflow

### 1. Define the question and the test

State the question, the decision it serves, the population, the time window and
what would prove it wrong. Say whether the answer describes, predicts or explains
a cause.

### 2. Gather evidence

Record source, query, time and revision of everything you keep. Look for evidence
against the hypothesis as well. Several independent parts can run as tasks with
`agents.plan_run`.

### 3. Analyse

Start with counts and simple comparisons. Claim a cause only from a stated causal
model. Compare with a baseline, and keep test data out of tuning.

### 4. Report

Give the finding, its evidence, its uncertainty, what contradicts it and how to
repeat it. Store a report only when asked: `memory.files.save` keeps a revisioned
document.

## Guardrails

- A model's own statement is not evidence.
- Do not hide a negative or missing result.
- Do not turn a finding into a change; propose it and let a person decide.
- Bound the search: number of sources, pages, runs and time.
