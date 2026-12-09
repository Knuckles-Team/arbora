# ARBORA-CATALOG-PROJECTION — test and acceptance contract

Tests use local fixtures and a loopback or stub served surface. No test depends
on a private network, operator inventory, or a live fleet. Keep fixtures small,
versioned, and synthetic. Every test named here is planned; none has run. A row
counts as delivered only with its bound test passing at the level the row names.

## Gate doctrine

Every gate and proving test in this family follows the workspace gate doctrine:

1. **Known-bad proof.** Each test carries a deliberately bad input — an ambiguous collision, an unranked search, an over-cap listing, a stale cache entry — and asserts the typed refusal. A test that only passes good input does not prove its row.
2. **Universe stated.** Each test names the catalog universe it drives: members, kinds, and item counts of its fixture. The universe is part of the test's declared scope.
3. **Empty universe fails.** A test that asserts a listing, a search, or a merge fails when its fixture universe is empty. An empty-universe run refuses; it never passes vacuously. A runtime empty answer is valid only for a discovery-scoped caller against a reachable catalog (R002); gates never treat emptiness as success.
4. **Ledger, not ratchet.** Refusals, degradations, and bound values are recorded findings with codes. A passing run never weakens a declared bound, never resets a refusal contract, and never retires a known-bad case.

## Test rows

| ID | Level | Scenario and expected evidence |
|---|---|---|
| ARBORA-CATALOG-PROJECTION-R001 | L3 | `tests/api/test_catalog_projection_served.py::test_console_and_http_share_one_projection` (planned). Universe: three fixture members, kinds tools/prompts/resources/skills. The test enters at the served HTTP route and at the real console entry (`arbora/console.py::main`). Both paths return one namespace with one scope story. Known-bad: a console path that bypasses the served route fails. Empty universe fails: the rollup test refuses when the fixture serves nothing. |
| ARBORA-CATALOG-PROJECTION-R001.1 | L1 | `tests/api/test_catalog_projection_core.py::test_namespace_merge_and_collision_rules` (planned). Universe: two members serving one raw tool name each plus one resource. Paths stay unambiguous; ordering is total. Known-bad: dropping a colliding entry fails the merge. Empty universe fails. |
| ARBORA-CATALOG-PROJECTION-R001.2 | L2 | `tests/api/test_catalog_projection_ops.py::test_projection_op_is_registered_with_discover_scope` (planned). The registry carries `catalog.projection.list` with scope `mcp:discover`, verb find, effect read. The console branch reaches the client module. Known-bad: a registration without the scope fails. |
| ARBORA-CATALOG-PROJECTION-R002 | L2 | `tests/api/test_catalog_projection_ops.py::test_listing_is_live_and_bounds_refuse` (planned). The test changes the catalog between two reads; the second read shows the change with no refresh step. Universe: one member, four items. An unreachable catalog refuses `UNAVAILABLE`; an empty reachable catalog answers a valid empty list for a scoped caller. Known-bad: a cached first read served twice fails. |
| ARBORA-CATALOG-PROJECTION-R003 | L2 | `tests/api/test_catalog_search_ranking.py::test_unranked_and_failed_search_refuse` (planned). Universe: a ranked fixture of five items. Ranker error refuses `UNAVAILABLE` with reason `tool_ranking_unavailable`; ranker absent with a query refuses; ranked results keep engine order and scores. Known-bad: an unranked result passing the seam as ranked fails. Empty universe fails. |
| ARBORA-CATALOG-PROJECTION-R004 | L2 | `tests/client/test_tools_cli.py::test_all_four_subcommands_at_the_console_entry` (planned). Universe: the R002 fixture. All four subcommands run through the console entry against a stub transport; each returns its contract exit code and envelope. |
| ARBORA-CATALOG-PROJECTION-R004.1 | L2 | `tests/client/test_tools_cli.py::test_exit_codes_and_json_envelopes` (planned). Exit classes 0, 1, 2, 3, 4 each have a case. The `--json` case asserts byte-equality with the served envelope after the digest check. Known-bad: a reshaped success payload fails. |
| ARBORA-CATALOG-PROJECTION-R004.2 | L2 | `tests/client/test_tools_cli_auth.py::test_bearer_from_existing_identity_path` (planned). The bearer header comes from the existing identity path; a missing token exits 3 with the served code; zero transport calls happen on an auth failure. Known-bad: a second credential file path fails. |
| ARBORA-CATALOG-PROJECTION-R005 | L2 + L3 | `tests/client/test_tools_cli_run.py::test_run_enters_through_fleet_call` (planned) and `tests/api/test_catalog_projection_served.py::test_run_carries_the_caller_credential` (planned). Universe: one invocable fixture tool. The run enters through `fleet.call`; the idempotency-key header forwards; a refusal prints its code; the result passes through unchanged. Known-bad: a direct child connection fails the seam audit. |
| ARBORA-CATALOG-PROJECTION-R006 | design gate | No implementation test until the reviewed amendment lands. Planned contract tests: `tests/fs_view/test_projection_view_live_readdir.py` (a listing after a catalog change shows the change with no remount) and `tests/fs_view/test_projection_view_read_only.py` (every write refuses `EROFS`; execution routes to the served invocation operation). Both planned. |
| ARBORA-CATALOG-PROJECTION-R007 | L2 | `tests/api/test_catalog_projection_ops.py::test_bounds_refuse_at_the_served_route` (planned). Universe: a fixture at the cap plus one. At-cap listing succeeds; over-cap refuses with a typed refusal; truncation, when present, is flagged. |
| ARBORA-CATALOG-PROJECTION-R007.1 | L2 | `tests/api/test_catalog_projection_ops.py::test_listing_beyond_cap_refuses_not_truncates` (planned). Known-bad: an over-cap fixture shrinking into a silent page fails. Universe stated in the fixture counts. |
| ARBORA-CATALOG-PROJECTION-R007.2 | L2 | `tests/api/test_catalog_projection_cache.py::test_ttl_expiry_rereads_and_bounds_refuse` (planned). Expiry forces a re-read from the served catalog; the entry bound refuses overflow; a second tenant's key never hits the first tenant's entry. Known-bad: a fabricated miss item fails. |
| ARBORA-CATALOG-PROJECTION-R007.3 | L3 | `tests/api/test_catalog_projection_served.py::test_every_projection_interaction_is_attributable` (planned). The run interaction records an audit event with RunTrace correlation; read interactions carry the request identity; a denied scope makes zero catalog calls. Universe: one tenant, two principals. |

## Release proof

Run `uv run pytest tests/api tests/client tests/fleet`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy arbora`, and `uvx --from pre-commit==4.6.0 pre-commit run --all-files` at both stages. Record exact command, tool versions, commit SHA, and pass/fail in `evidence.md` before recording completed acceptance. Never invent a pass from this spec. A design-gated row proves nothing until its amendment is reviewed and its tests exist.
