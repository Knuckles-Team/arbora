# ARBORA-HARNESS-PLUGINS — Test specification

Governing spec: [spec.md](spec.md).

| Test ID | Requirement | Test | Expected observation |
|---|---|---|---|
| T-001 | `ARBORA-HARNESS-PLUGINS-R001.1` | `tests/harness_plugins/test_profiles.py::test_profile_table_is_closed_and_complete` | The test observes the rule of the row: model: the closed harness profile table. |
| T-002 | `ARBORA-HARNESS-PLUGINS-R001.2` | `tests/harness_plugins/test_compose.py::test_bundle_holds_door_skills_agents_and_no_prompt_copy` | The test observes the rule of the row: core composer reads the registry and the content packages. |
| T-003 | `ARBORA-HARNESS-PLUGINS-R001.3` | `tests/harness_plugins/test_render.py::test_two_renders_give_one_digest` | The test observes the rule of the row: renderers write one deterministic tree per profile. |
| T-004 | `ARBORA-HARNESS-PLUGINS-R001.4` | `tests/harness_plugins/test_cli.py::test_bundle_print_path_prints_one_absolute_line` | The test observes the rule of the row: command: arbora plugin bundle. |
| T-005 | `ARBORA-HARNESS-PLUGINS-R001.5` | `tests/harness_plugins/test_cli.py::test_refusals_exit_two_and_write_nothing` | The test observes the rule of the row: refusal: typed reasons write no file. |
| T-006 | `ARBORA-HARNESS-PLUGINS-R001.6` | `tests/harness_plugins/test_render.py::test_bundle_holds_no_secret_and_no_escaping_path` | The test observes the rule of the row: no secret and no file outside the tree. |
| T-007 | `ARBORA-HARNESS-PLUGINS-R005.1` | `tests/harness_plugins/test_render_claude_code.py::test_layout_matches_the_profile` | The test observes the rule of the row: layout of the claude-code tree. |
| T-008 | `ARBORA-HARNESS-PLUGINS-R005.2` | `tests/harness_plugins/test_render_claude_code.py::test_hooks_are_mcp_tool_calls_to_the_door` | The test observes the rule of the row: hooks call the door as MCP tools. |
| T-009 | `ARBORA-HARNESS-PLUGINS-R005.3` | `tests/harness_plugins/test_render_claude_code.py::test_marketplace_entry_uses_the_bundle_command` | The test observes the rule of the row: marketplace entry with a command source. |
| T-010 | `ARBORA-HARNESS-PLUGINS-R005.4` | `tests/harness_plugins/test_render_claude_code.py::test_statusline_prints_one_line_quickly` | The test observes the rule of the row: status line command. |
| T-011 | `ARBORA-HARNESS-PLUGINS-R005` | Every child row. | See each child. |
| T-012 | `ARBORA-HARNESS-PLUGINS-R006.1` | `tests/harness_plugins/test_render_opencode.py::test_layout_matches_the_profile` | The test observes the rule of the row: layout: one generated server plugin directory. |
| T-013 | `ARBORA-HARNESS-PLUGINS-R006.2` | `tests/harness_plugins/test_render_opencode.py::test_setup_registers_door_skills_and_commands` | The test observes the rule of the row: setup registers the door, the skills and the commands. |
| T-014 | `ARBORA-HARNESS-PLUGINS-R006.3` | `tests/harness_plugins/test_render_opencode.py::test_hooks_call_workstream_operations_non_blocking` | The test observes the rule of the row: session hooks call the workstream operations. |
| T-015 | `ARBORA-HARNESS-PLUGINS-R006.4` | `tests/harness_plugins/test_render_opencode.py::test_loader_fixture_runs_the_generated_plugin` | The test observes the rule of the row: hot-path proof: a loader fixture runs the generated plugin. |
| T-016 | `ARBORA-HARNESS-PLUGINS-R006` | Every child row. | See each child. |
| T-017 | `ARBORA-HARNESS-PLUGINS-R001.7` | `tests/harness_plugins/test_bundle_served.py::test_console_builds_every_profile_and_each_validates` | The test observes the rule of the row: hot-path proof: the console builds every profile. |
| T-018 | `ARBORA-HARNESS-PLUGINS-R001` | Every child row. | See each child. |
| T-019 | `ARBORA-HARNESS-PLUGINS-R002.1` | `tests/harness_plugins/test_install_machine.py::test_edges_match_the_ontology_and_refuse_others`, `tests/harness_plugins/test_install_state_machine.py::test_each_legal_edge_has_a_test`, `tests/harness_plugins/test_install_state_machine.py::test_every_illegal_pair_is_refused_and_names_the_machine`, `tests/harness_plugins/test_install_state_machine.py::test_the_initial_state_has_no_terminal_and_every_state_is_reachable` and `tests/harness_plugins/test_install_state_machine.py::test_every_store_of_an_install_state_commits_the_transition_result` | The test observes the rule of the row: model: the install machine. |
| T-020 | `ARBORA-HARNESS-PLUGINS-R002.2` | `tests/harness_plugins/test_install_machine.py::test_install_status_remove_touch_only_owned_files` | The test observes the rule of the row: commands: install, status and remove. |
| T-021 | `ARBORA-HARNESS-PLUGINS-R002.3` | `tests/harness_plugins/test_install_machine.py::test_duplicate_door_refuses_and_edits_nothing` | The test observes the rule of the row: hard cutover: one door per harness. |
| T-022 | `ARBORA-HARNESS-PLUGINS-R002.4` | `tests/harness_plugins/test_install_machine.py::test_changed_registry_gives_stale` | The test observes the rule of the row: stale detection and the update channel. |
| T-023 | `ARBORA-HARNESS-PLUGINS-R002.5` | `tests/harness_plugins/test_bundle_served.py::test_install_change_status_remove` | The test observes the rule of the row: hot-path proof: install, change and status. |
| T-024 | `ARBORA-HARNESS-PLUGINS-R002` | Every child row. | See each child. |
| T-025 | `ARBORA-HARNESS-PLUGINS-R003.1` | `tests/harness_plugins/test_compose.py::test_mcp_entry_names_native_client_and_profile_callback` | The test observes the rule of the row: the bundle MCP entry names the native client and the profile callback. |
| T-026 | `ARBORA-HARNESS-PLUGINS-R003.2` | `tests/harness_plugins/test_login.py::test_login_stores_refresh_token_and_renews` | The test observes the rule of the row: command: arbora plugin login for command hooks. |
| T-027 | `ARBORA-HARNESS-PLUGINS-R003.3` | `tests/harness_plugins/test_login.py::test_credential_edges_match_the_ontology`, `tests/harness_plugins/test_credential_machine.py::test_each_legal_edge_has_a_test`, `tests/harness_plugins/test_credential_machine.py::test_every_illegal_pair_is_refused_and_names_the_machine`, `tests/harness_plugins/test_credential_machine.py::test_the_initial_state_has_no_terminal_and_every_state_is_reachable` and `tests/harness_plugins/test_credential_machine.py::test_only_login_transition_computes_a_credential_state` | The test observes the rule of the row: model: the credential machine. |
| T-028 | `ARBORA-HARNESS-PLUGINS-R003.4` | `tests/harness_plugins/test_hook_runner.py::test_missing_credential_is_a_non_blocking_note` | The test observes the rule of the row: refusal: a hook without a credential never blocks. |
| T-029 | `ARBORA-HARNESS-PLUGINS-R003` | Every child row. | See each child. |
| T-030 | `ARBORA-HARNESS-PLUGINS-R004.1` | `tests/api/test_workstreams.py::test_key_holds_digest_and_never_the_path` | The test observes the rule of the row: model: workstream params and results. |
| T-031 | `ARBORA-HARNESS-PLUGINS-R004.2` | `tests/api/test_workstreams.py::test_attach_is_idempotent_and_bounded` | The test observes the rule of the row: the attach operation joins a harness session to the workstream. |
| T-032 | `ARBORA-HARNESS-PLUGINS-R004.3` | `tests/api/test_workstreams.py::test_checkpoint_records_the_handoff_for_the_next_harness` | The test observes the rule of the row: the checkpoint operation records a handoff. |
| T-033 | `ARBORA-HARNESS-PLUGINS-R004.4` | `tests/api/test_workstreams.py::test_cross_principal_read_matches_unknown` | The test observes the rule of the row: detach, get and list, with a uniform denial. |
| T-034 | `ARBORA-HARNESS-PLUGINS-R004.5` | `tests/api/test_workstreams.py::test_attachment_edges_match_the_ontology` | The test observes the rule of the row: model: the attachment machine. |
| T-035 | `ARBORA-HARNESS-PLUGINS-R004.6` | `tests/api/test_workstreams.py::test_operations_and_scopes_are_registered` | The test observes the rule of the row: registration and scopes. |
| T-036 | `ARBORA-HARNESS-PLUGINS-R004.7` | `tests/api/ops/test_workstreams_served.py::test_two_harnesses_share_one_workstream` | The test observes the rule of the row: hot-path proof: two harnesses share one workstream over MCP. (planned) |
| T-037 | `ARBORA-HARNESS-PLUGINS-R004` | Every child row. | See each child. |
| T-038 | `ARBORA-HARNESS-PLUGINS-R007` | `tests/harness_plugins/test_hook_runner.py::test_runner_maps_events_and_always_exits_zero` | The test observes the rule of the row: command hook runner. |
| T-039 | `ARBORA-HARNESS-PLUGINS-R008` | `tests/harness_plugins/test_render_codex.py::test_layout_hooks_and_mcp_entry` | The test observes the rule of the row: the codex renderer. |
| T-040 | `ARBORA-HARNESS-PLUGINS-R009` | `tests/harness_plugins/test_render_grok.py::test_layout_reuses_the_shared_parts` | The test observes the rule of the row: the grok renderer. |
| T-041 | `ARBORA-HARNESS-PLUGINS-R010.1` | `tests/harness_plugins/test_render_hosted.py::test_connection_sheet_and_playbook_only` | The tree holds only the connection sheet and the playbook; a loopback or plain-HTTP endpoint refuses `HOSTED_ENDPOINT_UNREACHABLE`; install refuses `HOSTED_HARNESS`. (planned) |
| T-042 | `ARBORA-HARNESS-PLUGINS-R010.2` | `tests/identity/test_client_contract.py::test_hosted_client_has_vendor_redirect_and_no_loopback` | The hosted client carries the configured vendor redirect and the workstream scopes, and no loopback URI; with no redirect configured no hosted client is written. (planned) |
| T-043 | `ARBORA-HARNESS-PLUGINS-R010.3` | `tests/harness_plugins/test_render_hosted.py::test_playbook_attaches_and_checkpoints` | The playbook names attach at start and checkpoint before finish, with the repository workspace key. (planned) |
| T-044 | `ARBORA-HARNESS-PLUGINS-R010` | Every child row. | See each child. |

