# ARBORA-HARNESS-PLUGINS — Research

This file records the extension points of each target harness, read on 2026-11-07. Each harness is an integration target, so this file names it by its profile identifier. The rows in requirements.md depend on these facts. A fact marked "to verify" needs a check on a live harness before its renderer row lands.

## Sources

| Profile | Source |
|---|---|
| `claude-code` | https://code.claude.com/docs/en/plugins-reference, https://code.claude.com/docs/en/plugins/marketplace-reference, https://code.claude.com/docs/en/hooks |
| `opencode` | https://opencode.ai/docs/plugins/, https://opencode.ai/docs/build/plugins/server, https://opencode.ai/docs/skills/ |
| `codex` | https://learn.chatgpt.com/docs/plugins, https://developers.openai.com/codex/hooks |
| `grok` | https://github.com/xai-org/plugin-marketplace, the skills, plugins and marketplaces page of the harness documentation |

## `claude-code`

- **Manifest.** `.claude-plugin/plugin.json`. Only `name` is required. A name must not start with the vendor prefix, so the plugin name is `arbora`. `version` pins the plugin; a command source derives the version from a hash of the copied files.
- **Parts.** `skills/<name>/SKILL.md`, `commands/`, `agents/*.md`, `hooks/hooks.json`, `.mcp.json`, `.lsp.json`, `output-styles/`, `monitors/monitors.json`, `bin/` and `settings.json`.
- **Settings.** Plugin `settings.json` applies only `agent` and `subagentStatusLine`. A plugin cannot set the main status line. Row R005.4 answers this gap with a command that the developer selects.
- **User config.** `userConfig` prompts at enable time. A `sensitive` value goes to the platform credential store. The bundle needs none, because the endpoint is known at generation time.
- **Path variables.** `${CLAUDE_PLUGIN_ROOT}` changes on update. `${CLAUDE_PLUGIN_DATA}` survives updates.
- **Hooks.** Handler types are `command`, `http`, `mcp_tool`, `prompt` and `agent`. An `mcp_tool` hook names server `plugin:<plugin>:<server>`, a tool and an `input` map with `${path}` substitution from the hook input. The tool text output parses like command stdout. The hook never starts an OAuth flow. Launch-time `SessionStart` and `Setup` hooks fire before MCP servers connect, so their `mcp_tool` hooks are skipped. `UserPromptSubmit` supports `mcp_tool` with a 30-second default timeout. Every hook input carries `session_id`, `transcript_path` and `cwd`.
- **Events.** `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PreCompact`, `PostCompact`, `Stop`, `SubagentStart`, `SubagentStop`, `SessionEnd` and others.
- **Marketplace.** `.claude-plugin/marketplace.json` with `name`, `owner` and `plugins`. Plugin sources: relative path, `github`, `url`, `git-subdir`, `npm`, `archive` and `command`. A `command` source prints the plugin directory path. The harness reruns it once per session. This is the point-of-use update channel of R005.3. Marketplace sources: `github`, `git`, `url`, `file`, `directory` and `settings`. A team can preload a marketplace with `extraKnownMarketplaces`.
- **Validator.** `claude plugin validate --strict` checks the manifest, the paths and the MCP entries.
- **Native client callback.** The native client contract already lists the fixed loopback callback of this profile.

## `opencode`

- **Loading.** The `plugins` array of the config file takes package names, local directories and objects with options. The harness auto-discovers `.ts` and `.js` files and package directories in the global plugin directory and in `.opencode/plugins/`. The `opencode plugin add|list|check|update|remove` commands manage plugins.
- **API.** A plugin is `Plugin.define({ id, setup(ctx) })` from one `@opencode/plugin` dependency. A plugin package may hold a server part, a terminal part, a desktop part and an RPC contract.
- **Server context.** `ctx` holds `app`, `location`, `options`, `storage` and the namespaces `agent`, `command`, `mcp`, `skill`, `tool`, `session`, `permission`, `credential`, `event` and others.
- **Hooks.** `ctx.session.hook` takes `prompt`, `context`, `compaction`, `generate`, `title`, `model.request`, `http.request`, `http.response` and `retry`. `ctx.tool.hook` takes `execute.before` and `execute.after`. `ctx.permission.hook("evaluate")` and `ctx.shell.hook("create.before")` also exist. `ctx.event.subscribe` streams server events.
- **Registrations.** `ctx.mcp.transform` sets, updates and removes MCP servers. `ctx.skill.transform` adds skills. `ctx.command.transform` adds commands. `ctx.agent.transform` updates agents but has no add method. `ctx.tool.transform` adds tools.
- **Skills.** The harness reads skills from its own global and project skill directories. It also reads two shared compatibility directories. The `skills` config array adds directories and HTTP catalogs.
- **Native client callback.** The native client contract already lists the fixed remote MCP OAuth callback of this profile.
- **To verify.** Whether a session hook can call a tool of a connected MCP server through `ctx`. If it cannot, the generated module calls the served HTTP operations with the runner credential of R003.2.
- **To verify.** Whether an agent can be added. The renderer adds agents only after this check; R006.2 registers none.

