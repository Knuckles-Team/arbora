# Reauthentication evidence for a declared self approval

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `orchestration-vocabulary/contracts/governed-actions.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: arbora ARBORA-OPS-R918.12
Consumer: medulla MEDULLA-ORCH-VOCAB-R821.13

## Wire shape

- `ARBORA-OPS-R918.12`: operation `approvals.reauth` (verb act, effect WRITE, scope `identity:reauth`); the decide request gains the optional field `evidence`. Wire change: yes (one operation and one additive field).

## Refusal codes

- `REAUTH_REQUIRED`: the session has no second-factor sign-in younger than 300 s.
- `REAUTH_NOT_HUMAN`: the caller is an agent, a service identity or a delegated token.
- `GOVERNED_SOLE_APPROVER_WAIT`: a person lost the approver group less than 24 hours ago; the details carry `until_ms`.

## Authoritative types

- `ARBORA-OPS-R918.12`: `ReauthEvidence` (frozen: `human: bool`, `delegated: bool`, `second_factor: bool`, `age_s: int`, `action_id: str`, `preview_digest: str`, `evidence_digest: str`); `build_evidence(session, subject) -> ReauthEvidence`.

## Test vectors

- `tests/api/test_approvals_reauth_served.py::test_evidence_is_built_for_a_fresh_human_second_factor_session_only`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
