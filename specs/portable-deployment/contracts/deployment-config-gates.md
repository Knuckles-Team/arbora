# Contract — the deployment configuration repository gate

Provider: pipelines PIPE-GATES-R089
Consumer: arbora ARBORA-DEPLOY-R602
Consumer: arbora ARBORA-DEPLOY-R602.6

## Wire shape

- The pipelines gate `PIPE-GATES-R089` checks that the deployment configuration repository holds configuration only. Arbora's rows state what the repository must drop and keep; the gate decides pass or fail.

## Refusal codes

- The gate reports a finding per code file in the configuration repository; Arbora defines no second code.

## Authoritative types

The gate's finding record is owned by pipelines.

## Test vectors

The pipelines gate suite owns the vectors; `ARBORA-DEPLOY-R602.6` binds the dropped-code check.
