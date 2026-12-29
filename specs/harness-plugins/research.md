# ARBORA-HARNESS-PLUGINS — Research

This file records the extension points of each target harness, read on 2026-11-07. Each harness is an integration target, so this file names it by its profile identifier. The rows in requirements.md depend on these facts. A fact marked "to verify" needs a check on a live harness before its renderer row lands.

## Sources

| Profile | Source |
|---|---|
| `claude-code` | https://code.claude.com/docs/en/plugins-reference, https://code.claude.com/docs/en/plugins/marketplace-reference, https://code.claude.com/docs/en/hooks |
| `opencode` | https://opencode.ai/docs/plugins/, https://opencode.ai/docs/build/plugins/server, https://opencode.ai/docs/skills/ |
| `codex` | https://learn.chatgpt.com/docs/plugins, https://developers.openai.com/codex/hooks |
| `grok` | https://github.com/xai-org/plugin-marketplace, the skills, plugins and marketplaces page of the harness documentation |
| `devin` | https://docs.devin.ai/cli/extensibility/plugins, https://docs.devin.ai/cli/extensibility/hooks, https://docs.devin.ai/cli/extensibility/mcp/configuration, https://docs.devin.ai/cli/extensibility/skills, https://docs.devin.ai/cli/reference/configuration/global-vs-local (read 2026-12-28) |
| `google-antigravity` | https://antigravity.google/docs/plugins/, https://antigravity.google/docs/hooks/, https://antigravity.google/docs/mcp/, https://antigravity.google/docs/skills/ (read 2026-12-28) |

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

## `devin`

- **Plugins.** A plugin is a directory with a `.devin-plugin/plugin.json` manifest; only `name` is required and it must be lowercase alphanumeric with `-` and `.`. The harness also reads a `.claude-plugin/plugin.json` manifest and an Agent Plugins 1.0.0 root `plugin.json`. `devin plugins install <src>` installs from a GitHub source, a git source or a local directory; `--local` links the folder so edits apply live and `-y` skips the prompt. `devin plugins list|info|update|remove|prune` manage the installed set. Installation needs a signed-in `devin` account. There is no scanned plugin directory: the CLI records the install.
- **Parts.** `skills/<name>/SKILL.md`, `hooks.json` or `hooks/hooks.json`, `.mcp.json` with `mcpServers`, `agents/` and `rules/`. There is no `commands/` part.
- **Hooks.** The hook file holds top-level event keys with no wrapper: `{"UserPromptSubmit": [{"matcher": "", "hooks": [{"type": "command", "command": "...", "timeout": 5}]}]}`. The documented handler type is `command`; the timeout is in seconds. Events: `PreToolUse`, `PostToolUse`, `PermissionRequest`, `UserPromptSubmit`, `Stop`, `PreCompact`, `PostCompaction`, `SessionStart`, `SessionTitle`, `SessionEnd`. The matcher is a regular expression on the tool name; the tools include `skill`, `exec` and `mcp__server__tool`. Hook stdin always holds `session_id` and `prompt_id`; `UserPromptSubmit` adds `prompt`. No `cwd` field is documented. Hooks fail open: a failing hook never blocks the session. The hook output shape is `{"hookSpecificOutput": {"hookEventName": ..., "additionalContext": ...}}`, the shape of the shared runner. On the cloud surfaces only command hooks run and `SessionEnd` and `SessionTitle` do not fire.
- **MCP.** Config files: `~/.config/devin/mcp_config.json`, `.devin/mcp_config.json` and `.devin/mcp_config.local.json`; a legacy `mcpServers` block in `~/.config/devin/config.json` and `.devin/config.json` migrates at v3000.3. A remote entry holds `url`, `transport`, `headers`, `oauthClientId`, `oauthClientSecret`, `oauthResource` and `oauthScopes`; a local entry holds `command`, `args` and `env`. A plugin MCP entry may carry a client ID and scopes but never a secret. `devin mcp add|list|get|remove|login|logout|enable|disable` manage the servers; dynamic client registration is the default and `devin mcp login` runs the browser flow. To verify: the CLI's own OAuth redirect URI is not documented.
- **Skills.** Global skills live in `~/.config/devin/skills/<name>/SKILL.md` (XDG convention) and project skills in `.devin/skills/<name>/SKILL.md`; both use the same `SKILL.md` format.
- **Gaps.** The documented handler type is `command`, so hooks run the R007 runner. The skill tool is the lowercase `skill`, which differs from the `Skill` matcher of the `claude-code` layout, so no skill-end hook is rendered.

## `google-antigravity`

