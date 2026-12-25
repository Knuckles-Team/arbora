# ARBORA-HOST — Research

Governing plan: [plan.md](plan.md). This file holds the readiness record for rows `ARBORA-HOST-R043`, `ARBORA-HOST-R043.1` and `ARBORA-HOST-R044`.

## Grounding

- The web frontend runs in-process as the web UI co-service: `arbora/webui_host/webui_co_service.py:112` (`run_web_ui`), composed by `compose_web_application` (`arbora/webui_host/webui_co_service.py:73`), row `ARBORA-HOST-R007.2.68`.
- The `overstory` extra declares the frontend: `pyproject.toml:113`, row `ARBORA-DEPLOY-R014`; its wheel ships the built bundle as package data.
- The operation API is mounted at `/api/v1`: `arbora/mcp_server/hosted_invocation.py:124`.
- The city page route is `/apps/city` (`OVERSTORY-CITYHOST-R001`, and `arbora/deployment/arbora_city.py:281`).
- The phone app loads a hosted surface only from the door's origin (`UNDERSTORY-SURFACES-R010`) and keeps three surface slots: city, evidence and markets (`UNDERSTORY-SURFACES-R008`).
- `decide_run` (`arbora/agent_runs.py:393`) returns `default_run_plan` and ignores `metadata["run_plan"]`; meristem's `resolve_plan` takes the host's plan unchanged (`MERISTEM-RUN-R019`); medulla's `Decide` owns named plans (`MEDULLA-DECISION-ENGINE-R903`).

## Assumptions

- A-1: The installed frontend may not declare every surface. Status: decided D-1. Decision: the door serves and lists only the surfaces whose route the installed build declares; an evidence page appears once the frontend ships one.
- A-2: Same-origin hosting needs no second web server. Status: resolved-by-fact `arbora/webui_host/webui_co_service.py:73`. Decision: the door mounts the same composed application under two prefixes.
- A-3: the engine serves the `RunPlan` question. Status: open until `MEDULLA-DECISION-ENGINE-R903` is implemented; until then a named run refuses RUN_PLAN_UNKNOWN rather than run the default plan.

## Gap sweep

- crud: n/a: the rows serve reads only
- consumers: ARBORA-HOST-R043.1; ARBORA-HOST-R044 (meristem's run loop consumes the plan)
- config: n/a: the rows reuse the web UI switch and the public base URL
- docs: n/a: the contract documents the paths
- observability: n/a: the pages are served by the existing request logging
- security-privacy: ARBORA-HOST-R043
- performance: n/a: static pages
- deploy: ARBORA-HOST-R043
- non-goals: n/a: new pages are the frontend's rows, not arbora's

## Contradictions

- same-repo: none found against `ARBORA-HOST-R007.2.68`, which keeps the co-service on its own port
- cross-repo-index: none found; the frontend owns the pages (`OVERSTORY-CITYHOST-R001`) and the phone app consumes them
- constitution: none found
- ecosystem-boundaries: none found; arbora is the one door and the frontend keeps what a person sees
- cross-repo (R044): none found; meristem holds no plan catalog (`MERISTEM-RUN-R019`) and medulla owns decisions

## Alternatives

- Let the phone app accept the co-service origin. Rejected: that admits a second origin, which `UNDERSTORY-SURFACES-R010` refuses by design.
- A reverse proxy in front of the door. Rejected: it is a deployment-specific second component; the door already holds the application in-process.
- (R044) Keep a named-plan table in arbora. Rejected: which plan a name selects is a decision, and decisions are medulla's.
