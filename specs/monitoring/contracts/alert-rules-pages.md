# Alert rules and page route seam

Seam between `ARBORA-MONITORING` and the rule standard. Owner rows: `PIPE-ALERT-RULES-R002.1`, `PIPE-ALERT-RULES-R002.2`, `PIPE-ALERT-RULES-R003.1` and `PIPE-ALERT-RULES-R003.8` in the pipelines repository and `ARBORA-MONITORING-R011` in this repository.

Provider: pipelines PIPE-ALERT-RULES-R003.1
Provider: pipelines PIPE-ALERT-RULES-R002.1
Provider: pipelines PIPE-ALERT-RULES-R002.2
Provider: pipelines PIPE-ALERT-RULES-R003.3
Provider: pipelines PIPE-ALERT-RULES-R003.6
Provider: pipelines PIPE-ALERT-RULES-R003.8
Consumer: arbora ARBORA-MONITORING-R011
Consumer: arbora ARBORA-MONITORING-R017
Consumer: arbora ARBORA-MONITORING-R005
Consumer: arbora ARBORA-MONITORING-R030
Consumer: arbora ARBORA-MONITORING-R038
Consumer: arbora ARBORA-MONITORING-R041

## Wire shape

The alert manager sends every alert to the arbora receiver and to no receiver that messages the owner. The owner hears of a critical alert through arbora's messaging within 5 minutes and of a warning within 15 minutes, decided or untriaged. The one direct message is the dead-man notice, sent by a component outside arbora (`ARBORA-MONITORING-R041`, `PIPE-ALERT-RULES-R003.6`). The weekly review reads the noise constants `NOISE_CONTINUOUS_HOURS`, `NOISE_STORM_COUNT` and `NOISE_WINDOW_HOURS`.

## Refusal codes

- `ALERT_PAGE_CAP_LABEL`: a rule file sets its own page cap; the gate refuses it.

## Authoritative types

- The constants of `pipelines_hooks.alerts.noise`.

## Test vectors

- `tests/monitoring/test_escalation.py::test_cap_never_suppresses_a_new_critical_root_cause`.
