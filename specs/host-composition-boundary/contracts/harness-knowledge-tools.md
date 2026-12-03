# Harness knowledge tools

Seam between the harness run loop, which binds the flag and friction tools in every run, and the arbora native toolset that serves them through the `write` verb.

Provider: meristem MERISTEM-HARNESS-CYCLE-R093
Consumer: arbora ARBORA-HOST-R040.5

## Wire shape

- The harness binds `knowledge_flag` and `skills_friction_report` through `meristem.harness.knowledge_tools.build_knowledge_tools` and refuses the plan `FLAG_TOOL_UNBOUND` when the host's native toolset offers neither.
- The host offers both names whenever it serves the `write` verb. `knowledge_flag` calls `knowledge.flag.raise` and `skills_friction_report` calls `skills.friction.report`, both as the run's verified caller.
- The harness sends the engine's request bodies. The host drops the envelope field `op`, flattens the friction `report`, omits the tenant and the reporter and omits an empty `trace_node_id`. The idempotency key is the run id and a digest of the params.

## Refusal codes

- `FLAG_TOOL_UNBOUND`: the host offers neither tool (the harness refuses the plan).
- A refused call raises `KnowledgeToolRefused` carrying the served operation's stable code.

## Authoritative types

- `meristem.harness.knowledge_tools.build_knowledge_tools` in meristem.
- `available_tools` and `build_toolset` in `arbora/mcp_server/harness_host.py`.

## Test vectors

- `tests/mcp_server/test_harness_knowledge_tools.py::test_the_flag_tool_raises_through_the_write_verb_with_the_run_key`.
