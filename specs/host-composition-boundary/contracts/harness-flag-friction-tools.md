# Contract — the flag and friction tools the harness binds

Provider: meristem MERISTEM-HARNESS-CYCLE-R093
Consumer: arbora ARBORA-HOST-R040.5

## Wire shape

- The harness binds `knowledge_flag` and `skills_friction_report` in every run. The host's native toolset offers both names (`arbora/mcp_server/harness_host.py::available_tools`); the harness decides whether a run may proceed without them.

## Refusal codes

- `FLAG_TOOL_UNBOUND`: the harness refuses the plan when the host's native toolset does not offer both tools.

## Authoritative types

The tool names and the refusal code are owned by the harness; the host only offers the names.

## Test vectors

The bound test of `ARBORA-HOST-R040.5` and the harness suite of `MERISTEM-HARNESS-CYCLE-R093`.
