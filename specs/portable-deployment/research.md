# ARBORA-DEPLOY research

## The endpoint transition preview and the admin effect (ARBORA-DEPLOY-R604.4)

- Unknown: how `inventory.endpoints.transition` returns its own preview, and which effect class it carries.
- Finding: the invoke pipeline answers every plan-gated call with the generic plan reference before the handler runs, so a handler cannot add the current state, next state, violations and digest to that answer. The effect authority rule also requires the console confirmation for an `admin` effect, and the operator command has no console surface.
- Decision: the transition has effect `write` with `confirm=PLAN`. The preview is a read: `inventory.endpoints.check` given the host, service and event returns it, and its `inventory_digest` is a parameter of the transition, so the plan seals the digest the operator saw. The effect journal owns replay by idempotency key.
- Decision: a transition refuses `ROUTING_RULE_BROKEN` only for violations the file did not already carry, so a file with an older violation can still move unrelated entries.

## arbora-city child environment (ARBORA-DEPLOY-R019.5)

- Unknown: whether scrubbing only the demo flag keeps credentials out of an arbora-city child.
- Finding: the child inherited the whole environment of the parent, so any credential, token or client secret set in the operator's shell reached a no-auth process.
- Decision: the child environment is an allow-list of declared names read through the settings accessor, plus the rendered profile, and nothing else. A deny-list by name pattern was rejected because it passes every credential whose name it does not anticipate. The rule is stated in R019.5, which already owns the isolation of arbora-city.

## Grounding

- The manifest functions are `plan_manifest` (arbora/api/domain/deployment/manifest.py:228), `apply_manifest` (arbora/api/domain/deployment/manifest.py:273) and `record_rollout` (arbora/api/domain/deployment/manifest.py:313), rows ARBORA-DEPLOY-POLICY-R001, ARBORA-DEPLOY-POLICY-R002 and ARBORA-DEPLOY-POLICY-R007.
- The governed fleet call is `call_fleet_tool` (arbora/api/domain/fleet/fleet_tool_call.py:70), and the rollback is `deploy_rollback` (arbora/fleet/scaling/fleet_actuator.py:67), row ARBORA-FLEET-R024.12.
- The onboarding pass is `FleetOnboarding.onboard` (arbora/fleet/onboarding.py:513), rows ARBORA-FLEET-R041 and ARBORA-FLEET-R080.
- The provisioning run, its machine, its preflight and its placement question are ARBORA-DEPLOY-R605.1 to ARBORA-DEPLOY-R605.10.
- The container connector applies any Kubernetes object kind on the server side (CONN-CONTAINER-MANAGER-MCP-R014), so the fleet needs no second Kubernetes connector.
- The builder owns the overlap check (SCION-CONNECTOR-BUILDER-R020.9) and the deployment bundle (SCION-CONNECTOR-BUILDER-R013).

## Assumptions

- A-1: One approval can cover a whole rollout. Status: decided D-1. Decision: the approval binds the digest list, so nothing outside it can run.
- A-2: Every connector declares one read call that proves it serves. Status: decided D-2. Decision: the probe comes from the connector declaration; a connector without one is `blocked` in the plan.
- A-3: A reinstalled host keeps its hardware values. Status: decided D-3. Decision: two matching values prove the machine, and the new key follows D-3.
- A-4: A host has one record. Status: resolved-by-fact `MEDULLA-MACHINE-R001`. Decision: no row adds a host list, and each connector record points at the machine.

## Decisions

- D-1: One plan and one approval for each run. The approval binds the exact list, so a changed list needs a new one. A removal of data, an empty start and a restart have their own confirmation.
- D-2: The first wave has one connector, and a later wave has at most five. A bad release then reaches at most five connectors.
- D-3: No key is trusted at first sight. The fingerprint comes from the operator, or from a record that the provisioning step or the host inventory made. A value from the first contact never counts.
- D-4: The rollout, host and rebuild runs are kinds of `ProvisionRun`. The expansion has its own machine, because it waits for a person's release and builds a repository.
- D-5: Remote reach is off unless the host entry allows it.

## Gap sweep

- crud: ARBORA-DEPLOY-R610.1, ARBORA-DEPLOY-R610.2, ARBORA-DEPLOY-R612.1, ARBORA-DEPLOY-R612.2, ARBORA-DEPLOY-R613.2.
- consumers: ARBORA-DEPLOY-R610.4, ARBORA-DEPLOY-R611.5, ARBORA-DEPLOY-R612.6.
- config: ARBORA-DEPLOY-R610.1 (missing settings are named), ARBORA-DEPLOY-R612.4 (`remote_reach`).
- docs: ARBORA-DEPLOY-R610.4 (the packaged deployment skill).
- observability: ARBORA-DEPLOY-R610.2 (one deployment record for each connector), ARBORA-DEPLOY-R611.1 (the state names who acts next).
- security-privacy: ARBORA-DEPLOY-R612.1, ARBORA-DEPLOY-R612.2, ARBORA-DEPLOY-R612.3, ARBORA-DEPLOY-R612.4, ARBORA-DEPLOY-R613.1, ARBORA-DEPLOY-R614.
- performance: ARBORA-DEPLOY-R610.1, ARBORA-DEPLOY-R610.2 (time limits).
- deploy: ARBORA-DEPLOY-R610, ARBORA-DEPLOY-R612, ARBORA-DEPLOY-R613.
- non-goals: n/a: disk wiping, firmware updates and the installation of the operating system stay with a person.

## Contradictions

- same-repo: C-1: `arbora/deployment/provision.py` exists, so a package with the same path cannot be added beside it. Resolution: decided D-6.
- cross-repo-index: none found with the row index of 2026-12-21.
- constitution: none found.
- ecosystem-boundaries: none found; arbora orders the steps and each connector does the work on its system.

- D-6: The new modules of these rows sit beside `manifest.py` in `arbora/api/domain/deployment/`. The package path of ARBORA-DEPLOY-R605.7 needs the same choice when it lands.

## Alternatives

- Deploy each connector with its own operation call. Rejected: there is no common preview, no wave and no rollback of a group.
- Keep a list of connectors in the deployment skill. Rejected: the registry is the list, and a second one gets old.
- Trust the first key of a new host. Rejected: the first contact is the moment when a wrong host can answer.
- Restore a service with an empty store and report it later. Rejected: an empty store looks healthy and hides the loss.
- Let the expansion create the release tag. Rejected: a release is public, so a person starts it.

## Review

- Author: spec writer group hosts.
- Reviewer: independent review lane (spec-red-team), review before merge.
- R-1: A rollout with no probe could call a dead connector good. Closed by: ARBORA-DEPLOY-R610.2
- R-2: A firewall step could close the access of the run. Closed by: ARBORA-DEPLOY-R612.2
- R-3: A rebuild could hide lost data. Closed by: ARBORA-DEPLOY-R613.2