## `codex`

- **Plugins.** A plugin bundles skills, MCP servers and hooks. The manifest path is `.codex-plugin/plugin.json`; to verify on a live harness. The `/plugins` command installs from a configured marketplace. A repository marketplace is one source type.
- **Hooks.** Hook files load from the user and project config directories and from plugins. Hooks accumulate across layers. The events include `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PermissionRequest` and `Stop`. `PreCompact` and subagent events are reported in later versions; to verify. Hook timeouts are in seconds. The developer must trust plugin hooks before they run.
- **MCP.** Servers use standard input and output or streamable HTTP. The config file holds per-server overrides.
- **Skills.** The harness loads skills by description match or by name.
- **Gaps.** No MCP-tool hook type is documented, so hooks run the R007 runner. No session end event is documented, so no detach is sent. No status line extension is documented.

## `grok`

- **Plugins.** Plugins load from the project and user plugin directories and from a `--plugin-dir` flag. A plugin bundles skills, commands, agents, hooks, MCP servers and LSP servers in the shared layout.
- **Marketplace.** `.grok-plugin/marketplace.json` lists entries with `name` and `source`. A remote source pins a 40-character commit SHA. A local source names a directory.
- **Compatibility.** The harness documentation states that it reads the plugin, marketplace, skill, MCP and hook files of the `claude-code` layout. This is to verify. R009 reuses the shared layout either way.
- **Gaps.** The hook handler types are not documented, so hooks run the R007 runner.

## Workspace survey

- Today the `claude-code` user config holds one hand-written `http` entry for the door. The user skill directory holds a large set of links to skill folders. The `opencode` workspace config holds one remote door entry with the native client ID and the fixed callback. R002.3 turns these into a `DUPLICATE_DOOR` refusal at install.
- `arbora/identity/client_contract.py` declares the native client and two loopback callbacks. R030.4.7 moves the callback list to the profile table.
- `arbora/console.py:main` already dispatches `identity reconcile` before server start. The `plugin` command follows the same form.
- No repository holds a plugin or marketplace file of the ecosystem today.
- The `universal-installer` skill of the catalog links skills into harness skill directories and patches harness MCP config. It holds a per-target frontmatter contract table. `US-CONTENT-R007.4` stops it from wiring the four bundle profiles, so one door exists per harness. `US-CONTENT-R007.1` makes every skill pass the strictest contract as written, so the renderers copy skills unchanged.

## Hosted coding agent

- **Hosting.** A hosted agent runs on its vendor's machines and reaches remote MCP servers over the network, configured in the vendor's web settings. Nothing is installed on the developer's machine, and no hook runs.
- **MCP.** Remote servers over streamable HTTP, with OAuth or a static header. The OAuth redirect is a fixed vendor callback, not a loopback port.
- **Context.** Reusable instruction texts carry the door skills as one playbook text.
- **Reachability.** The agent can reach only a door endpoint the deployment has made reachable. Arbora does not expose anything for it; the deployment chooses the endpoint, the edge controls and the identity provider client (D8).

## Open owner decisions

| ID | Decision | Default in these rows |
|---|---|---|
| D9 | Whether a local workspace root also maps to its repository remote and branch, so a hosted session and a local session share one workstream. | No mapping: hosted sessions share a workstream only with other hosted sessions on the same repository and branch. |

## Owner decisions (resolved 2026-11-07)

The owner took the default of every decision. The rows above are written to these answers.

