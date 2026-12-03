# Contract — deployment placement through the engine decision capability

Provider: medulla MEDULLA-PLACEMENT-R001.2
Provider: medulla MEDULLA-PLACEMENT-R001.3
Provider: medulla MEDULLA-PLACEMENT-R001.4
Provider: medulla MEDULLA-PLACEMENT-R001.7
Provider: medulla MEDULLA-PLACEMENT-R001.12
Provider: medulla MEDULLA-PLACEMENT-R001.13
Provider: medulla MEDULLA-PLACEMENT-R001.14
Provider: medulla MEDULLA-PLACEMENT-R001.15
Provider: medulla MEDULLA-DECISION-ENGINE-R036
Provider: medulla MEDULLA-DECISION-ENGINE-R044
Provider: medulla MEDULLA-DECISION-ENGINE-R046
Provider: medulla MEDULLA-DECISION-ENGINE-R111
Provider: medulla MEDULLA-DECISION-ENGINE-R814.8
Consumer: arbora ARBORA-DEPLOY-R013.4
Consumer: arbora ARBORA-DEPLOY-R017
Consumer: arbora ARBORA-DEPLOY-R017.1
Consumer: arbora ARBORA-DEPLOY-R017.2
Consumer: arbora ARBORA-DEPLOY-R017.5
Consumer: arbora ARBORA-DEPLOY-R017.17
Consumer: arbora ARBORA-DEPLOY-R017.19
Consumer: arbora ARBORA-DEPLOY-R017.20
Consumer: arbora ARBORA-DEPLOY-R020.2
Consumer: arbora ARBORA-DEPLOY-R601

## Wire shape

- Arbora asks the engine one typed Decide question for where a deployment runs and in what order. The engine answers with the placement and the ordered fleet-tool steps; Arbora adds no deployment planner and never reorders or widens the answer.
- Arbora assembles the request from the deployment target matrix and the task (`R017.2`), maps the engine answer to its placement operations (`R017.1`, `R017.19`), actuates a capacity adjustment only from the engine's decision and records the applied-state receipt (`R017.17`).
- Prompts the deployment ships pass the engine blueprint validation before they are applied (`R020.2`).

## Refusal codes

- The engine's own refusal code is served unchanged. While the engine or a producer it depends on is unavailable Arbora refuses with `UNAVAILABLE` and applies nothing (`R017.5`).

## Authoritative types

The Decide request, the placement answer and the blueprint validation result are the engine's generated types; Arbora imports them and defines none.

## Test vectors

`tests/deployment/` holds the placement mapping, request assembly and unavailable-producer cases for the rows above.
