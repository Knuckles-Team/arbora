# ARBORA-BUILTIN — Quickstart

Served behaviour rows: `ARBORA-BUILTIN-R003` (run gate), `ARBORA-BUILTIN-R004`
(served prompts), `ARBORA-BUILTIN-R005` (served read).

## Run the focused proof

```
uv run pytest tests/builtin_agents tests/agent_host tests/test_installed_content.py -q
```

The run-gate scenario (`ARBORA-BUILTIN-R003`) is proven by
`tests/builtin_agents/test_run_gate.py`: a message naming `fleet-ops` reaches
the attestation gate with its library entry ensured; an unknown name writes
nothing.

The prompt scenario (`ARBORA-BUILTIN-R004`) is proven by
`tests/test_installed_content.py::test_arbora_serves_its_own_prompts_with_meta`:
a FastMCP client lists the served prompts and the `builtin-agent` group count
matches.

## Serve the discovery read (scenario command)

On a composed host with an engine, the read is reachable over MCP and HTTP
through the one registry:

```
find intent="list the built-in agents arbora ships"
act op="builtin.agents.list"
```

The result carries every agent definition and every forge template seed.

## Full gates before push

```
uvx --from pre-commit==4.6.0 pre-commit run --files $(git diff --name-only origin/main...HEAD)
uvx pre-commit run spec --all-files
```