| ID | Decision | Resolution |
|---|---|---|
| D1 | Where the public marketplace catalog lives, if any. | No public catalog. Install writes a local marketplace file. |
| D2 | How the `opencode` module ships. | A template in the arbora wheel. |
| D3 | Whether hooks may write to arbora without a preview. | Yes, only the workstream operations, only on the caller's own session, with `Confirm.NONE`. |
| D4 | Declared skill list or engine selection per profile. | A declared list, empty by default, plus the two door skills. |
| D5 | What the workspace digest hashes. | The root path, hashed with the principal by arbora. Two worktrees are two workstreams. |
| D6 | Whether install may remove a hand-written door entry itself. | No. Install refuses `DUPLICATE_DOOR` and prints each removal step. |
| D7 | Whether the catalog installer keeps its other harness targets. | It keeps them; only the four bundle profiles move. |
| D8 | Whether Arbora exposes the door or the identity provider for hosted agents. | No (resolved 2026-11-16). The hosted profile is optional and customer-configured: a deployment that wants it declares its own reachable endpoint, edge controls and identity provider client. Arbora writes no exposure and never changes sign-in flows. |

## Verified on a live harness (2026-11-07)

- `opencode` 2.2.5 loads `Plugin.define` modules from `<config>/opencode/plugins/<name>/`. Its plugin context holds `mcp` with `list`, `transform` and `reload` only, so a hook cannot call a tool of a connected MCP server. R006.3 uses the hook runner.
- `claude-code` `mcp_tool` hooks substitute `${path}` in string values of `input` and never start an OAuth flow.

## Readiness of the whole spec: grounding and decisions

The sections below cover every row of this spec. The code-graph line of `ARBORA-HARNESS-PLUGINS-R019` keeps its earlier findings here.

## Grounding

- Console entry: `arbora/console.py:115` dispatches `arbora plugin` to `arbora/harness_plugins/cli.py`, row `ARBORA-HARNESS-PLUGINS-R001.4`.
- Profile table: `arbora/core/harness_profiles.py:99` (`PROFILES`) holds five profiles, row `ARBORA-HARNESS-PLUGINS-R001.1`.
- Bundle build: `arbora/harness_plugins/cli.py:271` (`build`) composes, renders and places one tree, row `ARBORA-HARNESS-PLUGINS-R001.4`.
- Composer: `arbora/harness_plugins/compose.py:180` (`compose_bundle`) and `arbora/harness_plugins/compose.py:172` (`choose_door`), rows `ARBORA-HARNESS-PLUGINS-R001.2` and `ARBORA-HARNESS-PLUGINS-R016.1`.
- Renderer: `arbora/harness_plugins/render.py:487` (`render`) and `arbora/harness_plugins/render.py:71` (`tree_digest`), row `ARBORA-HARNESS-PLUGINS-R001.3`.
- Tree checks: `arbora/harness_plugins/render.py:82` (`check_tree`) and `arbora/harness_plugins/render.py:106` (`skill_tree`), rows `ARBORA-HARNESS-PLUGINS-R001.6` and `ARBORA-HARNESS-PLUGINS-R015`.
- Door entry: `arbora/harness_plugins/compose.py:137` (`remote_door`) and `arbora/harness_plugins/render.py:231` (`door_entry`), row `ARBORA-HARNESS-PLUGINS-R003.1`.
- Install machine: `arbora/harness_plugins/install.py:80` (`transition`) and `arbora/harness_plugins/install.py:182` (`find_duplicate_doors`), rows `ARBORA-HARNESS-PLUGINS-R002.1` and `ARBORA-HARNESS-PLUGINS-R002.3`.
- Commands: `arbora/harness_plugins/cli.py:319` (`install_command`), `arbora/harness_plugins/cli.py:368` (`status_command`) and `arbora/harness_plugins/cli.py:410` (`login_command`).
- Hook runner: `arbora/harness_plugins/hook_runner.py:120` (`run`), rows `ARBORA-HARNESS-PLUGINS-R007` and `ARBORA-HARNESS-PLUGINS-R003.4`.
- Workstream operations: `arbora/api/ops/workstreams.py:309` (`handle_attach`) and `arbora/api/ops/workstreams.py:471` (`handle_record_tools`), rows `ARBORA-HARNESS-PLUGINS-R004.2` and `ARBORA-HARNESS-PLUGINS-R017.1`.
- Attach context: `arbora/api/ops/workstreams.py:267` (`_context_of`) with `CONTEXT_BYTES` of 4096 at `arbora/api/ops/workstreams.py:41`, row `ARBORA-HARNESS-PLUGINS-R019.1`.
- Attachment machine error: `arbora/api/ops/workstreams.py:82` (`IllegalAttachTransition`), row `ARBORA-HARNESS-PLUGINS-R004.5`.
- Tool recording: `arbora/fleet/multiplexer_ops.py:1062` (`_record_loaded_tools`), row `ARBORA-HARNESS-PLUGINS-R017.1`.
- Local connectors: `arbora/harness_plugins/connectors.py:115` (`add_child`), row `ARBORA-HARNESS-PLUGINS-R016.4`.
- Package and release: `arbora/harness_plugins/cli.py:558` (`package_command`) and `.github/workflows/release.yml:67` (`publish-plugin`), rows `ARBORA-HARNESS-PLUGINS-R018.1` and `ARBORA-HARNESS-PLUGINS-R018.2`.
- opencode module: `arbora/harness_plugins/templates/opencode/server.ts:121` (`setup`), row `ARBORA-HARNESS-PLUGINS-R006.2`.
- Local engine start: `arbora/mcp_server/composition.py:499` (`ensure_local_engine`), row `ARBORA-HARNESS-PLUGINS-R021`.
- Engine read for the code-graph line: `MEDULLA-FEDERATED-QUERY-R654.8`, bound by `contracts/code-graph-presence.md`.

