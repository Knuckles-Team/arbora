# Seam: Graph ownership at creation

Seam between `ARBORA-HOST-R045` in this repository and Medulla. Owner rows: `MEDULLA-IDENTITY-R765.4` in the medulla repository.

Provider: medulla MEDULLA-IDENTITY-R765.4
Consumer: arbora ARBORA-HOST-R045

## Wire shape

The engine writes no grant when a graph is created and adds the graph type `Tenant`. A principal other than the creator can use the graph only when it is created as `Tenant` owned by the tenant or when provisioning issues the membership. A principal outside the tenant is refused `ACCESS_DENIED`.

## Refusal codes

- `ACCESS_DENIED`: a principal outside the tenant uses the graph.

## Authoritative types

- Medulla `GraphType::Tenant`.
- `arbora/semantic_provisioning.py`: `ensure_tenant_graph`.

## Test vectors

- `tests/test_semantic_provisioning_wire.py::test_the_tenant_graph_is_created_with_a_graph_type_the_engine_serves`.
