# Contract — research-evidence door

Provider: medulla MEDULLA-CQ-RESEARCH-R003
Provider: medulla MEDULLA-SRC-AUTH-R004.6.1
Consumer: arbora ARBORA-FLEET-R052.6

## Wire shape

The operation `report.research_evidence` calls the engine method `Method::ResearchEvidence` with the caller's question and the tenant's connected sources. The connected sources come from `Method::SourceCoverage`. The engine answers with its typed `ResearchEvidenceReport`. Arbora returns the reply `{ report, sources_used[], abstentions[] }` with the report unchanged. The medulla side records the same seam as `arbora-research-door` in its research-competency spec.

## Refusal codes

`ENGINE_METHOD_UNAVAILABLE`: the engine contract lacks `Method::ResearchEvidence`; the operation returns this code and no report.

## Authoritative types

The `ResearchEvidenceReport` type and the `Method::ResearchEvidence` method are owned by medulla (`MEDULLA-CQ-RESEARCH-R003`). Arbora holds no copy, holds no schema of its own and composes no part of the report.

## Test vectors

`tests/api/test_research_evidence_served.py::test_report_shape_and_method_absent_refusal` (planned) holds the vectors: MCP and REST against a recorded engine, then against an engine without the method.