## Assumptions

- A-1: The attach context has room for one line of 160 bytes. Status: resolved-by-fact `arbora/api/ops/workstreams.py:41`. Decision: the row keeps the total at 4096 bytes or fewer.
- A-2: The connector registry is the set of installed connector packages. Status: resolved-by-fact `arbora/harness_plugins/connectors.py:115`. Decision: no registry file is kept in this repository.
- A-3: A hosted agent needs a reachable door that Arbora does not expose. Status: decided D-6. Decision: the deployment declares the endpoint, edge controls and identity provider client.
- A-4: The served scope registry holds no committed scope list. Status: resolved-by-fact `arbora/identity/client_contract.py:57`. Decision: the native client contract declares the two workstream scopes.

## Gap sweep

- crud: ARBORA-HARNESS-PLUGINS-R002.2
- consumers: ARBORA-HARNESS-PLUGINS-R004.7
- config: ARBORA-HARNESS-PLUGINS-R013
- docs: ARBORA-HARNESS-PLUGINS-R020.3
- observability: ARBORA-HARNESS-PLUGINS-R012
- security-privacy: ARBORA-HARNESS-PLUGINS-R001.6
- performance: ARBORA-HARNESS-PLUGINS-R004.7
- deploy: ARBORA-HARNESS-PLUGINS-R018.2
- non-goals: n/a: hosted agents run no hook, and Arbora exposes no endpoint for them

## Contradictions

- same-repo: C-1 to C-10 below.
- cross-repo-index: none found. Every cited row of another repository exists in the index.
- constitution: none found. The workstream operations are served from the registry, and the engine holds the records.
- ecosystem-boundaries: none found. Arbora owns the door, the plugin command and its served operations.
- C-1: `ARBORA-HARNESS-PLUGINS-R001.1` and `ARBORA-HARNESS-PLUGINS-R001.7` name four profiles, but `PROFILES` holds five. Resolution: resolved `ARBORA-HARNESS-PLUGINS-R010.1` adds the `hosted` profile as the fifth.
- C-2: `ARBORA-HARNESS-PLUGINS-R004.6` names five operations and an `UNAVAILABLE` answer, but six are registered and neither scope is pending. Resolution: resolved `ARBORA-HARNESS-PLUGINS-R004.6` states the code behaviour.
- C-3: `ARBORA-HARNESS-PLUGINS-R003.4` says a hook without a credential prints `AUTH_REQUIRED`, but the runner posts without a token. Resolution: resolved `ARBORA-HARNESS-PLUGINS-R003.4` states the code behaviour.
- C-4: `ARBORA-HARNESS-PLUGINS-R005.2` says every hook is an MCP tool hook, but the skill hook of `ARBORA-HARNESS-PLUGINS-R012` is a command hook. Resolution: resolved `ARBORA-HARNESS-PLUGINS-R005.2` states the code behaviour.
- C-5: `ARBORA-HARNESS-PLUGINS-R005.4` says the status line shows the workstream, but it prints the install and credential states. Resolution: resolved `ARBORA-HARNESS-PLUGINS-R005.4` states the code behaviour.
- C-6: `ARBORA-HARNESS-PLUGINS-R013` maps a failed served read to a refusal, but a read timeout raises an unmapped error. Resolution: decided D-3.
- C-7: `ARBORA-HARNESS-PLUGINS-R016.5` says every bundle carries the connector recipe, but the hosted profile writes none. Resolution: resolved `ARBORA-HARNESS-PLUGINS-R016.5` states the code behaviour.
- C-8: `ARBORA-HARNESS-PLUGINS-R018.1` writes no partial package, but a refused validation leaves an unpackaged tree in `--out`. Resolution: decided D-3.
- C-9: `ARBORA-HARNESS-PLUGINS-R021` names settings generation and `LOCAL_SETTINGS_UNWRITABLE`, which no code holds yet. Resolution: decided D-4.
- C-10: Several rows cited moved files or renamed functions, for example `ARBORA-HARNESS-PLUGINS-R002.4` and `ARBORA-HARNESS-PLUGINS-R017.1`. Resolution: decided D-5.

