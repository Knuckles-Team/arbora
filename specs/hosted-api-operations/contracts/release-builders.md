# Builder records, build jobs and the Release artifact set

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `development-lifecycle/contracts/release-builders.md and public-engine-contract-and-release/contracts/builder-jobs.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-SDLC-R018.4
Provider: medulla MEDULLA-SDLC-R018.7
Provider: medulla MEDULLA-SDLC-R002
Provider: medulla MEDULLA-SDLC-R002.3
Provider: medulla MEDULLA-SDLC-R018.5
Provider: medulla MEDULLA-SDLC-R018.6
Provider: medulla MEDULLA-CONTRACT-R070.9
Provider: medulla MEDULLA-CONTRACT-R070.14
Provider: medulla MEDULLA-SDLC-R018.8
Provider: medulla MEDULLA-CONTRACT-R070.8
Consumer: arbora ARBORA-OPS-R853.3
Consumer: arbora ARBORA-OPS-R853.4
Consumer: arbora ARBORA-OPS-R853.5
Consumer: arbora ARBORA-OPS-R853.6
Consumer: arbora ARBORA-OPS-R853.7

## Wire shape

- `ARBORA-OPS-R853.3`: operation `release.job.record` (verb act, effect WRITE, scope `lifecycle:write`, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`) forwarding `RecordReleaseJob`. Wire change: yes (one operation).
- `ARBORA-OPS-R853.4`: verbs manage (register, transition, scope `lifecycle:write`) and ask (for_target, scope `kg:read`) over the three engine methods. Wire change: yes (three operations).
- `ARBORA-OPS-R853.5`: operation `release.build.run` (verb act, effect WRITE, scope `lifecycle:write`, idempotency key) answering the receipt; the receipt JSON is the seam shape. Wire change: yes (one operation).
- `ARBORA-OPS-R853.6`: operation `release.artifact_set.get` (verb ask, effect READ, scope `kg:read`). Wire change: yes (one operation).
- `ARBORA-OPS-R853.7`: operation `release.vm_test.run` (verb act, effect WRITE, scope `lifecycle:write`, idempotency key). Wire change: yes (one operation).

## Refusal codes

- `RELEASE_EVIDENCE_MISSING`: the engine found no passed validation or build record, or the release evidence rule fails.
- `RELEASE_ARTIFACT_SET_INCOMPLETE`: a required target has no passing build for the source tree of the Release.
- `RELEASE_ARTIFACT_DIGEST_DIFFERS`: two passing builds of one target hold different member digests.
- `JOB_RECORD_CREDENTIAL_PRESENT`: a field of the record carries a secret value.
- `BUILDER_UNKNOWN`: the engine holds no builder with the named id.
- `BUILDER_TOOLCHAIN_DIGEST_MISSING`: the toolchain digest is empty or not 64 lowercase hex.
- `TRANSITION_REFUSED`: the event is not legal in the builder state.
- `BUILD_TARGET_UNSUPPORTED`: the builder does not list the target of the job.
- `JOB_RECORD_BUILDER_MISMATCH`: the job toolchain digest differs from the builder digest.
- `INPUTS_DIFFER`: the two repeat builds name different inputs.
- `ARTIFACT_NAME_DIFFERS`: the two repeat builds hold different member names.
- `ARTIFACT_DIGEST_DIFFERS`: a member digest differs between the two repeat builds and the first differing member is named.
- `COMPETENCY_SUBJECT_UNKNOWN`: the engine holds no Release with the id in the caller tenant.
- `GOLDEN_DIGEST_MISMATCH`: the golden image digest differs from the pinned digest.
- `WHEEL_NOT_WINDOWS`: the wheel platform tag is not a Windows tag.
- `KVM_UNAVAILABLE`: the test host has no usable KVM device.
- `TOOL_MISSING`: a required host tool is absent.

## Authoritative types

- `ARBORA-OPS-R853.3`: `ReleaseJobParams` (`release: str`, `kind: Literal["validation","build","publish"]`, `inputs_digest: str`, `result: Literal["passed","failed"]`, `evidence: list[str]`, plus the build fields of R853.5 when kind is `build`).
- `ARBORA-OPS-R853.4`: `BuilderParams` (`id: str`, `targets: list[str]`, `capabilities: list[str]`, `host_class: Literal["owned","hosted"]`, `concurrency: int`, `toolchain_digest: str`); `BuilderTransitionParams` (`id`, `event: Literal["activated","drain_requested","resumed","retired"]`); `ForTargetParams` (`target: str`).
- `ARBORA-OPS-R853.5`: `BuildReceipt` (frozen: `kind`, `builder`, `target`, `source_commit`, `source_tree`, `toolchain_digest`, `inputs_digest`, `pass_`, `result`, `log_digest`, `artifact_set: tuple[Member, ...]`, `time`); `Member` (`name: str`, `sha256: str`, `size: int`); `compare_receipts(a, b) -> str` returning `equal` or the first differing member name.
- `ARBORA-OPS-R853.6`: `ArtifactSetParams` (`release: str`); answer `ArtifactSet` (`required: list[str]`, `optional: list[str]`, `targets: dict[str, TargetState]`).
- `ARBORA-OPS-R853.7`: `SmokeReceipt` (frozen: `result: Literal["passed","failed"]`, `checks: tuple[str, ...]`, `missing_checks: tuple[str, ...]`, `failed_checks: tuple[str, ...]`, `wheel_sha256: str`, `golden_image_sha256: str`); `run_vm_test(context, wheel, deps_dir, golden_digest, version) -> SmokeReceipt`.

## Test vectors

- `tests/api/test_release_builders_served.py::test_a_publish_record_goes_to_the_engine_and_every_engine_refusal_passes_through_unchanged`.
- `tests/api/test_release_builders_served.py::test_register_activate_and_list_builders_for_a_target_in_the_engine_order`.
- `tests/release/test_build_job.py::test_two_builds_of_one_input_compare_equal_and_a_differing_member_is_named`.
- `tests/api/test_release_builders_served.py::test_the_artifact_set_read_returns_the_engine_states_and_repeat_fields`.
- `tests/release/test_vm_test.py::test_a_smoke_that_stopped_half_way_reads_as_failed_and_a_full_pass_reads_passed`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
