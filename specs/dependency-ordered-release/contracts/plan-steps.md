# Seam: the steps of a received plan

Provider: meristem MERISTEM-RUN-R001.6
Provider: meristem MERISTEM-RUN-R001.6.1
Provider: meristem MERISTEM-RUN-R001.6.4
Consumer: arbora ARBORA-RELEASE-R003.4.1
Consumer: arbora ARBORA-RELEASE-R003.4.5
Consumer: arbora ARBORA-RELEASE-R003.4.8

Meristem runs the steps of a plan in the order that the plan gives and keeps one record for each step. Arbora gets the plan from the engine, supplies the caller of the tools and tells the result.

## Wire shape

A tool step is `ToolStep{server, tool, arguments}`. An argument is a literal or a reference to a field of an earlier step. The record of a step holds its id, the resolved arguments, the outcome (`ok`, `refused` or `failed`), the result and the elapsed time.

## Authoritative types

- `RunTask`, `ToolStep` and `DependencyPlan`: meristem (`MERISTEM-RUN-R001.6`, `MERISTEM-RUN-R001.6.1`).
- The record of a step: meristem (`MERISTEM-RUN-R001.6.4`).
- The caller of the tools: arbora (`ARBORA-RELEASE-R003.4.5`).

## Test vectors

- Two steps, the second takes a field of the first: the call of the second holds the value.
- A reference that does not resolve: the step has the outcome `failed`, its record names the reference and nothing is called.
- A refused step: its record has the outcome `refused`, and a step that needs it does not start.

## Refusal codes

- The refusals of the called operation pass through unchanged, among them `SCOPE_DENIED` and `CONFIRMATION_REQUIRED`.
- `RECEIPT_MISMATCH` comes from arbora before the first step.
