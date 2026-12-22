# Governed action instances: pack admission and tenant provisioning

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `orchestration-vocabulary/contracts/governed-actions.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-ORCH-VOCAB-R821
Provider: medulla MEDULLA-ORCH-VOCAB-R821.14
Provider: medulla MEDULLA-ORCH-VOCAB-R821.10
Provider: medulla MEDULLA-ORCH-VOCAB-R821.3
Provider: medulla MEDULLA-IDENTITY-R773
Consumer: arbora ARBORA-FLEET-R100.3
Consumer: arbora ARBORA-FLEET-R135
Consumer: arbora ARBORA-FLEET-R135.1
Consumer: arbora ARBORA-FLEET-R135.2
Consumer: arbora ARBORA-FLEET-R136
Consumer: arbora ARBORA-FLEET-R136.1

## Wire shape

- `ARBORA-FLEET-R100.3`: uses the three governed methods of the engine; params of `usecase.install`: `{usecase_id, version, covers: [{kind, bound_digest}]}`. Wire change: no.
- `ARBORA-FLEET-R135.1`: declaration params of the engine declaration kind; Wire change: no.
- `ARBORA-FLEET-R135.2`: operation `fleet.pack.admit` params `{pack_id, version, digest, parent_action_id?}`; answer `{action_id, state, imported}`. Wire change: yes (one operation).
- `ARBORA-FLEET-R136.1`: operation `tenant.provision` params `{tenant, packs}`; the engine governed methods. Wire change: yes (new operation).

## Refusal codes

- `GOVERNED_DIGEST_MISMATCH`: the digest the caller bound differs from the stored bound digest.
- `GOVERNED_APPROVER_NOT_AUTHORIZED`: the caller holds no scope of the kind approver scopes.
- `GOVERNED_PARAMS_INVALID`: more than 64 covered entries.
- `TENANT_SCOPE_REQUIRED`: the operator has no admin scope over tenants.
- `GOVERNED_EXPIRED`: the approval or the execute deadline lapsed.
- `GOVERNED_KIND_UNKNOWN`: the kind is not declared for the tenant.
- `TRANSITION_REFUSED`: the engine refused an edge that is not legal in the action state.
- `GOVERNED_ALREADY_SPENT`: `begin` was already applied to the action.
- `GOVERNED_SELF_APPROVAL`: the approver is the proposer, its delegate or the executor.

## Authoritative types

- `ARBORA-FLEET-R100.3`: `propose_install(context, usecase_id: str, version: str, packs: list[PackRef]) -> InstallProposal` with `PackRef` (`pack_id: str`, `version: str`, `digest: str`) and `InstallProposal` (`parent_action_id: str`, `child_action_ids: list[str]`).
- `ARBORA-FLEET-R135.1`: `ensure_kinds(context) -> list[str]` returning the kinds it proposed; declaration JSON keys are the fields of `GovernedActionKindDecl` (`kind`, `owner`, `effect_class`, `approver_rule`, `approver_scopes`, `by_reference`, `self_approval`, `scope`, `pending_ttl_s`, `execute_deadline_s`, `revocable`, `params_schema`, `preview`, `executor`, `secret_bearing`); the engine gives `revision`.
- `ARBORA-FLEET-R135.2`: `admit_pack(context, pack: PackRef, parent_action_id: str | None) -> AdmissionResult` with `AdmissionResult` (`action_id: str`, `state: str`, `imported: bool`).
- `ARBORA-FLEET-R136.1`: `propose_tenant(context, tenant: str, packs: list[PackRef]) -> InstallProposal`.

## Test vectors

- `tests/fleet/test_usecase_install.py::test_one_parent_approval_covers_each_pack_by_digest_and_not_a_pack_outside_the_list`.
- `tests/fleet/test_pack_admission_governed.py::test_ensure_kinds_proposes_each_declaration_once_and_skips_an_unchanged_one`.
- `tests/fleet/test_pack_admission_governed.py::test_a_pack_imports_only_after_a_distinct_approver_and_only_once_for_the_reviewed_digest`.
- `tests/fleet/test_tenant_provision_governed.py::test_one_operator_approval_covers_the_twelve_kinds_and_the_default_packs`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