## Alternatives

- A new `SessionStart` hook that probes the engine. Rejected: it adds a hook and a second path, and the attach call already runs once per session.
- A static code-graph note in every bundle. Rejected: it would name reads that an unindexed caller cannot use.
- Rewrite each row to match the code. Rejected: that changes the specified behaviour, so each gap is a contradiction instead.
- Drop a missing refusal code from a row. Rejected: the code is the contract a later change must meet.

## Decisions

- D-1: Clauses follow the code. A `Refuses:` clause lists the codes the cited code returns, including codes the row prose does not name.
- D-2: The readiness pattern needs an underscore in each code. A row that refuses only a single-word code, such as `UNAVAILABLE`, says `Refuses: none.` It names that code in its Outcome and failure-mode cells.
- D-3: Where code and row prose differ and the code is a defect, the row keeps the specified behaviour and its clauses state the code behaviour. Where the prose was only stale, the row states the code.
- D-4: A row with no code yet has clauses from its row text.
- D-5: Stale paths and function names were corrected from the code. Examples are `arbora/core/harness_profiles.py`, `remote_door`, `engine_send` and `arbora/fleet/multiplexer_ops.py`.
- D-6: Arbora exposes no door and no identity provider for hosted agents. This restates owner decision D8 above.

## Review

- Author: spec-readiness author agent ARB-C
- Reviewer: spec-readiness reviewer agent REV-HP
- Hand-checked rows: R001.1, R001.2, R001.3, R001.4, R001.5, R001.6, R002.2, R002.4, R003.1, R003.4, R004.2, R004.3, R004.6, R004.7, R005.2, R005.4, R007, R011.1, R013, R016.5, R016.6, R017.1, R018.1, R021. All carry the prefix ARBORA-HARNESS-PLUGINS-.
- R-1: R001.1 named four profiles in its prose and five in its Outcome. Closed by: ARBORA-HARNESS-PLUGINS-R001.1
- R-2: R004.6 said the scopes sit in `pending_engine_scopes.yaml` and the operations answer `UNAVAILABLE`, and it counted five operations. The file holds neither scope and six operations are registered. Closed by: ARBORA-HARNESS-PLUGINS-R004.6
- R-3: R003.4, R005.2, R005.4 and R016.5 prose overstated the code: no-credential hooks post without a token, the skill hook is a command, the status line prints install state, and hosted bundles have no recipe. Closed by: ARBORA-HARNESS-PLUGINS-R003.4
- R-4: R004.7 marked an existing test as planned. Closed by: ARBORA-HARNESS-PLUGINS-R004.7
- R-5: The R018.1 partial-failure cell cited a release row, but `package_command` validates after the tree moves into the out directory. Closed by: ARBORA-HARNESS-PLUGINS-R018.1
- R-6: The R011.1 test drives the multiplexer admission layer and expects `PermissionError`, not the gateway or the served `UNAVAILABLE`. The row now says so. Closed by: ARBORA-HARNESS-PLUGINS-R011.1
- R-7: R013 refuses `LAYERS_UNAVAILABLE` only for a door refusal; a 15 s read timeout is unmapped, which the author recorded as C-6. Closed by: decided D-3
- R-8: The earlier review line (cited files and the registry claim checked, closed by R019.1) is not lost. A-1 cites `workstreams.py:41`, A-4 and R004.6 carry the registry claim, and the Grounding keeps the R019.1 entries. Closed by: ARBORA-HARNESS-PLUGINS-R019.1
- R-9: R016.6 and R021 name tests and code that do not exist yet (no `LOCAL_SETTINGS_UNWRITABLE` in the tree); both rows are marked planned and C-9 records it. Closed by: decided D-4

