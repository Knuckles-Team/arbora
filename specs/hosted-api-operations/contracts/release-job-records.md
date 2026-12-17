# Seam: release job records

Provider: medulla MEDULLA-SDLC-R018.4
Consumer: arbora ARBORA-OPS-R070.3

## Wire shape

After each release job (`release.validate`, `release.build`, `release.publish`) arbora writes one job record linked to the Release node `release:<repo>:<version>` of the engine: the job kind, the inputs digest, the result, the evidence digests, the principal and the time. The engine accepts a publish record only when validation and build records for the same Release and inputs digest exist, and it stores no credential.

## Refusal codes

`RELEASE_EVIDENCE_MISSING` and `JOB_RECORD_CREDENTIAL_PRESENT` are the engine's; arbora also refuses `RELEASE_EVIDENCE_MISSING` before it runs a publish.

## Authoritative types

The job record shape is the engine's release record seam (`MEDULLA-SDLC-R002.3`); the jobs and the credentialed runner are arbora's.

## Test vectors

`tests/api/test_release_jobs_serve_receipts.py::test_a_publish_needs_evidence_and_a_receipt_and_never_returns_the_credential` (planned) and the engine's `a_publish_job_record_needs_validation_and_build_records_and_holds_no_credential` (planned).