## Quality and release proof

Focused: `uv run pytest tests/harness_plugins tests/api/ops/test_workstreams.py tests/api/ops/test_workstreams_served.py -q`. The release proof of `PIPE-RELEASE-R028` runs each harness validator on a generated bundle. Gates: the repository complexity, duplication, dead-code and KISS gates and the spec gates.
| T-045 | `ARBORA-HARNESS-PLUGINS-R011` | `Children `.1` and `.2`.` | One sign-in gives an MCP client the connector fleet (rollup). (planned) |
| T-046 | `ARBORA-HARNESS-PLUGINS-R011.1` | `tests/harness_plugins/test_signin_fleet_access.py::test_one_signin_lists_only_entitled_connectors_and_revocation_stops_calls` | Entitlement-scoped discovery after one sign-in. (planned) |
| T-047 | `ARBORA-HARNESS-PLUGINS-R011.2` | `tests/harness_plugins/test_render_signin_only.py::test_bundle_holds_door_endpoint_and_no_connector_settings` | The bundle connection sheet names the sign-in path, not connector settings. (planned) |
| T-048 | `ARBORA-HARNESS-PLUGINS-R012` | `tests/harness_plugins/test_render_skill_hooks.py::test_hooks_carry_only_the_listed_attributes` | Hook events report skill use through the door, with no prompt text. |
| T-049 | `ARBORA-HARNESS-PLUGINS-R013` | `tests/harness_plugins/test_layers.py::test_six_layers_add_only_and_removal_or_loosening_refuses` | Bundle configuration comes from six layers that only add. |
| T-050 | `ARBORA-HARNESS-PLUGINS-R014` | `tests/harness_plugins/test_persona_bundle.py::test_persona_set_and_always_on_rendered_and_unknown_refused` | A role persona selects the installed skill set. |
| T-051 | `ARBORA-HARNESS-PLUGINS-R015` | `tests/harness_plugins/test_skill_bundle_no_connector.py::test_mcp_json_inside_a_skill_refuses_the_bundle` | A skill bundle never carries its own connector file. (planned) |
| T-052 | `ARBORA-HARNESS-PLUGINS-R016.1` | `tests/harness_plugins/test_compose.py::test_no_endpoint_selects_the_local_stdio_door` | Model: the door kind is chosen once, local by default. |
| T-053 | `ARBORA-HARNESS-PLUGINS-R016.1` | `tests/harness_plugins/test_compose.py::test_endpoint_flag_beats_the_layer_key` | Model: the door kind is chosen once, local by default. |
| T-054 | `ARBORA-HARNESS-PLUGINS-R016.2` | `tests/harness_plugins/test_render.py::test_local_door_entry_per_profile_has_no_url_or_oauth` | Render: each profile writes the local door in its own MCP shape. |
| T-055 | `ARBORA-HARNESS-PLUGINS-R016.3` | `tests/harness_plugins/test_local_door_served.py::test_stdio_session_runs_as_the_signed_in_principal_or_refuses` | Engine: the local door runs as the principal the harness signed in with. |
| T-057 | `ARBORA-HARNESS-PLUGINS-R016.4` | `tests/harness_plugins/test_connector_command.py::test_add_list_remove_edit_only_the_fleet_file` | Command: connectors join the local door as stdio children. |
| T-058 | `ARBORA-HARNESS-PLUGINS-R016.4` | `tests/harness_plugins/test_connector_command.py::test_unknown_connector_refuses_and_writes_nothing` | Command: connectors join the local door as stdio children. |
| T-059 | `ARBORA-HARNESS-PLUGINS-R016.5` | `tests/harness_plugins/test_connector_recipe.py::test_recipe_lists_every_registered_connector_with_names_only` | Recipe: every bundle carries the full connector recipe. |
| T-060 | `ARBORA-HARNESS-PLUGINS-R016.6` | `tests/harness_plugins/test_local_door_served.py::test_bundle_with_no_endpoint_reaches_a_local_stdio_connector` | Hot-path proof: a bundle with no endpoint reaches a local connector. (planned) |
| T-061 | `ARBORA-HARNESS-PLUGINS-R017.1` | `tests/harness_plugins/test_workstream_tools.py::test_loaded_tools_are_recorded_bounded_and_deduplicated` | Record: the door records each loaded tool on the workstream. (planned) |
| T-062 | `ARBORA-HARNESS-PLUGINS-R017.2` | `tests/harness_plugins/test_workstream_tools.py::test_attach_preloads_current_tools_and_drops_gone_or_denied_ones` | Restore: attach preloads the recorded set. (planned) |
| T-063 | `ARBORA-HARNESS-PLUGINS-R017.3` | `tests/harness_plugins/test_workstream_tools.py::test_tools_survive_a_switch_from_claude_code_to_opencode` | Hot-path proof: tools survive a harness switch. (planned) |
| T-064 | `ARBORA-HARNESS-PLUGINS-R018.1` | `tests/harness_plugins/test_package.py::test_package_holds_the_tree_version_and_digest_only` | Package: one package per harness, built from the rendered bundle. |
| T-065 | `ARBORA-HARNESS-PLUGINS-R018.2` | `tests/harness_plugins/test_release_workflow.py::test_release_builds_and_publishes_both_plugin_packages` | Release: the packages publish with the arbora release. |
| T-066 | `ARBORA-HARNESS-PLUGINS-R018.3` | `tests/harness_plugins/test_harness_install_served.py::test_claude_code_installs_the_package_and_reaches_the_door_by_url` | Install proof: each harness installs the published package. |
| T-067 | `ARBORA-HARNESS-PLUGINS-R018.3` | `tests/harness_plugins/test_harness_install_served.py::test_opencode_installs_the_package_and_reaches_the_door_by_url` | Install proof: each harness installs the published package. |
| T-068 | `ARBORA-HARNESS-PLUGINS-R019` | `tests/api/ops/test_workstreams_served.py::test_first_attach_after_index_holds_the_code_line_and_a_repeat_does_not` | The attach context tells the agent when a code graph exists (rollup) (planned) |
| T-069 | `ARBORA-HARNESS-PLUGINS-R019.1` | `tests/api/test_workstreams.py::test_code_graph_line_is_added_only_when_the_index_has_a_symbol` | Behavior: the first attach context carries one line that names the code-intelligence reads (planned) |
| T-070 | `ARBORA-HARNESS-PLUGINS-R019.2` | `tests/api/test_workstreams.py::test_probe_failure_denial_and_timeout_leave_the_attach_unchanged` | Refusal: a failed code-graph read never blocks the attach (planned) |
| T-071 | `ARBORA-HARNESS-PLUGINS-R019.3` | `tests/api/ops/test_workstreams_served.py::test_first_attach_after_index_holds_the_code_line_and_a_repeat_does_not` | Hot-path proof: a harness session learns the code reads from its first prompt (planned) |
| T-072 | `ARBORA-HARNESS-PLUGINS-R020.1` | `tests/harness_plugins/test_render_opencode.py::test_door_url_setting_is_read_at_setup_or_no_door_is_registered` | Model: the package door is the URL setting. |
| T-073 | `ARBORA-HARNESS-PLUGINS-R020.2` | `tests/harness_plugins/test_harness_install_served.py::test_claude_code_installs_the_package_and_reaches_the_door_by_url` | Hot-path proof: an installed package reaches a door by URL. |
| T-074 | `ARBORA-HARNESS-PLUGINS-R020.2` | `tests/harness_plugins/test_harness_install_served.py::test_opencode_installs_the_package_and_reaches_the_door_by_url` | Hot-path proof: an installed package reaches a door by URL. |
| T-075 | `ARBORA-HARNESS-PLUGINS-R020.3` | `tests/harness_plugins/test_package.py::test_package_readme_names_the_door_setting_and_every_local_setting` | Docs: the package README names both modes and every setting. |
| T-076 | `ARBORA-HARNESS-PLUGINS-R021` | `tests/harness_plugins/test_local_door_served.py::test_first_local_start_generates_and_reuses_the_engine_settings` | Zero-config local start: the first local start writes its own engine settings. (planned) |
| T-077 | `ARBORA-HARNESS-PLUGINS-R022.1` | `tests/harness_plugins/test_always_on.py::test_declaration_has_four_groups_and_every_skill_resolves` | Model and composer: the bundle carries the declared set. |
| T-078 | `ARBORA-HARNESS-PLUGINS-R022.1` | `tests/harness_plugins/test_always_on.py::test_malformed_declarations_are_refused` | Model and composer: the bundle carries the declared set. |
| T-079 | `ARBORA-HARNESS-PLUGINS-R022.1` | `tests/harness_plugins/test_compose.py::test_bundle_carries_the_declared_skills_and_the_extras` | Model and composer: the bundle carries the declared set. |
| T-080 | `ARBORA-HARNESS-PLUGINS-R022.2` | `tests/harness_plugins/test_layers.py::test_a_layer_switches_a_group_off_and_the_rules_keep_layers_add_only` | Layers: a group is switched off, never a skill removed. |
| T-081 | `ARBORA-HARNESS-PLUGINS-R022.2` | `tests/harness_plugins/test_cli.py::test_bundle_with_a_group_off_carries_no_skill_of_that_group` | Layers: a group is switched off, never a skill removed. |
| T-082 | `ARBORA-HARNESS-PLUGINS-R022.3` | `tests/mcp_server/test_always_on_presented.py::test_instructions_name_the_set_within_the_bound_and_the_resource_serves_it` | The door presents the set first. |
| T-083 | `ARBORA-HARNESS-PLUGINS-R022.4` | `tests/harness_plugins/test_always_on_tier_served.py::test_first_start_seeds_the_tier_once_and_an_operator_choice_wins` | The engine's always-on tier is seeded once, an operator's choice wins. (planned) |
| T-084 | `ARBORA-HARNESS-PLUGINS-R023` | `tests/harness_plugins/test_always_on.py::test_set_cost_stays_in_budget_and_each_description_says_when_not_to_load` | The always-on set has a context budget. |
| T-085 | `ARBORA-HARNESS-PLUGINS-R024` | `tests/mcp_server/test_using_arbora_matches_served_contract.py::test_every_call_shape_in_the_skill_is_served_as_shown` | Exactly one skill teaches how to use arbora, and it is true. |
| T-086 | `ARBORA-HARNESS-PLUGINS-R024` | `tests/harness_plugins/test_always_on.py::test_no_text_teaches_the_old_call_shape` | Exactly one skill teaches how to use arbora, and it is true. |
| T-087 | `ARBORA-HARNESS-PLUGINS-R025` | `tests/mcp_server/test_pinned_tools.py::test_a_pinned_op_is_a_tool_with_the_same_authorization_and_preview` | A declared, small list of direct tools an operator may pin; the default is empty. |
| T-088 | `ARBORA-HARNESS-PLUGINS-R025` | `tests/mcp_server/test_pinned_tools.py::test_unknown_and_over_limit_pins_refuse_and_default_is_empty` | A declared, small list of direct tools an operator may pin; the default is empty. |
| T-089 | `ARBORA-HARNESS-PLUGINS-R026` | `tests/harness_plugins/test_guide_facts.py::test_every_shared_fact_is_in_the_skill_and_is_a_served_shape` | The guide pages and the skill say the same thing. |
| T-100 | `ARBORA-HARNESS-PLUGINS-R022` | Every child row. | See each child. |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-HARNESS-PLUGINS-R019.1` | ARBORA-HARNESS-PLUGINS-R019.1 | ARBORA-HARNESS-PLUGINS-R019.2 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R019.2 | n/a: idempotent-key | ARBORA-HARNESS-PLUGINS-R019.2 | ARBORA-HARNESS-PLUGINS-R019.3 | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R019.2` | n/a: no-input | ARBORA-HARNESS-PLUGINS-R019.1 | n/a: single-writer | n/a: all-or-nothing | n/a: idempotent-key | ARBORA-HARNESS-PLUGINS-R019.2 | ARBORA-HARNESS-PLUGINS-R019.3 | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R019.3` | n/a: fixture-only | ARBORA-HARNESS-PLUGINS-R019.2 | n/a: single-writer | n/a: all-or-nothing | n/a: fixture-only | n/a: fixture-only | ARBORA-HARNESS-PLUGINS-R019.3 | n/a: fixture-only |
| `ARBORA-HARNESS-PLUGINS-R020.1` | ARBORA-HARNESS-PLUGINS-R020.1 | ARBORA-HARNESS-PLUGINS-R020.1 | n/a: single-writer | n/a: all-or-nothing | n/a: idempotent-key | n/a: no-wait | ARBORA-HARNESS-PLUGINS-R020.2 | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R020.2` | n/a: fixture-only | ARBORA-HARNESS-PLUGINS-R018.3 | n/a: single-writer | n/a: all-or-nothing | n/a: fixture-only | ARBORA-HARNESS-PLUGINS-R020.2 | ARBORA-HARNESS-PLUGINS-R020.2 | n/a: fixture-only |
| `ARBORA-HARNESS-PLUGINS-R020.3` | n/a: no-input | n/a: no-dependency | n/a: single-writer | n/a: all-or-nothing | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R021` | ARBORA-HARNESS-PLUGINS-R021 | ARBORA-HARNESS-PLUGINS-R021 | ARBORA-HARNESS-PLUGINS-R021 | ARBORA-HARNESS-PLUGINS-R021 | ARBORA-HARNESS-PLUGINS-R021 | n/a: no-wait | ARBORA-HARNESS-PLUGINS-R021 | ARBORA-HARNESS-PLUGINS-R021 |
| `ARBORA-HARNESS-PLUGINS-R022` | ARBORA-HARNESS-PLUGINS-R022 | ARBORA-HARNESS-PLUGINS-R022 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R022 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R022.1` | ARBORA-HARNESS-PLUGINS-R022.1 | ARBORA-HARNESS-PLUGINS-R022.1 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R022.1 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R022.2` | ARBORA-HARNESS-PLUGINS-R022.2 | ARBORA-HARNESS-PLUGINS-R022.2 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R022.2 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R022.3` | ARBORA-HARNESS-PLUGINS-R022.3 | ARBORA-HARNESS-PLUGINS-R022.3 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R022.3 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R022.4` | ARBORA-HARNESS-PLUGINS-R022.4 | ARBORA-HARNESS-PLUGINS-R022.4 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R022.4 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R023` | ARBORA-HARNESS-PLUGINS-R023 | ARBORA-HARNESS-PLUGINS-R023 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R023 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R024` | ARBORA-HARNESS-PLUGINS-R024 | ARBORA-HARNESS-PLUGINS-R024 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R024 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R025` | ARBORA-HARNESS-PLUGINS-R025 | ARBORA-HARNESS-PLUGINS-R025 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R025 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
| `ARBORA-HARNESS-PLUGINS-R026` | ARBORA-HARNESS-PLUGINS-R026 | ARBORA-HARNESS-PLUGINS-R026 | n/a: single-writer | ARBORA-HARNESS-PLUGINS-R026 | n/a: idempotent-key | n/a: no-wait | n/a: no-boundary | n/a: additive |
