# Temp cleanup tool seam

Seam between `ARBORA-MONITORING` and the host manager connector. Owner rows: `CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R001` to `CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R005` in the connector repository and `ARBORA-MONITORING-R022` in this repository.

Provider: systems-manager CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R001
Provider: systems-manager CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R002
Provider: systems-manager CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R003
Provider: systems-manager CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R004
Provider: medulla MEDULLA-DECISION-ENGINE-R704.13
Provider: medulla MEDULLA-DECISION-ENGINE-R704.17
Provider: systems-manager CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R005
Consumer: arbora ARBORA-MONITORING-R022

## Wire shape

Arbora calls `clean_temp_files` with `path`, `min_age_hours` and `dry_run` true to preview. After approval or declared auto-approval it calls the tool again with `dry_run` false and a `heal_key`. A repeat with the same `heal_key` returns the first receipt.

## Refusal codes

- `PATH_NOT_ALLOWED`: the path is outside the declared roots of the connector.
- `AGE_BELOW_FLOOR`: the age is under the 1 hour floor.
- The connector enforces its own allowlist and floor. The paths and age that auto-approve are the declaration of the engine (`MEDULLA-DECISION-ENGINE-R704.18`).

## Authoritative types

- The cleanup receipt of `CONN-SYSTEMS-MANAGER-TEMP-CLEANUP-R005`.

## Test vectors

- `tests/monitoring/test_heal.py::test_only_old_declared_entries_are_removed`.
- `tests/monitoring/test_heal.py::test_symlink_and_mount_crossing_are_refused`.
