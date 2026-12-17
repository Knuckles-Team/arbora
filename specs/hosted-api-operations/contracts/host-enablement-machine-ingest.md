# Seam: host enablement into the machine graph

Provider: medulla MEDULLA-MACHINE-R001
Consumer: arbora ARBORA-OPS-R959.14

## Wire shape

Enabling a host (admitting its connectors, adding it to the fleet) ingests the host into the machine graph automatically: the host becomes a machine record of the canonical machine class (`MEDULLA-MACHINE-R001`) carrying the `ARBORA-OPS-R959.3` probe snapshot bundle, with no separate ingest step. The `ARBORA-OPS-R959` build keeps deriving the inventory record (`ARBORA-OPS-R959.2`); enablement adds the graph landing. A host with no derivable machine identity is named by the served inventory description, never silently dropped.

## Refusal codes

No new code on this seam: the named-machine case is the visible exclusion the served description carries; the build and description rows keep their own refusals.

## Authoritative types

The machine class is `MEDULLA-MACHINE-R001`'s canonical class; the probe snapshot bundle is `ARBORA-OPS-R959.3`'s; the inventory record is `ARBORA-OPS-R959.2`'s.

## Test vectors

`tests/api/test_host_enablement_ingest.py::test_enabling_a_host_ingests_it_into_the_machine_graph` proves the seam; the probe bundle is proven by the R959.3 snapshot tests.
