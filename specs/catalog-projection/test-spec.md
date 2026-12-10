# ARBORA-CATALOG-PROJECTION — test and acceptance contract

Tests use local fixtures and a loopback or stub served surface. No test depends
on a private network, operator inventory, or a live fleet. Keep fixtures small,
versioned, and synthetic. A row counts as delivered only with its bound test
passing at the level the row names.

## Gate doctrine

Every gate and proving test in this family follows the workspace gate doctrine:

1. **Known-bad proof.** Each test carries a deliberately bad input — an ambiguous collision, an unranked search, an over-bound listing, a page with no named continuation — and asserts the typed refusal. A test that only passes good input does not prove its row.
2. **Universe stated.** Each test names the catalog universe it drives: members, kinds, and item counts of its fixture. The universe is part of the test's declared scope.
3. **Empty universe fails.** A test that asserts a listing, a search, or a merge fails when its fixture universe is empty. An empty-universe run refuses; it never passes vacuously. A runtime empty answer is valid only for a discovery-scoped caller against a reachable catalog (R002); gates never treat emptiness as success.
4. **Ledger, not ratchet.** Refusals, degradations, and bound values are recorded findings with codes. A passing run never weakens a declared bound, never resets a refusal contract, and never retires a known-bad case.

## Test rows

| ID | Level | Scenario and expected evidence |
|---|---|---|
| ARBORA-CATALOG-PROJECTION-R001 | L3 | `tests/api/test_catalog_projection_served.py::test_console_and_http_share_one_projection`. Universe: three fixture members, kinds tools/prompts/resources. The test lists through the served `fleet.catalog.list` HTTP route and through the real console entry; both show one namespace with one scope story. Known-bad: a scopeless caller is refused before any dispatch. Empty universe fails: the rollup test refuses when the fixture serves nothing. |
| ARBORA-CATALOG-PROJECTION-R001.1 | L1 | `tests/api/test_catalog_projection_core.py::test_namespace_merge_and_collision_rules`. Universe: two members serving one raw tool name each plus one resource. Paths stay unambiguous; ordering is total. Known-bad: dropping a colliding entry fails the merge. Empty universe fails. |
| ARBORA-CATALOG-PROJECTION-R001.2 | L2 | `tests/api/test_catalog_projection_ops.py::test_the_listing_reads_the_served_catalog_with_no_operation_of_its_own`. The registry carries no `catalog.projection.list` and no `/api/v1/catalog/projection` route; the console `list` dispatches `fleet.catalog.list` only. Known-bad: a registered projection operation fails. |
| ARBORA-CATALOG-PROJECTION-R002 | L2 | `tests/api/test_catalog_projection_ops.py::test_listing_is_live_and_bounds_refuse`. The test changes the catalog between two console listings over the served app; the second shows the change with no refresh step. Universe: one member, four items. An unreachable catalog exits 4 `UNAVAILABLE`; an empty reachable catalog prints nothing and exits 0. Known-bad: a cached first read served twice fails. |
| ARBORA-CATALOG-PROJECTION-R003 | L2 | `tests/api/test_catalog_search_ranking.py::test_unranked_and_failed_search_refuse`. Universe: a ranked fixture of five items. Ranker error refuses `UNAVAILABLE` with reason `tool_ranking_unavailable`; a query result that names no engine ranking refuses at the console seam; ranked results keep engine order. Known-bad: an unranked result passing the seam as ranked fails. Empty universe fails. |
| ARBORA-CATALOG-PROJECTION-R004 | L2 | `tests/client/test_tools_cli.py::test_all_four_subcommands_at_the_console_entry`. Universe: one member, two tools and one resource. All four subcommands run through the console entry against a stub transport; each returns its contract exit code and envelope. |
| ARBORA-CATALOG-PROJECTION-R004.1 | L2 | `tests/client/test_tools_cli.py::test_exit_codes_and_json_envelopes` and `tests/client/test_tools_cli.py::test_describe_pages_past_the_first_page_of_tools`. Exit classes 0, 1, 2, 3, 4 each have a case. The `--json` case asserts byte-equality with the served envelope after the digest check. A tool on a member's second page is described; a repeating cursor refuses. Known-bad: a reshaped success payload, or a false `NOT_FOUND` for a tool past the first page, fails. |
| ARBORA-CATALOG-PROJECTION-R004.2 | L2 | `tests/client/test_tools_cli_auth.py::test_bearer_from_existing_identity_path`. The bearer header comes from the existing identity path; a missing token exits 3 with the served code; zero transport calls happen on an auth failure. Known-bad: a second credential file path fails. |
| ARBORA-CATALOG-PROJECTION-R005 | L2 + L3 | `tests/client/test_tools_cli_run.py::test_run_enters_through_fleet_call`, `tests/client/test_tools_cli_run.py::test_the_run_timeout_bounds_the_built_transport` and `tests/api/test_catalog_projection_served.py::test_run_carries_the_caller_credential`. Universe: one invocable fixture tool. The run enters through `fleet.call`; the idempotency-key header forwards; `--timeout` is the transport timeout; a refusal prints its code; the result passes through unchanged. Known-bad: a direct child connection fails the seam audit. |
| ARBORA-CATALOG-PROJECTION-R007 | L2 | `tests/api/test_catalog_projection_ops.py::test_bounds_refuse_at_the_served_route`. Universe: one member with one item more than the page limit. An over-bound limit is a usage error; the first page names its continuation and `--cursor` reads the rest. |
| ARBORA-CATALOG-PROJECTION-R007.1 | L2 | `tests/api/test_catalog_projection_ops.py::test_listing_beyond_cap_refuses_not_truncates`. Known-bad: a page with more items behind it that prints no continuation, or an over-bound limit or cursor that shrinks into a page, fails. Universe stated in the fixture counts. |
| ARBORA-CATALOG-PROJECTION-R007.3 | L3 | `tests/api/test_catalog_projection_served.py::test_every_projection_interaction_is_attributable`. The run interaction records an audit event with RunTrace correlation; read interactions carry the request identity; a denied scope makes zero catalog calls. Universe: one tenant, two principals. |

## Release proof

Run `uv run pytest tests/api tests/client tests/fleet`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy arbora`, and `uvx --from pre-commit==4.6.0 pre-commit run --all-files` at both stages. Record exact command, tool versions, commit SHA, and pass/fail in `evidence.md` before recording completed acceptance. Never invent a pass from this spec.
