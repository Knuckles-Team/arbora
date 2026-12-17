# Use-case catalogue — questions (arbora test double)

arbora's hermetic double of the provider's `catalogue/questions.md`: the same
fenced machine-readable blocks, the same field contract
(ORG-CATALOGUE-R012.3), two questions — one native over the engine's own
records, one two-connector with a MISSING join. The provider owns the real
file; the pin bump replaces this double with the pinned version.

## UC-Q1 — Did last night's ingest land, and what does it prove

**Role:** operations lead · **Class:** native

```json
{
 "id": "UC-Q1",
 "title": "Did last night's ingest land, and what does it prove",
 "role": "operations lead",
 "question": "Did last night's ingest land, which runs proved it, and seal the verdict.",
 "class": "native",
 "required_connectors": [],
 "agents": ["arbora/prompts/builtin-fleet-ops"],
 "competency_question": {"query": "runs since last ingest with a proof verdict"},
 "hops": [
  {"node": "medulla-run-trace", "class": "Run", "after": [], "join_state": "EXISTS", "join_ref": "J900"},
  {"node": "medulla-decision-outcomes", "class": "Outcome", "after": [1], "join_state": "EXISTS", "join_ref": "J901"},
  {"node": "medulla-prover", "class": "Claim", "after": [1], "join_state": "EXISTS", "join_ref": "J902"},
  {"node": "medulla-decision-rank", "class": "Decision", "after": [2, 3], "join_state": "EXISTS", "join_ref": "J903"}
 ],
 "actions": [
  {"action": "seal the verdict", "approval": "operator confirms the digest"}
 ],
 "checks": [{"layer": "prover"}],
 "domains": ["engineering"],
 "hop_count": 4,
 "showcase": 0
}
```

## UC-Q2 — A leaked pull request token: what can it reach over the fleet

**Role:** security lead · **Class:** two-connector

```json
{
 "id": "UC-Q2",
 "title": "A leaked pull request token: what can it reach over the fleet",
 "role": "security lead",
 "question": "A deploy token leaked on a pull request: trace it through the fleet and revoke it.",
 "class": "two-connector",
 "required_connectors": ["github-agent", "openbao-mcp"],
 "agents": ["github-agent/prompts/triage-review"],
 "competency_question": {"query": "credentials minted for the leaked token"},
 "hops": [
  {"node": "github-agent", "class": "PullRequest", "after": [], "join_state": "EXISTS", "join_ref": "J910"},
  {"node": "openbao-mcp", "class": "Credential", "after": [1], "join_state": "EXISTS", "join_ref": "J911"},
  {"node": "medulla-prover", "class": "Claim", "after": [2], "join_state": "MISSING", "join_ref": "M-10"}
 ],
 "actions": [
  {"action": "revoke the credential", "approval": "security lead approves the revocation"}
 ],
 "checks": [{"layer": "owl"}],
 "domains": ["security", "identity"],
 "missing": ["M-10"],
 "hop_count": 3,
 "showcase": 0
}
```
## UC-Q3 — Which built-in agent answers this question

**Role:** anyone · **Class:** native

The coverage question of ORG-CATALOGUE-R012.2: every prompt under `arbora/prompts/` is an agent this catalogue names.

```json
{
 "id": "UC-Q3",
 "title": "Which built-in agent answers this question",
 "role": "anyone",
 "question": "Name the out-of-the-box agents and show which of them this catalogue serves.",
 "class": "native",
 "required_connectors": [],
 "competency_question": {
  "query": "built-in agents serving catalogue questions"
 },
 "hops": [
  {
   "node": "arbora-prompts",
   "class": "Census",
   "after": [],
   "join_state": "EXISTS",
   "join_ref": "J920"
  }
 ],
 "actions": [],
 "checks": [],
 "domains": [
  "arbora"
 ],
 "hop_count": 1,
 "showcase": 0,
 "agents": [
  "arbora/prompts/builtin-chief-of-staff",
  "arbora/prompts/builtin-context-steward",
  "arbora/prompts/builtin-deal-scout",
  "arbora/prompts/builtin-dev-copilot",
  "arbora/prompts/builtin-fleet-ops",
  "arbora/prompts/builtin-forge",
  "arbora/prompts/builtin-inbox-triage",
  "arbora/prompts/builtin-job-scout",
  "arbora/prompts/builtin-legal-claims-counsel",
  "arbora/prompts/builtin-life-admin",
  "arbora/prompts/builtin-money-sentinel",
  "arbora/prompts/builtin-privacy-guardian",
  "arbora/prompts/builtin-radar-briefing",
  "arbora/prompts/builtin-rebuild-kit",
  "arbora/prompts/builtin-research-analyst",
  "arbora/prompts/builtin-seller-growth",
  "arbora/prompts/builtin-studio",
  "arbora/prompts/cmdb-trm-01",
  "arbora/prompts/cmdb-trm-02",
  "arbora/prompts/cmdb-trm-03",
  "arbora/prompts/cmdb-trm-04",
  "arbora/prompts/cmdb-trm-05",
  "arbora/prompts/cmdb-trm-06",
  "arbora/prompts/cmdb-trm-07",
  "arbora/prompts/cmdb-trm-08",
  "arbora/prompts/cmdb-trm-09",
  "arbora/prompts/cmdb-trm-10",
  "arbora/prompts/cq-a",
  "arbora/prompts/cq-b",
  "arbora/prompts/cq-c",
  "arbora/prompts/cq-d1",
  "arbora/prompts/cq-d10",
  "arbora/prompts/cq-d2",
  "arbora/prompts/cq-d3",
  "arbora/prompts/cq-d4",
  "arbora/prompts/cq-d5",
  "arbora/prompts/cq-d6",
  "arbora/prompts/cq-d7",
  "arbora/prompts/cq-d8",
  "arbora/prompts/cq-d9",
  "arbora/prompts/delegation-cycle-refused",
  "arbora/prompts/delegation-fan-out",
  "arbora/prompts/delegation-gitlab-servicenow-plane",
  "arbora/prompts/delegation-ordered-dag",
  "arbora/prompts/delegation-plan-persisted",
  "arbora/prompts/incident-triage-system"
 ]
}
```
