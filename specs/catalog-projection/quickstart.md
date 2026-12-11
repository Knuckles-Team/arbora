# ARBORA-CATALOG-PROJECTION — Quickstart

How to run the proof of each row. Tests use local fixtures and a stub or
loopback served surface; no private network is required.

## Scenario 1 — list the live namespace (R001, R002)

```bash
uv run pytest tests/api/test_catalog_projection_ops.py tests/api/test_catalog_projection_core.py
uv run pytest tests/api/test_catalog_projection_served.py::test_console_and_http_share_one_projection
```

The served scenario lists through the served `fleet.catalog.list` route and
through the console entry; both show one namespace, and a catalog change between
two listings appears at the next listing with no refresh step.

## Scenario 2 — search and describe (R003, R004.1)

```bash
uv run pytest tests/api/test_catalog_search_ranking.py
uv run pytest tests/client/test_tools_cli.py
```

A ranked fixture passes through in engine order; an unranked or failed ranking
refuses `UNAVAILABLE`; the `--json` output equals the served envelope; a tool
past the member's first page is described, not answered `NOT_FOUND`.

## Scenario 3 — run one tool (R005)

```bash
uv run pytest tests/client/test_tools_cli_run.py
uv run pytest tests/api/test_catalog_projection_served.py::test_run_carries_the_caller_credential
```

The run enters through the served single-tool invocation operation under the
caller's own credential and the client timeout it was given; a refusal prints
its typed code.

## Scenario 4 — bounds and attribution (R007)

```bash
uv run pytest tests/api/test_catalog_projection_ops.py::test_bounds_refuse_at_the_served_route
uv run pytest tests/api/test_catalog_projection_served.py::test_every_projection_interaction_is_attributable
```

An out-of-bound limit is a usage error; a listing with more items than one page
names its continuation cursor; every interaction carries its audit or request
identity.

## Scenario 5 — mount the catalog (R008)

```bash
uv run pytest tests/client/test_catalog_view.py tests/client/test_tool_entry.py tests/client/test_catalog_mount.py
```

The view lists the served census and each member lazily; resource and skill
files read under a digest check; a tool file runs through `fleet.call`; and a
hanging member blocks only its own directory. On a host with a FUSE runtime,
`uv sync --extra fuse` installs the binding and `arbora tools mount <dir>`
serves the same view.
