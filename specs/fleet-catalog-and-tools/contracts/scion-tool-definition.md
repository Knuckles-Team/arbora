# Tool definition seam with the connector SDK

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R014.3
Consumer: arbora ARBORA-FLEET-R002.3

## Wire shape

The SDK captures each served tool into the pack as a JSON body with `name`, `description`, `input_schema` and `output_schema`. It carries no version field. A connector declares a tool's version with `tool_version`, which stamps a `Version: MAJOR.MINOR.PATCH` line on the description. A skill declares `version` in its front matter. Arbora reads exactly these shapes and invents no version.

## Refusal codes

- `DEFINITION_VERSION_REQUIRED` for an entry that declares no version.
- `SCHEMA_INVALID` for an unknown required field.

## Authoritative types

- scion-sdk `scion_sdk/artifacts/tool_facts.py` `_tool_body` and `scion_sdk/mcp/versioning.py` `tool_version`.
- `arbora/fleet/definition_admission.py` `definitions_from_pack`.

## Test vectors

- `tests/fleet/test_definitions_from_sdk_pack.py::test_a_versioned_sdk_tool_is_admitted_with_its_schema_and_version`.
- `tests/fleet/test_definitions_from_sdk_pack.py::test_an_sdk_tool_that_declares_no_version_is_refused`.
