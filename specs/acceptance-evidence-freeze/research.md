# ARBORA-ACCEPTANCE — Research

## Grounding

- Checker entry: `scripts/check_acceptance_evidence.py:195` (`main`) reads each file with `load_status` at line 46.
- Gap rule: `scripts/check_acceptance_evidence.py:112` (`gaps_for_requirement`) and `scripts/check_acceptance_evidence.py:100` (`_missing_kinds_for_commit`).
- Current head: `scripts/check_acceptance_evidence.py:90` takes the last passing `merged_head` entry.
- Review trail: `scripts/check_acceptance_evidence.py:137` (`validate_review_trail`) raises `AcceptanceEvidenceError`.
- Append-only: `scripts/check_acceptance_evidence.py:157` (`evidence_is_append_only`).
- Discovery: `scripts/check_acceptance_evidence.py:185` sorts every `specs/*/status.json`.
- Scenario codes: `arbora/testing/scenario_stack.py:23` to line 40 define the stable scenario codes.
- Scenario refusal: `arbora/testing/scenario_stack.py:52` (`ScenarioRefused`) carries one code and its details.
- Phase gate: `arbora/testing/scenario_stack.py:130` (`require_phase_prerequisite`).
- Stack: `arbora/testing/scenario_stack.py:151` (`ScenarioStack`) and `tests/scenarios/conftest.py`.
- Ephemeral stack: `deploy/ephemeral/compose.yaml` and `tests/scenarios/test_ephemeral_stack.py:59`.
- Nightly schedule: `.github/workflows/ci.yml:17`.
- Cross-repo rows: `MEDULLA-SDLC-R013`, `PIPE-RELEASE-R020`, `MEDULLA-CQ-XSRC-R012` and `OVERSTORY-API-R011.2`.

## Assumptions

- A-1: The checker refuses by raising a typed error with no code. Status: resolved-by-fact `scripts/check_acceptance_evidence.py:61`. Decision: the checker rows write `Refuses: none`.
- A-2: `BUNDLE_NOT_DELIVERED` is a pipelines refusal, not an Arbora one. Status: resolved-by-fact `arbora/testing/scenario_stack.py:28`. Decision: `ARBORA-ACCEPTANCE-R006.1.3` refuses only `PHASE_PREREQUISITE_UNVERIFIED` here.
- A-3: Scenario codes are test-side failures with stable names. Status: resolved-by-fact `arbora/testing/scenario_stack.py:52`. Decision: each scenario row lists its codes under `Refuses:`.

## Gap sweep

- crud: n/a: the checker reads status files and writes nothing
- consumers: ARBORA-ACCEPTANCE-R002
- config: n/a: the checker and scenarios take no configuration beyond their arguments
- docs: n/a: the quickstart describes the checker, and no new guide is added
- observability: ARBORA-ACCEPTANCE-R006.6
- security-privacy: ARBORA-ACCEPTANCE-R006.3
- performance: ARBORA-ACCEPTANCE-R006.5
- deploy: ARBORA-ACCEPTANCE-R006.6
- non-goals: ARBORA-ACCEPTANCE-R001.1

## Contradictions

- same-repo: C-1 to C-3
- cross-repo-index: none found; every cited medulla, meristem, pipelines and overstory row resolves in the index
- constitution: none found; the checker never writes a status, so status stays computed
- ecosystem-boundaries: none found; the release bundle gate stays in pipelines, and Arbora checks only its scenarios
- C-1: `ARBORA-ACCEPTANCE-R001.1` said the checker reuses the public spec checker's kinds, but it defines its own. Resolution: resolved ARBORA-ACCEPTANCE-R001.1; the shape names `ACCEPTABLE_STATES` and `OPERATIONAL_KINDS`.
- C-2: scenario rows called their test modules new, but each module exists. Resolution: resolved ARBORA-ACCEPTANCE-R006.2; the shapes name the existing modules.
- C-3: `ARBORA-ACCEPTANCE-R001.1` had a truncated title. Resolution: resolved ARBORA-ACCEPTANCE-R001.1; the title states the slice.

## Decisions

- D-1: The rollup `ARBORA-ACCEPTANCE-R006.1` names `test_write_retrieve_under_policy_and_trace`, which does not exist. Decision: the rollup test is planned. The children carry the shipped P1 proof, and steps 5 and 6 have no test today.
- D-2: A refusal code without an underscore stays in the row text only. The readiness grammar reads upper-snake codes with an underscore.

## Alternatives

- A checker that writes `ACCEPTED` itself. Rejected: status is computed, and a human auditor flips acceptance.
- Skipping a scenario when a component is absent. Rejected: a skip reads as a pass, so the stack fails instead.
- One shared schema module for both checkers. Rejected: the two scripts answer different questions and stay standalone.

## Review

- Author: spec-readiness author agent ARB-A
- Reviewer: spec-readiness reviewer agent ARB-B
- R-1: Rollup `ARBORA-ACCEPTANCE-R006.1` cited a test that does not exist, and steps 5 and 6 have no test. Closed by: decided D-1
- R-2: `ARBORA-ACCEPTANCE-R006.1.1` and `ARBORA-ACCEPTANCE-R006.1.2` described a meristem run and `RetrievalRound`. The tests use served `memory.read`, a fixture step and a hand-built trace. Closed by: ARBORA-ACCEPTANCE-R006.1.1 and ARBORA-ACCEPTANCE-R006.1.2 (planned parts named)
- R-3: `ARBORA-ACCEPTANCE-R006.5` claimed a loopback medulla server and a meristem run. The stack holds one engine test double. Closed by: ARBORA-ACCEPTANCE-R006.5
- R-4: `ARBORA-ACCEPTANCE-R006.1.3` fixture gate has no caller outside tests, and its second test was mislabelled. Closed by: ARBORA-ACCEPTANCE-R006.1.3
- R-5: Checked R001.1, R002, R003, R004, R005, R006.1.1, R006.1.2, R006.1.3, R006.5, R006.6 (10 of 19 rows, 53 percent, plus every row with a refusal) against file:line. Script anchors, test names and all scenario refusal codes resolve. Closed by: ARBORA-ACCEPTANCE-R001.1