## R016.3 amendment: the stdio session is the signed-in principal

- Finding: the row required the stdio session principal `local:<os user name>` with the operator role. The local-process authority of the host is deliberately credential-free and neutral: it names no user and grants no administrative scope. Deriving a role from the OS user name would add an implicit grant that no identity provider issued.
- Decision: the stdio door runs as the principal the harness signed in with (`arbora plugin login --harness <profile>`), with that principal's own roles and tenant, validated through the served JWKS path. With no stored sign-in it refuses with `AUTH_REQUIRED` and never falls back to the OS user. A stdio door started without a harness named keeps the neutral local-process authority unchanged.
- Release-blocked: the packaged local engine lifecycle and the no-listening-socket proof (the earlier first test of the row) and R016.6 and R018.3 need the packaged local engine, which waits for the medulla release. They are not built now.

## R016.4 and R016.5: the connector registry

- Choice: the registry is the set of connector packages installed in the environment. A package is a connector when it declares the connector entry point of the connector SDK; its name, version and settings names come from that declaration.
- Alternatives: a registry file kept in this repository (rejected: a second list that goes stale as connectors release) and a served registry read at bundle time (rejected: a bundle with no endpoint has no served door to read).

## R018 amendment: the release publishes what the npm workflow can build

- Finding: the release job called the shared npm workflow with inputs it does not declare (a package directory, a package name and a version). A caller that passes an undeclared input makes the whole release workflow invalid when the tag is pushed, so neither the plugins nor the wheel would publish. The shared workflow also checks the tag out afresh in each of its jobs, so a package built by an earlier job is never seen there.
- Decision: the release calls the shared workflow once per harness with `prepare`, which writes the package with `arbora plugin package` at the checked-out tag, and `working-directory`, which points the frozen install, the tag-version check and the publish at it. The package carries a lockfile that names no dependency, because the shared workflow installs frozen; npm never publishes a lockfile, so the published package is unchanged.
- Finding: the build renamed the staged tree into place, which fails when the staging directory and the target sit on different filesystems (a memory-backed temporary directory and a workspace volume). The build now moves the tree, renaming when it can and copying otherwise.
- R018.3 amendment: a headless harness run that calls `find` needs a model sign-in in a clean home and a running local door. Installing the package from a registry and the harness naming its door entry is the install proof; reaching a connector through the installed door stays the proof of R016.6, which waits for the packaged local engine and the engine release (the local engine still needs its request-context and secret settings before it starts, and connector admission needs an engine that records a release naming no source commit).
- Correction for R006: `opencode mcp list --standalone` answers before the private server has loaded the plugins, so an empty list there does not show that a plugin registered nothing. The opencode MCP list of a private server, read once the plugin is loaded, is the proof R018.3 and R020.2 use.

## R020: the published package reaches a deployed door by URL

- Decision (owner): a published plugin package connects to a deployed door over streamable HTTP, configured by URL, as its primary mode. The local stdio door stays the mode of a bundle written by an installed arbora, and its settings are documented in the package README. Zero-config local start is its own row (R021).
- Choice: one setting, `ARBORA_DOOR_URL`, read where the harness starts. claude-code expands a `${NAME}` setting in a plugin's MCP entry when it loads the plugin; the opencode module reads the environment at setup. Alternatives: a URL written into the package at build time (rejected: one package per deployment, and a URL in a public package), and harness plugin options (rejected: each harness names them differently, and claude-code has none for an MCP entry).
- Finding: the opencode module was written against an earlier plugin interface. On the current interface each transform and session hook resolves a registration that setup awaits, a command carries an `execute` function, the event domain is a stream the plugin iterates, the local MCP entry has no `enabled` key, and the remote entry names its OAuth fields `client_id` and `redirect_uri`. The door registered on the earlier shape, but the session-end and skill-end handlers never ran and the commands had no way to run.
- Local stdio settings: the packaged engine refuses to start without `GRAPH_SERVICE_AUTH_SECRET`, `MEDULLA_AUDIENCE`, `MEDULLA_TENANT`, `MEDULLA_POLICY_VERSION`, `MEDULLA_SIGNER_KEYS_JSON` and, with no identity provider of its own, `MEDULLA_REQUIRE_OIDC=false`; each refusal names the next missing setting. The stdio door needs the sign-in of R016.3 and the identity settings of the served door. A fresh store also needs the operator's system-identity admission and semantic provisioning before the first serve.
