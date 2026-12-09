# ARBORA-CATALOG-PROJECTION — Quickstart

How to run the proof of each row once its slice lands. Every command below is
planned with its row; none has run yet. Tests use local fixtures and a stub or
loopback served surface; no private network is required.

## Scenario 1 — list the live namespace (R001, R002)

```bash
uv run pytest tests/api/test_catalog_projection_ops.py tests/api/test_catalog_projection_core.py
uv run pytest tests/api/test_catalog_projection_served.py::test_console_and_http_share_one_projection
```

The served scenario lists through `GET /api/v1/catalog/projection` and through
the console entry; both return one namespace, and a catalog change between two
reads appears at the next listing with no refresh step.

## Scenario 2 — search and describe (R003, R004.1)

```bash
uv run pytest tests/api/test_catalog_search_ranking.py
uv run pytest tests/client/test_tools_cli.py::test_exit_codes_and_json_envelopes
```

A ranked fixture passes through in engine order; an unranked or failed ranking
refuses `UNAVAILABLE`; the `--json` output equals the served envelope.

## Scenario 3 — run one tool (R005)

```bash
uv run pytest tests/client/test_tools_cli_run.py
uv run pytest tests/api/test_catalog_projection_served.py::test_run_carries_the_caller_credential
```

The run enters through the served single-tool invocation operation under the
caller's own credential; a refusal prints its typed code.

## Scenario 4 — bounds and attribution (R007)

```bash
uv run pytest tests/api/test_catalog_projection_cache.py
uv run pytest tests/api/test_catalog_projection_served.py::test_every_projection_interaction_is_attributable
```

An over-cap listing refuses instead of truncating silently; a stale cache entry
re-reads; every interaction carries its audit or request identity.

## Scenario 5 — filesystem view (R006, design-gated)

No command runs until the reviewed amendment lands. The planned proofs are
`tests/fs_view/test_projection_view_live_readdir.py` and
`tests/fs_view/test_projection_view_read_only.py`.
