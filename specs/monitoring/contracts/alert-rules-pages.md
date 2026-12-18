# Alert rules and page route seam

Seam between `ARBORA-MONITORING` and the rule standard. Owner rows: `PIPE-ALERT-RULES-R002.1`, `PIPE-ALERT-RULES-R002.2` and `PIPE-ALERT-RULES-R003.1` in the pipelines repository and `ARBORA-MONITORING-R011` in this repository.

Provider: pipelines PIPE-ALERT-RULES-R003.1
Provider: pipelines PIPE-ALERT-RULES-R002.1
Provider: pipelines PIPE-ALERT-RULES-R002.2
Consumer: arbora ARBORA-MONITORING-R011
Consumer: arbora ARBORA-MONITORING-R017
Consumer: arbora ARBORA-MONITORING-R005
Consumer: arbora ARBORA-MONITORING-R030

## Wire shape

A critical alert reaches the owner within 2 minutes through the alert manager receiver `owner-pager`, with no part for arbora or the engine. The weekly review reads the noise constants `NOISE_CONTINUOUS_HOURS`, `NOISE_STORM_COUNT` and `NOISE_WINDOW_HOURS`.

## Refusal codes

- `ALERT_PAGE_CAP_LABEL`: a rule file sets its own page cap; the gate refuses it.

## Authoritative types

- The constants of `pipelines_hooks.alerts.noise`.

## Test vectors

- `tests/monitoring/test_escalation.py::test_cap_never_suppresses_a_new_critical_root_cause`.