- **Surfaces.** The harness ships as a desktop app, a CLI (`agy`), an IDE extension, Remote Agents and a mobile surface. The plugin and hook facts below come from the Antigravity documentation.
- **Plugins.** A plugin is a directory with a `plugin.json` manifest at the root or under `.antigravity-plugin/`; the schema closes (`additionalProperties: false`) over `$schema`, `name`, `displayName`, `version`, `description`, `disabled`, `logo`, `suggestedPrompts`, `skills`, `author`, `homepage`, `repository`, `license`, `keywords` and `extensions`. The `name` is kebab-case and the CLI requires it. `agy plugin install <dir>` installs, `agy plugin validate --strict` checks and `agy plugin list --json` lists. An installed plugin unpacks read-only under `~/.gemini/config/plugins/<name>` and is replaced on update. To verify: the remove command name.
- **Parts.** `skills/<name>/SKILL.md`, `mcp_config.json` (the harness ignores `.mcp.json`), `hooks.json`, `agents/`, `rules/`, `sidecars/`, `scripts/`, `assets/`, `themes/` and `README.md`. A `commands/` directory is ignored.
- **Hooks.** `hooks.json` holds named hook groups: `{"<name>": {"enabled"?: ..., "SessionStart": [handlers], "PreToolUse": [{"matcher": ..., "hooks": [{...}]}], "PostToolUse": [groups], "PreInvocation": [handlers], "PostInvocation": [handlers], "Stop": [handlers]}}`. `SessionStart`, `PreInvocation`, `PostInvocation` and `Stop` take flat handler arrays; `PreToolUse` and `PostToolUse` take matcher groups. A handler is `{"type": "command", "command": "...", "timeout": ...}` with the timeout in seconds and a default of 30. Handlers run through the shell with the plugin root as the working directory and exchange JSON on standard input and output. Hooks fail open. Events: `SessionStart`, `PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop`. There is no native `UserPromptSubmit` event (the portable Agent Plugins 1.1.0 surface carries one, app-only), no compaction event and no session end event. Common hook stdin holds `conversationId`, `workspacePaths`, `cwd` and `hookEventName`. A `SessionStart` handler answers with `{"injectSteps": [{"userMessage": ...}]}`.
- **MCP.** The global config is `~/.gemini/config/mcp_config.json`; a workspace config at `.agents/mcp_config.json` is reported in the community forum, to verify. The file holds `mcpServers` with one entry per server: a standard input and output server holds `command`, `args`, `env` and `cwd`; a remote server holds `serverUrl` (a `url` field also works). OAuth runs automatically with PKCE, dynamic client registration and client ID metadata documents; an `oauth` block may hold a `clientId` and a `clientSecret`. The harness's own redirects are `https://antigravity.google/oauth-callback` locally and `https://antigravity.google.com/oauth/callback` for Remote Agents.
- **Skills.** Personal skills live in `~/.gemini/config/skills/<folder>/` and workspace skills in `<workspace-root>/.agents/skills/<folder>/`; both use the `SKILL.md` format.
- **Gaps.** No compaction and no session end event, so only the first-prompt intent renders. The `SessionStart` handler is the attach hook and its answer shape differs from the shared runner shape.

## Workspace survey

- Today the `claude-code` user config holds one hand-written `http` entry for the door. The user skill directory holds a large set of links to skill folders. The `opencode` workspace config holds one remote door entry with the native client ID and the fixed callback. R002.3 turns these into a `DUPLICATE_DOOR` refusal at install.
- `arbora/identity/client_contract.py` declares the native client and two loopback callbacks. R030.4.7 moves the callback list to the profile table.
- `arbora/console.py:main` already dispatches `identity reconcile` before server start. The `plugin` command follows the same form.
- No repository holds a plugin or marketplace file of the ecosystem today.
- The `universal-installer` skill of the catalog links skills into harness skill directories and patches harness MCP config. It holds a per-target frontmatter contract table. `US-CONTENT-R007.4` stops it from wiring the bundle profiles, so one door exists per harness. `US-CONTENT-R007.1` makes every skill pass the strictest contract as written, so the renderers copy skills unchanged.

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

## Code-graph line in the attach context: grounding and decisions

## Grounding

- Entry point: `arbora/api/ops/workstreams.py` (`handle_attach`), row `ARBORA-HARNESS-PLUGINS-R004.2`.
- Hook that calls it: `ARBORA-HARNESS-PLUGINS-R005.2`.
- Non-blocking hook rule: `ARBORA-HARNESS-PLUGINS-R003.4`.
- Context builder: `arbora/api/ops/workstreams.py:170` (`_context_of`), with `CONTEXT_BYTES` of 4096.
- Engine read: `MEDULLA-FEDERATED-QUERY-R654.8`, bound by `contracts/code-graph-presence.md`.

## Assumptions

- A-1: The attach context has room for one line of 160 bytes. Status: resolved-by-fact `ARBORA-HARNESS-PLUGINS-R004.2`. Decision: the row keeps the total at 4096 bytes or fewer.

## Gap sweep

- crud: ARBORA-HARNESS-PLUGINS-R019.1
- consumers: ARBORA-HARNESS-PLUGINS-R019.3
- config: ARBORA-HARNESS-PLUGINS-R019.2
- docs: n/a: the rows and this file document the change
- observability: ARBORA-HARNESS-PLUGINS-R019.2
- security-privacy: ARBORA-HARNESS-PLUGINS-R019.2
- performance: ARBORA-HARNESS-PLUGINS-R019.2
- deploy: n/a: the row adds no service and no image
- non-goals: n/a: hosted agents have no hook, and the playbook text is unchanged

## Contradictions

- same-repo: none found against `ARBORA-HARNESS-PLUGINS-R004.2` and `ARBORA-HARNESS-PLUGINS-R003.4`
- cross-repo-index: none found with `pipelines-hook spec-id-index`; the engine rows `MEDULLA-REPO-INGEST-R804.2` and `MEDULLA-FEDERATED-QUERY-R654.8` provide the reads
- constitution: none found
- ecosystem-boundaries: none found; arbora serves the reads and adds no policy table

## Alternatives

- A new `SessionStart` hook that probes the engine. Rejected: it adds a hook and a second path, and the attach call already runs once per session.
- A static note in every bundle. Rejected: it would name reads that an unindexed caller cannot use.

## Review

- Author: the authoring agent of the arbora spec lane
- Reviewer: an independent read-only review agent in a separate session
- R-1: cited files and the registry claim were checked against the tree. Closed by: ARBORA-HARNESS-PLUGINS-R019.1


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
