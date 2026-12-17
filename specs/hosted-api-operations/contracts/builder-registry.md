# Builder registry and build job dispatch

Provider: arbora ARBORA-OPS-R070.4
Provider: arbora ARBORA-OPS-R070.5
Provider: arbora ARBORA-OPS-R070.6
Provider: arbora ARBORA-OPS-R070.7
Consumer: repository-manager RM-RELEASE-R010
Consumer: medulla MEDULLA-SDLC-R018.5
Consumer: medulla MEDULLA-SDLC-R018.6
Consumer: medulla MEDULLA-CONTRACT-R070.5
Consumer: medulla MEDULLA-CONTRACT-R070.8
Consumer: medulla MEDULLA-CONTRACT-R070.9

## Wire shape

`builder.register` takes `id`, `targets`, `capabilities`, `host_class`, `concurrency` and `toolchain_digest`. `builder.list` takes an optional `target` and returns the engine's builder records. `builder.drain` takes `id`. `release.build` takes `release` and `target` and returns the build job record of `MEDULLA-SDLC-R018.6`. `release.test` takes `release`, `target` and a wheel member name and returns the test job record. The host never returns a credential, an environment or a host path.

## Refusal codes

- `BUILDER_UNAVAILABLE` when no active builder has free concurrency for the target.
- `BUILD_RECEIPT_INVALID` when a recomputed artifact digest differs from the receipt.
- `BUILD_SOURCE_UNTRUSTED` when the source commit is not on the chain of an admitted repository.
- `HOSTED_BUILD_TIMEOUT` when a hosted job does not finish within its bound.
- `TEST_CAPABILITY_MISSING` and `TEST_RECEIPT_INCOMPLETE` for the test job.
- Engine refusals pass through unchanged: `BUILDER_UNKNOWN`, `BUILD_TARGET_UNSUPPORTED`, `RELEASE_ARTIFACT_SET_INCOMPLETE`.

## Authoritative types

- The builder and build job records in `specs/development-lifecycle/contracts/release-builders.md` of the medulla repository.
- The receipt shape in `specs/public-engine-contract-and-release/contracts/builder-jobs.md` of the medulla repository.

## Test vectors

- `tests/api/test_release_build_dispatch.py::test_a_build_goes_to_an_active_builder_of_the_target_and_a_bad_receipt_is_refused`.

## Owner rows

- Provider: arbora ARBORA-OPS-R070.4, ARBORA-OPS-R070.5, ARBORA-OPS-R070.6 and ARBORA-OPS-R070.7.
- Consumer: repository-manager RM-RELEASE-R010.
