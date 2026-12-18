# ARBORA-INGRESS — Research

Governing plan: [plan.md](plan.md). This file holds the readiness record.

## Grounding

- Entry point: `arbora/deployment/cli.py:304` (`main`) dispatches to `_run_environments` at `arbora/deployment/cli.py:238` and `_run_generate` at `arbora/deployment/cli.py:221`.
- Profile model: `arbora/api/domain/deployment/public_ingress_identity.py:66` (`PublicIngressProfile`) and the parser at `arbora/api/domain/deployment/public_ingress_identity.py:253`.
- Legacy route: `arbora/api/domain/deployment/public_ingress_identity.py:115` (`legacy_redirect_route`) and the 90-day check at `arbora/api/domain/deployment/public_ingress_identity.py:237`.
- Profile loader: `arbora/api/domain/deployment/genesis_environments.py:930` (`load_environment_profile`) calls `_profile_from_mapping` at `arbora/api/domain/deployment/genesis_environments.py:862`.
- Render: `arbora/api/domain/deployment/genesis_environments.py:1352` (`profile_summary`) emits the redacted profile and the legacy route.
- Config: `arbora/deployment/config_generator.py:443` writes the origin as `WEBUI_ORIGIN`; `arbora/core/settings.py:398` declares `webui_origin`.
- Browser boundary: `arbora/mcp_server/browser_composition.py:115` reads `settings.webui_origin`.
- Probe: `scripts/identity_probe.py` is owned by `ARBORA-IDENTITY-R024`; `tests/qualification/identity/test_cutover_probe.py:88` drives it.
- Store: none; `arbora/deployment/config_generator.py:474` (`write_config`) writes one rendered file.
- Existing rows: `ARBORA-IDENTITY-R024`.
- Cross-repo rows: none. `ARBORA-INGRESS-R001` places provisioning of the secret store and provider client outside this repository.

## Assumptions

- A-1: The profile has no default domain or provider. Status: resolved-by-fact `arbora/api/domain/deployment/public_ingress_identity.py:66`. Decision: an omitted key refuses at load time.
- A-2: Profile refusals carry no upper-snake code except one. Status: decided D-1. Decision: `PublicIngressProfileError` names the key, and only the 90-day check names `LEGACY_REDIRECT_TOO_LONG`.
- A-3: The runtime reads the origin under one name. Status: resolved-by-fact `arbora/deployment/config_generator.py:443`. Decision: the generator writes `WEBUI_ORIGIN`, which `webui_origin` reads.

## Gap sweep

- crud: n/a: the change renders configuration and keeps no record
- consumers: ARBORA-INGRESS-R001.2
- config: ARBORA-INGRESS-R001.2
- docs: n/a: quickstart.md documents the commands and no row adds a document
- observability: ARBORA-INGRESS-R001.4
- security-privacy: ARBORA-INGRESS-R001.1
- performance: n/a: the render runs once per operator command
- deploy: ARBORA-INGRESS-R001.3
- non-goals: n/a: provisioning of the secret store and the provider client stays outside arbora

## Contradictions

- same-repo: C-1, C-2
- cross-repo-index: none found; no other repository owns the ingress profile
- constitution: none found; the profile holds references, never secret values
- ecosystem-boundaries: none found; arbora owns its configuration, and provisioning runs outside this repository
- C-1: The rows cited `arbora/deployment/` modules and stale lines, but the code lives under `arbora/api/domain/deployment/`. Resolution: resolved ARBORA-INGRESS-R001.1.
- C-2: `ARBORA-INGRESS-R001.2` said the render emits `identity.public_origin`, but the generator writes `WEBUI_ORIGIN`. Resolution: resolved ARBORA-INGRESS-R001.2.

## Decisions

- D-1: A Refuses clause names only upper-snake codes. The rows name `PublicIngressProfileError` in prose, and `ARBORA-INGRESS-R001.3` names `LEGACY_REDIRECT_TOO_LONG`.
- D-2: The row keeps the target that errors never hold a secret value. The echo in the TLS reference refusal and the vacuous leak test are code defects for the owner.
- D-3: `generate` stays origin-only. The full profile view stays in `environments show`.
- D-4: The loader owns the date bound, so the route omission after the date matters only for a profile loaded earlier.
- D-5: The probe stays at three checks. The sign-in and tool listing belong to `ARBORA-IDENTITY-R024`.

## Alternatives

- A default public domain in the profile. Rejected: a missing key must refuse, not fill a default.
- A permanent redirect from the prior hostname. Rejected: the window must end within 90 days.
- A probe that signs in through the provider in the source test. Rejected: the live sign-in belongs to `ARBORA-IDENTITY-R024`.

## Review

- Author: spec-readiness author agent ARB-B
- Reviewer: spec-readiness reviewer agent ARB-B-REV
- R-1: R001.1 claimed errors never hold a secret value, but the tls_secret_ref refusal echoes the offered text (public_ingress_identity.py:196). The leak test accepts a well-formed reference and so proves nothing. Closed by: ARBORA-INGRESS-R001.1 | decided D-2
- R-2: R001.2 said the renderer emits all four values and the origin comes from the profile. `generate` writes only WEBUI_ORIGIN, taken from the dev or prod environment profile (config_generator.py:437). Closed by: ARBORA-INGRESS-R001.2 | decided D-3
- R-3: R001.3 said the render omits the route after the date, but the loader refuses a past date first (public_ingress_identity.py:230), and LEGACY_REDIRECT_TOO_LONG is message text raised at load. Closed by: ARBORA-INGRESS-R001.3 | decided D-4
- R-4: R001 rollup said the probe asserts MCP and REST answers. The probe checks discovery, key set and a session-less refusal only (identity_probe.py:47). Closed by: ARBORA-INGRESS-R001.4 | decided D-5
- R-5: R001.1 omitted the required keys version, legacy_hostname and legacy_redirect_until (public_ingress_identity.py:43). Closed by: ARBORA-INGRESS-R001.1 | decided D-1
- R-6: Checked cites for cli.py:304, :238, :221, genesis_environments.py:862, :930, :1352, config_generator.py:443, :474, browser_composition.py:115 and settings.py:398. All real. Closed by: ARBORA-INGRESS-R001.2 | decided D-1
