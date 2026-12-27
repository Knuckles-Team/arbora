# Changelog

## [Unreleased]

### Before you upgrade

Read these eight points first. The other entries with "Action needed" are below under "Changed".

1. **Begin with an empty store.** A store of an earlier version does not start, and there is no converter. Back up the old store and keep it. Start arbora with an empty folder, run `arbora-identity setup`, then `arbora-identity add-approver`, and load your connectors again. What people and agents wrote only in arbora stays in the old store.
2. **The graph of a tenant can have a new name.** This concerns you when a tenant id has a dash, a dot, an underscore or a capital letter: `acme_corp` has the graph `tenant__acme-5fcorp____commons__`. Change the name wherever you wrote it yourself, for example in a query, a dashboard or a script.
3. **Choose who uses each connector.** A server that arbora calls with one login for everybody has readers and writers. Until you choose them, only the administrators use it. `fleet.status` shows `nobody_chose`. Use `fleet.server.set_readers`, or `readers` and `writers` in the fleet file.
4. **Groups are those of arbora's directory.** In a list of readers or writers, `group:<id>` means a group that `identity.groups.list` shows, with its id. The name of a group at your provider does not count there by itself. Name a role with `idm:<role>`, or fill the group with `identity.groups.set_members`. Remove the demand for a second factor from each group of arbora's own accounts, because nobody can enrol one in this version.
5. **A connector that keeps rights by `sub` needs the new ids.** Arbora now sends a person to a connector under the id of the engine, `usr:...`, and no longer under the subject of the provider. An entry with the old subject matches nobody. Replace the entries in the settings of the connector; `identity.users.list` shows the ids. An id never changes, a name can.
6. **A terminal program needs its own client at the provider.** `tuig` signs in with the public client `arbora-terminal`. Where arbora sets up the clients at your provider, it makes this one too. Otherwise create it: authorization code with PKCE `S256` only, no secret, callback `http://127.0.0.1:33421/callback`. Then name it in `AUTH_PERSON_CLIENTS`; without that, each start of an agent from the terminal asks for a preview first.
7. **Nobody who signs in can load an ontology.** `ontology.portable.import` and `deploy.ontology.import` work only for arbora itself and for the one person of an installation without sign-in. An administrator is refused too. Bring an ontology in with a connector pack.
8. **`dca.plans.set` is not offered.** No plan for recurring purchases starts or resumes in this version, because the part that would carry it out is not finished. A plan of an earlier version is not carried over, because the store is new. Do not count on purchases by a plan.

### Added

- A loaded session shows again what the agent said before each of its steps, and not only the steps and the last answer.
- You can carry out a recommendation that needs an approval. Ask with `eg.query.Decide`, let another person approve the record with `decide.recommendation.approve`, and send the record with the `approval_ref` to `decide.commit`. The one who asked commits it. This needs the right `agent:decision-write`, which only the role `administrator` has. Before, `decide.commit` refused every person.

- Your agents remember you, in every run and at every door. Before an answer, a run gets the few memories that are nearest to your request, each with its author and time. Kept is what you state or ask to keep, and a short result of a finished run. Before the first memory is kept, you read once what is kept and where to switch it off. New operations: `memories.list`, `memories.recall`, `memories.keep`, `memories.correct`, `memories.delete` and `memories.switch`. A run keeps nothing when it read a file, a secret, stored data or a connector that the operator did not name in `ARBORA_MEMORY`. Texts about money, health or places are refused by their words, and this check can miss one. The memory needs an embedding model at the engine; without one the run goes on and says so. When you delete a memory: "Deleted: no search or run finds it any more. A copy stays in the store's journal file." See `docs/mcp-server.md`.
- `finance.receipts.list` has the parameter `everybody`. It is for an administrator, and each such read has an audit entry.
- You confirm the removal of your own things yourself: a chat, a schedule, the link of a chat account. No operator has to approve it. A sign-in method of yours needs a second factor of the last five minutes, else an operator decides. A rule that an operator wrote still counts. An administrator ends the chat link of somebody else with `messaging.links.revoke`.
- You can work with arbora in a private chat, for example on Telegram. Ask for a code on arbora's page and send it to the bot as `/link CODE`. From then on each message starts a run as you, with the rights that you have at that moment, and the answer comes back whole and once. The next message goes on with the conversation; `/new` begins another one, `/stop` ends the run, and `/agent` and `/usecase` name who works. A restart loses no message. New operations: `messaging.links.code`, `messaging.links.list` and `messaging.links.remove`.
- When a run of a chat needs your word, the chat shows what waits and a link to arbora's page. No message in a chat approves anything.
- A conversation goes on also when you choose another agent for the next message. A yes stays with the agent that asked for it.
- `deploy/compose/local.yaml` starts arbora with its page on your own computer from one file, without a sign-in. It is reachable from this computer only.
- An agent can work in a folder on your computer over arbora's own door (`/acp`), with the rights that you have at that moment. Your client shows each change with its difference and each command with its text, and one yes counts for exactly that step, once. "Yes, in this session" covers changes inside the folder and reads at one connector only. After a restart or on another computer you load the session again and see what became of each step. `ACP_FOLDER_ONLY` limits an installation to the tools of the folder.
- Arbora says for each connector whether its system is an own one of the installation, an outside one or unknown. In a folder session a read at an outside or unknown system shows you what would leave. An administrator sets the mark; a connector that says nothing counts as unknown.
- The approval bypass has two parts now. Root of the host allows it to named people, and each of them switches it on at arbora's page after a new sign-in, for one session or for a time. It covers files and commands in a folder session and changes of arbora's own open page too, and it never covers rights and people. Everybody can end theirs from any client with `approvals.bypass.off`, and in a chat of a linked account with `bypass off`. **Before you upgrade:** `arbora-identity bypass on` and `off` are now `allow` and `forbid`, and a switch of before counts as off.
- A question about a connector call says why it stands by itself: the call pays, its words destroy, its arguments decide what it does, the server is not one of yours, or its pack does not say what it leads to. A write runs without a question of its own only when a reviewed pack of an own connector states it and names no consequence.
- A destroying word in an argument that chooses the operation, such as `method: DELETE`, makes the call destructive, whatever the tool declares.
- A tool with `_cmd_` in its name runs one fixed command. It counts as a plain write when the reviewed pack of an own connector states so and no argument takes a program, such as a script, a query or an expression.
- A database statement, a GraphQL request or a raw request of an own connector runs without a question when the connector finds that it destroys nothing. Otherwise the connector refuses it before any effect and you are asked as before. One wrong answer of a connector ends this for it until a person releases it with `fleet.server.release_hold`.
- A call to a connector with thousands of tools no longer waits while arbora reads all of their names again.
- The agents of arbora work with programs. The model writes a short program, and the program calls the tools; one request to the model can hold many calls. Every start gives the model this one way, and each call inside is judged as before. The object `program` in `ARBORA_RUN_BOUNDS` sets what one program may use.
- A program that needs the word of a person waits in its place and goes on after it. After 15 minutes the run is put aside: it holds nothing, goes on after the decision, and sends the approved call once. It also goes on after a restart of arbora. An A2A client sees `input-required` and the page of the question. A call that got a no is not asked again in the same run, and a run with 20 open or refused questions ends with `QUESTIONS_USED_UP`. After 20 changes of one program you are asked once whether it may go on. `wait_seconds`, `waiting`, `questions` and `changes` in `program` of `ARBORA_RUN_BOUNDS` change it.
- A run that goes on after a restart hides the secrets that it had read before. The engine operations `GetRunCheckpoint` and `PublishRunCheckpoint` are not served any more. Work that an earlier version kept of a run is not taken up; start such a run again.
- Arbora does not offer stored programs yet. Each run writes its own program.
- A refusal that says when to come again is now marked `retryable`, and the header `Retry-After` has the same seconds. Before, an agent that was still being set up was refused as if another try would not help.
- A run says which part it could not read before its first request, and `arbora_run_went_without_total` counts it. A refusal is never shown as a fault.
- A2A has one address, `/a2a`, and each of its methods is an operation of arbora with the same rights, limits, approvals and answers as over HTTP and MCP. New operations: `a2a.card.get`, `agents.tasks.push.set`, `agents.tasks.push.get`, `agents.tasks.push.list` and `agents.tasks.push.stop`.
- One budget holds for a run and all agents below it: tokens, cost or working time. Name it in `budget` of `agents.run`, or set `ARBORA_TREE_BUDGET` for every start, with `ARBORA_TREE_BUDGET_MAX` as the most that a person can name. When it is used up the run ends with `BUDGET_USED_UP`, and `agents.tasks.raise_budget` goes on with the finished steps. Without a budget the record says "no limit set". See `docs/model-capacity.md`.
- After signing in, an A2A client reads the card with the agents that it may start (`agent/getAuthenticatedExtendedCard`).
- A plain question finds its agents. For a request that names nobody, the engine looks for the use case that answers it and then for the one agent that speaks of it; only otherwise the assistant does it itself. The task record says in `choice` who was chosen, why, and what else came near. Name an agent, a template or a workflow to choose yourself.
- `ask` with "how can I ..." shows which agents would do it, in which steps, and what is missing. Nothing starts. The operation is `agents.plan`.
- The plan of `agents.plan` has a reference. `agents.run` with this reference in `plan` runs exactly the plan that you saw. When an agent of it changed, or after ten minutes, the start is refused and you ask for a new plan.
- A question that no stored workflow answers can now be done by several agents. A model proposes its parts once, the engine gives each part its agent, and parts that do not need each other run at the same time. The task says how the question was split.
- The use cases whose agents can start are stored as workflows of the engine after each loading of connectors.
- An agent run never counts as the person it works for, also after arbora took it up again or when it comes back with a token that it was given. It confirms no plan of its own and approves nothing.
- `slow_after_seconds` in the capacity section of a model says from when on an answer counts as slow. Before, each answer that took more than two seconds took a place away, so a model that thinks soon served one request at a time.
- A search no longer stops everybody else for several seconds. Before, each search built the description of every operation of arbora anew, and all runs and people waited meanwhile. The library of the models is loaded at the start and not by the first request.
- A busy arbora no longer ends its own runs as interrupted. The hold of a run is renewed on threads of its own.
- A slow engine no longer holds up all runs while it keeps the record of one. A run whose end was stored but not confirmed no longer shows `failed` after `completed`.
- The intent tools say what each of their parameters means, for MCP clients and for the agents of arbora. Before, a model had to guess them.
- A run whose model sends one refused call again and again ends with the reason `REFUSED_AGAIN`.
- A conversation has a memory. A run that goes on with a conversation, for example a chat in the web interface, reads what you asked the same agent before and what it answered. Before, each message began with an empty model. The earlier text is bounded, and secrets in it are masked. A request that several agents do in steps does not read the earlier talk yet, so say in it what they need to know.
- After you approve what an agent asked for, a later message in the same conversation sends exactly that call, once. The agent needs no argument again, because arbora takes them from the approved plan. The record of the run that asked shows how the call ended.
- One person can have 256 confirmations of held calls open at once, 32 before. `OPEN_PLANS_PER_PERSON` changes it. When all are taken, the oldest that no person is asked about makes room.
- A run with a call that left and brought no answer reads `needs_check`, and its message names the call. Before, it read as done.
- A short fault of the engine while an approved call goes out no longer ends the approval. The same call can be sent again.
- A short fault of the engine while arbora reads who you are no longer refuses your request. Arbora asks again up to three times: within about a second when the engine refuses at once, and never later than 4 seconds after the first try. The log names each fault.
- An approved call is sent once, also when two requests confirm it at the same moment or in two processes. Of two people who decide on one question at the same moment, one is told that it is decided.
- A stop of arbora just before an approved call goes out no longer costs the approval. The same call can be sent again.
- A run that ended with an unanswered question reads `open_questions` and says "Ended, 1 question to you is open." Before, it read as done.
- An approved call survives a restart of arbora. The key that seals its arguments is made once and kept with the other keys of the installation. `ARBORA_PLAN_SEAL_KEY_HEX` is no longer needed for several processes that share a vault or a volume.
- `runs.calls` says for each call of a run how it ended, from a closed list: done, asked a person, only planned, outside the limits of the run, denied, refused, not sent, failed at the system, or unknown.
- The directory sync (`ARBORA_LDAP_HOST`) and SCIM work with the documented rights of arbora. Before, both were refused at every change, so nobody lost a session or a role through them. Whom the directory disables or SCIM takes out now loses the sessions and tokens at once. Do not grant `identity:admin` to the arbora service identity for this: arbora makes the right for each single call. A SCIM user with an `externalId` is the same account as the person who signs in with this subject. SCIM now finds a person by `userName` or `externalId` and disables with the PATCH message of the standard; both were missing. `externalId` is required, the name of the credential is the id of the sign-in provider (`AUTH_IDP_ID`), a directory reaches only the people that it named itself at this provider and never the emergency account or a service, and what arbora does not support is answered with 501. Whom an administrator disabled in arbora stays disabled when the directory sends `active: true`; whoever disabled a person has to enable them. The guide on identity lists every call that works.
- A person whom arbora or a directory disabled can be removed for good. `identity.users.enable` takes `directory_too` for a person whom a directory disabled that no longer exists; `arbora-identity enable` has `--directory-too`.
- Enabling a person who was removed for good refuses with `USER_REMOVED`. Before, it named the last administrator.
- `ops.doctor` lists by id whom a directory wants out and who still has access, because arbora could not write that down.
- `confirm=true` in a connector call no longer replaces an approval. A tool that has this argument asks a person, and so does each call that brings it or a similar word such as `approved`, also when the tool calls itself a read. A tool without such an argument refuses it by name. Before, some of these calls ran without a question.
- When arbora disables or removes a person and can not record that, it goes on trying for 12 seconds. After that the call refuses with `ACCOUNT_CHANGE_UNRECORDED`. The account was set then, but another change under way can undo it. If the engine refused, the message says so. Look at the account, and send the same call again.
- `ops.doctor` lists by id who is active although arbora or a directory disabled them. Disable or enable such a person once more to repair it.
- A program run also starts when the temporary folder has a long path: arbora then uses `XDG_RUNTIME_DIR`. Without a short folder the refusal says to set `TMPDIR`. Before, it failed without a reason.
- A connector that is registered, changed or enabled while arbora runs is read at once. Before, it waited for its first use or up to 30 minutes.
- A toolset or client that an agent opens straight to a server refuses a tool that would ask a person, and names `fleet.call` as the way to go. Before, such a call ran without a question.
- `tasks/pushNotificationConfig/set` takes `token`, the token of your receiver. Arbora keeps it as your secret and sends it to that address only. **Before you upgrade:** `tokenRef` is refused with `PUSH_TOKEN_REFERENCE_REFUSED`; register such targets again with `token`. Each notification is signed with a key that arbora makes for the registration; the answer shows it once as `signatureKey`. Before, the token was the key.
- A peer hub that an administrator registers names a secret below `tenants/<tenant>/` of the vault. Others are refused with `SECRET_REFERENCE_REFUSED`. **Before you upgrade:** move these secrets there and register again. The operator can name any secret in `a2a_peers.yml`.
- `webhook.memory.subscribe` takes no `secret_ref` any more. Arbora makes the signature key for each registration, and the answer shows it once as `signature_key`. **Before you upgrade:** nothing is sent to a memory webhook of before. Register each again and give its receiver the new key. The log counts them at the start, and `webhook.memory.list` marks them with `register_again`.
- A connector whose address changes while arbora reads its release stays unproven until it is read at the new address.
- Arbora connects only to the address that it judged when it reads a new connector, sends a notification or a memory webhook, calls a peer hub, signs in at a remote server or reads a file of a message. **Before you upgrade:** name private hosts of memory webhooks in `A2A_PUSH_ALLOWED_PRIVATE_HOSTS`, of peer hubs in `MCP_HTTP_ALLOWED_PRIVATE_HOSTS` and of a remote server's sign-in in `OIDC_HTTP_ALLOWED_PRIVATE_HOSTS`. A proxy in a TLS profile is refused for these requests; send them through an egress gateway instead.
- `arbora-identity` ends the older tokens of a person who loses a right; its first call to the engine ran out of time before.
- You connect your own account at a server that asks for one, with and without sign-in at arbora. A refused call names the page, and `arbora open --connect <server>` opens it on this computer. The page shows what the provider allows. Arbora renews the token, keeps it for you alone, and deletes it when you disconnect; the page says when the provider was not told or an old version is left in the secret store. Without sign-in and without a secret store it lies in a sealed file that a program under your user can read. `docs/fleet.md` says how to declare such a server.
- You call the tools of a server that asks for your own account, also when it brings no pack of arbora. An administrator confirms them once with `fleet.server.admit`; `fleet.catalog.refresh` shows the call for it. From then on everybody who may use the server finds these tools, and each person calls them with an own account. What nobody confirmed, and what the server changed since, asks at each call.
- Every field of a server in `mcp_config.json` counts: the tools that `disabledTools` switches off are in no list and can not be called, `required_scopes` and `requires_actor` are demanded, and the limits hold. Arbora does not serve an entry with an unknown field or a value of the wrong kind; the log and `fleet.status` name the server and the field, and the other servers run on. A flag is `true` or `false`, not a text. `docs/fleet.md` lists the fields.
- The switches of a server in `mcp_config.json` also hold for a toolset or a client that an agent opens straight to it, however its address is written. An external server and one that is switched off are not opened that way.
- `fleet.server.register` answers `SIGN_IN_BEFORE_ADMISSION` for a server with a login provider that `mcp_config.json` does not name, and says why a server that answers only after a sign-in stays pending. No account of a person is used at an address that nobody approved.
- An administrator can admit an outside server that `mcp_config.json` names. The admission holds after a restart.
- A connector may have any number of tools, prompts, resources and skills. The lists of the MCP door no longer end at 1,000 items; they are answered in pages. A list that changes while arbora reads it is read again from its start, and a part is never taken for the whole.
- The health report says in `compute_capacity` how many processor cores arbora may use and what sets the limit: the processor affinity or the quota of the container.
- Arbora serves while it still publishes its decision schemas, deployment library and built-in agents. `/health/ready` names in `publications` how many are open. What needs one of them says that it is not ready yet. A failed publication is tried again until it succeeds.
- Arbora also serves before it has compared the default approval rules. `/health/ready` names the state in `approval_seed` (`not_attempted`, `seeding`, `seeded`, `retry`). A plan that needs a rule waits for them; while they are missing it cannot be confirmed, and an approval rule cannot be changed. `retry` keeps the host not ready, as before.
- `/health/ready` names `content` while the prompts, skills and ontologies of the installed packages are not there yet, or cannot be read.
- After a restart with an unchanged fleet, arbora lists the tools of its connectors before their servers have answered. Each server first proves its release; `fleet.servers` shows `proof_running` until then, and a call waits for the proof. Afterwards arbora compares the lists of each server with its pack and shows the result in `compared`.
- Arbora takes the finished pack that a connector release brings along, with one request, and checks it against the release. A pack with another digest is refused by name. A connector whose release has no pack is read as before.
- Arbora refuses the pack of a connector whose wheel declares another connector (`PACK_OWNER_MISMATCH`), and a pack that
  a recorded release does not name (`PACK_NOT_RECORDED`).
- `fleet.servers` and `fleet.status` say in `record_refused` why the release of a connector can not be recorded. For a pack of another connector both names are there. Before, only the log had them.
- A start with an unchanged fleet lists no component again. Arbora keeps the list by connector and asks the engine once which packs have changed. A call is always judged by the engine's own record of the tool, never by the kept list.
- `fleet.servers` shows `not_confirmed` for a connector whose pack this start has not compared with the engine yet. Its tools can be called in the meantime. A start compares all connectors with one answer of the engine and writes nothing when nothing changed.
- An agent run no longer confirms its own plan, in every mode. While the engine has no experience with an ordinary write, the plan of a run files an approval item and its person decides, once, for exactly that call: in the inbox, or by sending the call with its `plan_ref` from the web client. The same question is one item, a refused call is not asked again, and a run asks about at most 20 calls. `find` shows in `free_in_run` which writes a run does without a question.
- `memory.write` takes `scope: run`: notes of one agent run, which only this run finds and which end by themselves. A write into the person's own memory asks the person when a run wants it.
- A failed tool call is an answer to the agent run and no longer ends the run as failed. `skills_friction_report` files its report again. `knowledge_flag` says that it is not available in this version.
- Without sign-in you sign in at the web interface with `arbora open`, and your confirmation of a plan is its approval. What can not be undone needs your click on the page: a program with the local secret can be an agent, and it can no longer confirm its own deletion. What an agent run asks for waits for your decision on the page. The page is always there, also beside stdio and without `ENABLE_WEB_UI`; then it shows only decisions. It needs `arbora[overstory]`. `arbora open` finds the running arbora, and an answer that waits for you names the command that opens it. After an hour without use you open the page again. Before, the page refused everybody and such a call waited for an approver who does not exist.
- A connector on a network port can demand a key of every caller. Name the setting with the key in the connector's entry as `listener_key_ref`; arbora sends it to this address only. A missing or wrong key refuses this one connector and is shown in `fleet.servers`.
- An approved call that can not be undone now runs on a connector without an identity of its own. Arbora signs the approval for this one call. For a connector that arbora starts there is nothing to set; a connector on a port names the setting with the shared key as `voucher_key_ref`.
- An approval of a connector call holds when the connector then states a milder effect for the tool. A stricter effect, other arguments or another definition still ask again. An approval also ends with the release of the connector; when the proven new release states that the tool only reads, the call runs as a read.
- `arbora-identity bypass` also covers a connector tool that destroys. Arbora says to the connector that nobody looked at the call, and judges the person, the session, the client, the time and the tool again when the call leaves. Money is never covered. A tool that destroys is covered only when its connector says what its calls lead to and names no money. A tool whose name is about buying, credits, a subscription, a renewal, a bill or a spending limit always waits for you, and so does a raw request, a query, a shell or a browser. After a call without a certain answer you decide the next call of that tool.
- Submitting and closing a plan run no longer carries the person's rights to approve to the engine.
- While a connector call that `arbora-identity bypass` covers still runs, the next call of the same tool is refused with `CAPACITY_THROTTLED` and can be sent again later. The bypass covers a tool only while arbora holds the proof of the release that declares it.
- Without sign-in the local person reads the pages and prompts of a connector. Before, `fleet.resources.read` and `fleet.prompts.get` answered `INTERNAL`.
- A reviewed stop of an order or payment tool runs at once, also while the release of its connector is not proven.
- After a restart a destructive connector call is refused with `UNAVAILABLE` until arbora has read the connector again, for ten minutes at most. It files no approval.
- A server whose address arbora may not reach is refused with `ADDRESS_NOT_ALLOWED` and the setting that opens it: at its registration, in its status and at each call. A name that leads to a private address counts as one, and so does an address with a slip of the pen; the other servers start as usual. **Before you upgrade**, name in `MCP_HTTP_ALLOWED_PRIVATE_HOSTS` every host of a connector that leads to a private address, also one with `https` and a service name of a cluster: it worked without the setting before and is refused now. The start names the servers that the setting shuts out in one line. Before, a call ended in a time-out or as an unknown tool.
- The servers of a client configuration that arbora opens for the harness are judged by their address like all others, follow no redirect and sign in with a fixed token only. A TLS profile that names a proxy is refused there with `PROXY_NOT_ALLOWED`: a proxy would connect to an address that nobody judged.
- The list of agents names each agent by the id of its own row. An `agent_id` that a row claims is not read, so nobody can put a prompt under the id of another agent.
- One odd entry no longer empties a list of the page: it is left out, or shown by its id when only its name is missing. The page shows tools, skills and workflows again. `/api/enhanced/tools`, `/api/enhanced/skills` and `/api/enhanced/workflows/capabilities` answered 503 in every mode. They show what the caller may see.
- `POST /api/dashboard/hydrate/{source}` answers a sync that waits for a confirmation with its plan. Before, it answered 500. `POST /api/dashboard/daemon/start` says that nothing is started from there.
- `agents.tasks.cancel` answers `INVALID_ARGUMENT` for a text that is no task id, `NOT_FOUND` for a task that you do not have, and the task itself when it had ended. Before, each was `INDETERMINATE`.
- `fleet.servers` shows under `tools_not_served` which tools a connector leaves out because they move money and would ask nobody.
- Arbora hands a task to a connector again that names its task support only when it is asked for it.
- A connector tool that writes and is named after spending, such as `buy_credits`, asks for a confirmation also when its connector does not call it destructive.
- A run that arbora does for you (an agent, a plan, a process, a workflow) no longer holds your right to decide or read approvals, also when you signed in at a provider. You decide them yourself as before.
- A connector call that was refused before it began answers `CHILD_NOT_EXECUTED`. When a connector on a pipe or on a port gives no readable answer to a call that may change something, the answer is `INDETERMINATE` and no longer `UNAVAILABLE` or `CHILD_REFUSED`. This also holds for an error page of a proxy and for a protocol error of the connector. A tool can not claim itself that it was not executed. The answer names the server, the tool and the audit reference to check with.
- An administrator who signs in with a provider confirms changes of the whole installation, for example a setting, a role or a backup, by signing in again there. This needs the claim `auth_time` and the address `/auth/fresh/callback` at the provider. `ARBORA_CONFIRM_ACR` and `ARBORA_CONFIRM_AMR` demand a certain method.
- The only approver of an installation who signs in with a provider can approve their own request by signing in again there. `approvals.decide` and `approvals.get` name the page as `console_url`. An own payment needs a proven second factor: name in `ARBORA_CONFIRM_ACR` or `ARBORA_CONFIRM_AMR` what your provider says about one. Without sign-in nothing pays.
- A connector call that pays follows the rules for money everywhere, also under a stored approval rule: your own confirmation does not approve it, another approver goes first, and it always asks. Arbora reads it from the class of the tool, from what its connector says that it leads to, and from its words. An approval says `money`.
- `AUTH_PERSON_CLIENTS` names further programs, for example a terminal program, in which a person starts an agent without a preview. The web client always counts. Every other client gets a preview first.
- `arbora-identity setup` prepares sign-in with any OpenID Connect provider from the settings alone. Everybody whom the provider signs in can work at once: read, keep their own data and start agents. `ARBORA_ADMIN_CLAIM`, `ARBORA_EDITOR_CLAIM` and `ARBORA_APPROVER_CLAIM` name who may do more, `ARBORA_REQUIRED_CLAIM` who may come in at all.
- `arbora-identity disable --person <name>` locks a person out from the host, and `arbora-identity enable` lets them in again. `arbora-identity end-sessions` ends all sign-ins and running agents of a person who may sign in again. None of them needs the web interface or the provider.
- Arbora makes the key that signs its own tokens and the key of the sign-in cookie at the first start and keeps them. `arbora-identity rotate` replaces the signing key; `rotate --stolen` also refuses everything made with the old keys.
- The names of the role and group claims are settings, and arbora also reads them from the access token and the userinfo endpoint. A refused sign-in says why, and names a missing claim.
- `ingest.sources.list` and `ingest.packs.list` name in `unavailable` the connected servers that did not answer, and show the rest. Before, one silent server failed the whole list.
- A refusal for a missing right at the engine names that right in `missing_scopes`. Before, it was a bare `ACCESS_DENIED`.
- Arbora does not use an engine that holds the data of another installation. It stops with `ENGINE_STORE_DIFFERS` and names the two settings that solve it.
- `jobs.cancel` cancels a job that your schedule or `program.optimize` queued.
- The chart, the Swarm stack and Compose can mount your `mcp_config.json` read-only (`arbora.mcpConfig.secretName`, `stack.mcp.yml`, `compose.mcp.yaml`). `arbora deploy render` mounts it read-only too and sets `ARBORA_MCP_CONFIG_FILE` in place of `MCP_CONFIG`.
- Arbora fetches the token of the identity broker itself and renews it before it ends. Set `IDENTITY_BROKER_CLIENT_ID` and `IDENTITY_BROKER_CLIENT_SECRET_REF`; `IDENTITY_BROKER_TOKEN_URL` is needed only when the broker uses another token endpoint. While the identity provider does not answer, arbora keeps serving and `/health/ready` reports `sign_in` as unavailable.
- One function decides whether an approval counts. It names the person, reads the approver group at the moment of use, compares the whole request, and needs an engine that reserves the decision record for its System identity.
- `agents.tasks.list` and `agents.tasks.get` name the run of a task in `run_id`, for the `runs.*` reads. It is set before the run starts; `state` says whether the task runs.
- `arbora-identity add-approver` names the first person who may approve. It runs on the host only; a further approver is added with the approval of the present one.
- The sign-in answer says when an installation has no administrator yet.
- `messaging.channels.list` shows the channels that the operator allows in `MESSAGING_CHANNELS`, and `messaging.send` sends one message to one of them after a person has approved exactly this message. The default channel is always allowed.
- `memory.write` takes `expires_in_s`. No read or list returns the entry after its end. The next write with an end time in the same namespace removes the ended content; until then it is still in the store.
- `charts.describe` says in text what a rendered chart shows.
- `execution.run` on a host that cannot isolate a program says why, not only which layer is missing.
- `arbora-identity setup` prepares sign-in with an OpenID Connect provider in one run, from the settings alone. `ARBORA_ADMIN_CLAIM`, `ARBORA_EDITOR_CLAIM` and `ARBORA_APPROVER_CLAIM` say who gets more rights than a new person. It checks arbora's own clients at the provider first and names what is missing.
- `arbora-identity rotate --stolen` replaces arbora's own keys at once and refuses what the old ones signed.
- Arbora does not place orders or payments in this version. It prepares them; you carry them out at the exchange or the bank. Before, a connector call could place an order. This holds also for emerald-exchange releases that do not declare their payment tools: 0.18.0, 1.0.1, 2.2.0, 2.3.1 and 2.3.15 as installed, and 0.10.0 as read from its source. Payroll runs, balance and credit changes and checkout pages of erpnext-agent 2.6.1, craft-suite-api 0.9.1 and postiz-agent 2.6.0 ask one person for each call. So does the creation of a bank account in ERPNext. A general ERPNext tool shows that person the document type, the document and the method. A payment tool of another connector that does not declare itself as one asks a person for each call, unless its connector declares it as a plain write.
- `ontology.portable.import` and `deploy.ontology.import` count only from a person on the approval page. Connector packs keep their own way.
- A person stops their own run at once in the web interface, without a confirmation.
- A person can chat, save their own settings and write to their own memory at once in the web interface, also while the engine has no experience with it yet. What the agent wants to change still waits for a confirmation. A coding tool that you sign in over MCP still gets a preview.
- A decision on the approval page takes effect at once, also while the engine has no experience with it yet. `standing_authorizations.json` cannot name `approvals.decide`.
- An approval item shows its request. Secret values are masked, and an item says when a value is masked.
- For arbora's own operations an approver reads the values that matter, for example which person joins which group. A change of an approval rule shows the present rule beside the new one.
- `approvals.list` and `approvals.get` return named fields for the exact call, who asked, when, why and how many people decide. Only a person who may decide reads the call; who asked reads the state. `approvals.get` also says whether the reader could approve or deny now, and what is missing.
- An approver reads the address and the command of a server to be registered, and the issuer of a sign-in provider.
- One approval covers an operation and the one connector call that this operation makes. The approver reads the server and the tool, and the rules of both must be satisfied.
- The start names each role that the process identity needs for approvals and lacks, and says when nobody can approve yet.
- Operations that a person confirms on the console get their plan without a setting. `ARBORA_PLAN_SEAL_KEY_HEX` (64 hexadecimal digits) is needed only when several arbora processes share these reviews; without it a review ends when arbora restarts.
- For arbora's own operations an approver reads the values that matter, for example which person joins which group.
- `AUTH_APPROVAL_CLIENTS` names the clients through which a person approves, for example the client of the web interface. A person may then approve what an agent or a run asked for under their login. What they asked for on the same page still needs a fresh second factor.
- A refusal of an operation that waits for approval names the approval item, who can approve it, where, and why it waits.
- A destructive connector tool without an approval rule can be approved: one person with the role `operator` decides about this one call, within 24 hours. The item says `gate_source: builtin`. A tool that moves money stays refused.
- Every call that pays through a connector asks a signed-in person with a second factor, also when the tool calls itself a read. At a payment system each call that is no read counts as a payment; `FLEET_PAYMENT_SERVERS` names such a server that declares nothing itself. A raw request, a query language or a command always asks unless it only reads. Any write whose arguments hold an IBAN, or an amount with its currency, counts as a payment as well, except for reviewed bookkeeping tools of the released connectors.
- `FLEET_ALWAYS_ASK` names servers that administer access, secrets or hosts. A person approves each of their calls (`all`), or each that is not a declared read (`changes`). Name the servers that hold secrets in this setting, and switch off their tools that return a secret. An assistant signed in with your login has your rights, also for these servers. A server set to `all` answers only a direct call: agent runs, plans, programs, tool tasks and sources that arbora reads by itself are refused with `direct_call_required`.
- A connector tool that makes or changes a credential, or gives or takes access, asks one person for each call: 182 tools of the released connectors, for example a new user, an invitation, an access token, a role or a shared file. Before, they ran as an ordinary write. The approver reads who gets which right on what, and never a credential.
- `arbora-identity bypass on` lets arbora approve by itself what one named person asks for, for eight hours or up to thirty days. It is off by default and only root of the host switches it. While it is on, anything an agent of that person reads can lead to a critical action without a stop. It never covers payments and orders, nor a connector tool that does not say what it does. Each execution is recorded first, the person sees it in `approvals.list` and gets a message at each switching on and once a day. `approvals.bypass.get` shows whether it is on. See `docs/identity.md`.
- For a connector that does not declare its secret arguments, an approver reads the values that the tool's schema fixes, for example the method, and that the target is not shown.
- **People can run agents under their own account.** Arbora's process works on a run only when the engine names the person who submitted it. It asks before each model request and each tool call whether that person is still active and still holds the right. A run that may not go on ends as failed and says why. A person can stop their own run while it works; it then ends as canceled, and what it did before stays done. The answer and the events of a run stay readable for its person. This needs an engine that lists `ClaimWorkItem.expected_submitter`; with another engine arbora refuses the run before anything is started.
- A write over HTTP that waits for a confirmation answers with its plan and with how to send it back: the same request with the header `Arbora-Plan-Ref`. `arbora tools run` shows such a call and asks yes or no; without a terminal it prints the plan, and `--plan` confirms it. A connector tool that declares a read is not asked about.
- The approval item of a payment shows long texts whole, up to 8,192 characters each and 48 KB together, so a paid order with a long prompt can be approved. `approvals.get` names in `always_open` what a page never folds.
- The approval item of a payment lists amount, currency, recipient and the account it is paid from as fields, each value beside its argument, and names every argument that stands in no field. A request with a number that is not finite is refused over HTTP. A name that mixes writing systems is pointed out.
- A connector can declare that an argument is an identifier and no secret (`scion/plainArguments`); the approval item then shows it although its name sounds like a credential.
- Nobody can approve a payment of which a value is hidden, by any way: a masked amount or payee, a text that is too long, or a tool that does not say which arguments are secret. Only a credential that the connector declares secret may be hidden. The refusal names the argument.
- Signs that nobody sees or that turn the reading order, such as U+202E, are written out wherever an approver reads the arguments of a call. Very long arguments no longer hold up other callers while they are made readable.
- A client configuration that is not valid is refused with the field at fault and without its content. A file refuses an address with `ADDRESS_NOT_ALLOWED`, as a mapping does.

### Changed

- `decide.commit` takes `request` with `record` and `approval`, and needs `agent:decision-write` in place of `decide:commit`. The answer is the stored record. A commit without a needed approval answers `APPROVAL_MISSING`, and one with the approval of another record `APPROVAL_DIGEST_MISMATCH`.
- An operation that arbora refuses to every caller is not offered: `approvals.receipt.issue`, `approvals.receipt.spend`, `approvals.step.admit`, `approvals.step.report`, `harness.evolution.adopt` and `order.proposal.confirm`.
- `eg.graph.FinanceReceiptList` is not offered. `finance.receipts.list` shows your receipts.
- The service identity of arbora no longer needs `finance:read` and `finance:propose-order`. You can take both roles from it.
- `chats.delete` answers `removed_from_view` in place of `deleted`. The engine keeps the earlier text of a chat for now, and the answer says so.
- An operator sets an approval rule with `approvals.rules.set` and takes it back with
  `approvals.rules.remove`; a served Arbora refused both before. Arbora's own rule counts again at
  once. A first rule that asks less than Arbora's own now waits for an operator too, and no rule
  can lock everybody out. `approvals.rules.list` shows the rules that concern you, who set them
  and when. A rule for two people is refused, because nobody could approve under it.
- An approval rule that an operator stored stands above every bypass, also when it says the same as the rule that Arbora brings. Each rule names who wrote it, and a request says `above_every_bypass`.
- **A server that Arbora calls with one login for everybody now has readers and writers.** Until
  you choose them, only the administrators use it, or the person whose login it is. Before, every
  signed-in person could read there. `fleet.status` shows each server where nobody chose. Open it
  with `fleet.server.set_readers`, or with `readers` and `writers` in the fleet file.
- An operation that fails before anything left arbora says what was wrong, for example the missing right or field. The answer "outcome unknown" stays for a change that was really sent.
- When the engine refuses a request, the log of arbora says why. The caller reads the code and, where a setting or an object is missing, the next step.
- The readers that an administrator sets for a server from the configuration file now take effect and stay after a restart. Before, they were stored and had no effect.
- `artifact.*`, `finance.import.*`, `ingest.quarantine.list`, `ingest.maintenance.run` and `maintenance.paper_shortfall.run` are not offered in this version, because each lacks a part that it needs.
- `policy.source.bind` has no parameter `approver` any more. The approver is the person who is signed in.
- `a2a.team.get` answers `NOT_FOUND` for a run without a team. A team exists only while the channel of the caller is down, so other starts write less and begin sooner.
- **Before you upgrade:** a refusal over A2A has its code and reason in `error.data.error`, as over HTTP. The numbers `-32011` to `-32019` are gone, except for a stream that lost events.
- **Before you upgrade:** `tasks/pushNotificationConfig/set` takes `taskId` and `pushNotificationConfig` with `url`, `id` and `token`, as the protocol says. A task can have several addresses.
- **Before you upgrade:** a message over A2A that sets a field which only arbora writes is refused with `INVALID_ARGUMENT`.
- A call that a person has to confirm is answered over A2A with `CONFIRMATION_REQUIRED`. Nothing sent over A2A confirms it; the person decides on the page of arbora.
- **Before you upgrade:** a program that starts agents over A2A needs what it needs over HTTP. Name the client of a terminal program in `AUTH_PERSON_CLIENTS`. Otherwise a new arbora refuses its first starts with `CONFIRMATION_REQUIRED`. A service sign-in can not start agents in this release.
- **Before you upgrade:** the graph of a tenant has the name that the engine keeps for it. This concerns you only when a tenant id has a dash, a dot, an underscore or a capital letter: `acme_corp` now has the graph `tenant__acme-5fcorp____commons__`. Arbora makes the new graph at the start and copies nothing. Load your connectors again, which fills it from the sources. What people and agents wrote only in arbora stays in the old graph, and this release does not move it. Keep a backup of the store when you need it.
- The public A2A card is at `/.well-known/agent-card.json` only. `/a2a/.well-known/agent-card.json` is gone.
- `message/send` answers with the reply. Before, it was refused where no check of replies was set up.
- The refusal of the daily limit of runs says that it is this limit, and in `retry_after_s` when to come back.
- A start also checks the variables of the connector SDK and names those with a value that the SDK cannot read, for
  example a word where a number belongs. In this release it is a warning; the next release refuses such a start.
- Arbora serves its tools before it has read the skills, prompts and ontologies of the installed packages. A request for
  one of them waits until all are there, and is refused as `CONTENT_LOADING` after 20 seconds. Before, a package with
  unreadable content stopped the start. Now the tools work, requests for content are refused as `CONTENT_NOT_LOADED`,
  and the check `installed_content` of the health report names the package.
- The installation instructions for `uv` compile the Python files at once (`--compile-bytecode`). Without it the first
  start is several seconds slower, and every start where the installation cannot be written to.
- A connector call that only reads and brings no idempotency key is written to the audit only. Sent twice, it reads twice. With a key it is answered from the first answer, as before.
- Arbora reads a person's account, token times and rights once for each request instead of several times. After any wait it reads them again: at the use of a plan or an approval, before each step of a plan or run, before a call that waited for its connector, before each batch of a sync, and at each renewal of a stream.
- Upgrade arbora in place: an older arbora can not read the stored registration of a server once this version has noted a failed release proof in it.
- `access.leases.list` and `access.leases.get` show a plan or an approval without the request it is about. `identity.mode_transition` accepts only `external`. The directory sync leaves the emergency account alone and reports who is missing in the directory. A masked value on the approval page says what kind of value it hides. Ending the sessions of a person says that the session at the provider stays. A stream ends when its person may no longer come in.
- A connector that is ready is imported at once and does not wait for the ones before it; 16 packs go into the engine at the same time. While the fleet starts, `fleet.servers` no longer reads every stored connector again after each answer of a server.
- Every tool of a configured connector asks a person for each call until its release is proven, or until an administrator has confirmed the connector's tools and effects once. `fleet.servers` shows the call that confirms them. A new tool asks again.
- An approval of a connector call counts only for the tool as it was when the person was asked. A tool with another description or input schema makes the plan stale.
- The audit records an operation that was refused, with the status `denied` and the reason. The observer calls a request `admitted` only when it ran or was reserved, and `held` when its plan waits for a person.
- Each call of a connector tool asks the engine whether it still holds the tool. A withdrawn tool is refused at the next call, a newer pack counts at once, and without an answer of the engine the call is refused.
- A connector that is switched off, fails its release check or is confirmed in one arbora process counts so in every other process on the same engine at the next use. Prompts and resources follow the same rule as tools.
- The list of client sessions reads a fixed page of the engine, whatever page the caller asks for, and a limited number of pages for each request. Revoking a session record that arbora itself did not write stops no runs of another person.
- Prompts and resources of a connector are refused where a call of its tools is refused: when the connector is taken out, and inside an agent run, a plan or a program when the operator lists the server as one with secrets.
- An operation for arbora itself is refused to every other service account.
- The audit entry of a connector call names a release that is not proven.
- A sync job belongs to the person who asked for it: they see its source, change its priority and stop it. `ingest.jobs.cancel` also stops a running sync, before its next batch. An administrator sees and stops every job. `source_id` is left out for anybody else, and `ingest.sources.sync` also needs `work:submit`, which `kg:write` includes.
- Arbora needs scion-sdk 0.18.0 or newer and does not start with an older one. The message names the installed version; `MCP_SDK_FLOOR_ENFORCE=warn` starts it anyway, but a connected source then writes no record.
- `schedules.delete` needs a confirmed preview by the owner, and no longer a fresh sign-in on the console.
- **Action needed for `ARBORA_AUTH_MODE=none`:** a request must now send the local secret or come from arbora's own page (`arbora open --port <port>`). A2A with the secret is refused, and the HTTP entry and hooks of a harness plugin get 401; use the local (stdio) entry.
- Everybody who may sign in can start agents, go on with their own chats and stop their own tasks. `agents.run` and the operations on one's own tasks ask for `work:write` instead of `kg:write`; whoever holds `kg:write` keeps them. An agent changes shared data only when its person may.
- A harness plugin holds no agent files, and the `agents` list of its install record is not read. Run a registered agent through `act` with `agents.run`.
- **Action needed: a store of an earlier version does not start.** Arbora now creates the graph of a tenant with the type `Tenant`, so that each person who holds the tenant's role can use it. Earlier versions created it as `Team`, which the engine opens only to its creator. When arbora finds such a graph it stops and names it. Back up the store, then start with an empty one; this version has no converter.
- Each person has their own names for memory files. Two people can use the same name for different documents. A document that was saved before the upgrade stays in the engine but is not listed any more; save it again from its text.
- **Action needed: roles named `kg:write` or `kg:admin` in the tokens of people open nothing by themselves any more.** Set `ARBORA_EDITOR_CLAIM` (for example `roles=kg:write`) and `ARBORA_ADMIN_CLAIM`, then run `arbora-identity setup`. Arbora writes one line to its log when it meets such a role without `ARBORA_EDITOR_CLAIM`.
- **Action needed: people have new names.** A person is known by the id that the engine gives them (`usr:...`), no longer by the provider's subject. Entries that an earlier version stored under the subject are not carried over: a person starts with empty settings, memory and chats, and grants or policies that name a subject no longer match. Services keep their names.
- **Action needed: run `arbora-identity setup` once after the upgrade.** With `--wait` the installation starts it beside arbora, and `/health/ready` shows how it ended. Beside a provider arbora offers no sign-in with a password. The rights of a person come from the engine's directory, not from the token alone. A role such as `kg:admin` in a token gives nothing without a rule.
- **Action needed: people sign in at your provider with the client for people.** Set `WEBUI_OIDC_CLIENT_ID`, `WEBUI_OIDC_CLIENT_SECRET` and `WEBUI_ORIGIN`, and register `<WEBUI_ORIGIN>/auth/callback` at the provider. `WEBUI_AUTH_MODE=eg` is refused at the start. The provider must give signed access tokens (JWT) that name arbora as their audience. Sign-in with SAML is not offered.
- **A person's access token may live 90 minutes**, so the usual tokens of Okta and Entra ID work. `ARBORA_PERSON_TOKEN_MINUTES` changes it, at most to `120`. Arbora asks at each request whether the person may still come in. A sign-out ends the session on the server and refuses the person's earlier tokens; other devices renew theirs by themselves, and running agents go on. When an administrator ends all sessions of a person, their running agents stop before the next step. The refusal names the setting. **Action needed when the tokens of your services live longer than 5 minutes:** shorten them at the provider, or set `ARBORA_SERVICE_TOKEN_MINUTES`, at most to `120`. The operations API did not check this before. `arbora-identity setup` measures a real token and says what to set.
- An older token never brings back a role that a newer one took away.
- `arbora-identity setup` stops with `SETUP_ROLE_DIFFERS` and names the role when `person`, `editor` or `administrator` already exists with other rights. It changes nothing in that role. Keep your own rights under another role name, remove the role that setup names, and run setup again. The rights of these three roles follow from the operations of the installed version.
- **Action needed: a service that starts agents needs a link in the engine's directory.** It was created as a person before.
- Arbora does not start with more than one identity provider, with a provider for anybody and no `ARBORA_REQUIRED_CLAIM`, or with another provider than the one its store was set up with.
- **Action needed: `fleet.call` can no longer hold a standing authorization.** Arbora does not start while `standing_authorizations.json` has a row whose `op` is `fleet.call`; the message is `standing_authorization_invalid` and names the file and the row. Remove that row before the upgrade. If such a row is added while arbora runs, every grant in the file is revoked until the row is removed. Such a grant covered every tool of every connector. An unattended caller that needs a connector tool needs an approved plan for each call.
- **Action needed: `fleet.call` is judged by the tool it calls.** The autonomy question, the approval rule, the plan and the audit entry use the action class `fleet.call:<server>:<tool>`.
  - Trust that the engine recorded for `fleet.call` as a whole does not carry over. A tool that writes needs a confirmed plan until it has clean outcomes of its own.
  - An existing approval rule for `fleet.call` stays valid for each tool without a rule of its own. To gate one tool differently, call `approvals.rules.set` with `action_kind` set to `fleet.call:<server>:<tool>`.
  - A tool that declares neither `readOnlyHint: true` nor `destructiveHint: false` now counts as destructive and needs an approved plan; it counted as a write before. Without an approval rule for the tool or for `fleet.call` one person with the role `operator` approves each such call. Install connector versions that declare the effects of their tools to be asked less often.
- **A2A `message/send` that waits for the reply is refused before the agent runs.** It ran the agent and then refused the reply, because arbora has no reviewer for replies yet. The error is `-32004` with reason `OUTPUT_REVIEW_UNAVAILABLE`. Use `message/stream`. A send with `blocking: false` works as before. This version does not review agent replies. A reply over `message/stream`, and a task that is read after `blocking: false`, is returned without a review.
- **A chat channel starts no agent in this version.** A turn needs the sender's own verified session, which comes in a later version. A listed sender gets a sentence that says so, and `/help` and `/status` still answer. `/tools` is no longer a built-in command. Use the web interface, a terminal client or A2A.
- The process identity needs three more roles: `node:write`, `identity:read` and `observe:read`.
- **The process identity needs five more roles: `capacity:read`, `capacity:admin`, `lease:read`, `security:check` and `admin:backup`.** Without them the operations below and `ops.backup` answer `UNAVAILABLE`. Arbora uses them only for a person whose own right it has just checked.
- **Operations that no person could call can be called now.** The engine gives the scopes `capacity:*`, `lease:read` and `security:check` to services only. A person now needs `ops:read` for `capacity.throttle.status`, `capacity.throttle.receipt.get` and `access.leases.*`, `ops:admin` for `capacity.throttle.set_mode` and `capacity.lease.revoke`, `identity:read` and `graph:read` for `access.check`, and `work:read` for `capacity.agents.running` and `capacity.lease.get`. A service that read these with `capacity:read` or `lease:read` needs the new scope. `capacity.lease.request`, `.start`, `.renew` and `.release` are offered to services only.
- `access.share.grant` with named grantees shares the node with them only, and the result says who reads it. Sent again without names it withdraws the last one; revoke the share first to open the node to the whole tenant. This needs the engine 3.3.6 (ARBORA-IDENTITY-R651).
- After an upgrade, run `arbora-identity add-approver` once. Until then nobody can approve, and each refusal names this step.
- `arbora-identity` commands make themselves a credential for one run of at most five minutes. The service identity needs no administrator role.
- **Arbora offers one tool surface: `find`, `ask`, `why`, `write`, `act` and `manage`.** The same six tools are served with and without `GRAPH_SERVICE_ENDPOINTS`. The older action tools (`graph_*`, `engine_*` and others) and their REST routes are no longer offered.
- An engine that arbora starts itself is used like one that you name in `GRAPH_SERVICE_ENDPOINTS`. When arbora cannot start it, the message names that setting and `MEDULLA_BIN`.
- `ops.doctor`, `ops.config` and `policy.read` answer with the checks, the settings and the policy of the running arbora. They needed parts before that no start of arbora built. An agent run can not read them.
- The methods with which an operator administers the engine are no longer offered one by one, because every call to them was refused. The operations `ops.*`, `policy.*` and `identity.*` do this work.
- A refusal says its reason more often. Short reasons that arbora writes itself were kept back in the log.
- Arbora starts without a secret store. Only a connector that reuses a person's credential then refuses.
- An operation that would refuse every call is not offered: `process.plan`, `process.run`, `process.approvals.list`, `process.approval.decide`, `access.share.grant`, `access.share.revoke`, `access.ownership.plan`, `access.ownership.apply`, `browser.observe`, `browser.act` and `development.run.start`.
- The two app launchers `graph_task_progress_app` and `graph_trace_waterfall_app` are gone. Their pages showed no data.
- An agent run that names a tool gets the six intent tools, and no older action tool.
- Approvals that were asked for or given before the upgrade do not count. Ask for them again.
- An approval step of a process run is an item of the approval inbox. `approvals.list` and `approvals.decide` replace `process.approvals.list`, `process.approval.decide` and the `grant_approval` action of `graph_governance`.
- A person's own confirmation on the console counts as an approval only while this person is the only one who can approve, and only within five minutes after a second factor.
- State that arbora acts on can not be written through the generic key-value and lease operations of the engine.
- `arbora-identity add-approver --even-if-one-exists` adds one more approver on the host when no present approver can approve any more. The present approvers get a message, and the audit chain records it first.
- **Action needed: name the client of your approval page in `AUTH_APPROVAL_CLIENTS`.** While the setting is empty, each decision needs a session of arbora's own sign-in with a fresh second factor, also for a request of a service. The same holds for these operations: add, change, admit, switch or remove a server, register an outside agent, admit an application, switch tools and skills, activate or bind a policy, set the mode of a project, share a federation source, delegate a finance grant, sync secrets, approve an elevation, review a policy, accept or reject a proposal of the evolution, of the development or of the curation, apply a drift repair, create a connection of a source, endorse an asset. The engine methods that do the same (`eg.*`) are treated the same. None of them works over MCP or inside another operation. **Known limit:** an agent that works under a person's login and holds the scope can still promote a skill tier (`skills.tier.promote`) and ship a harness edit; give the scopes `skills:review` and `harness:edit` only to people whose agents may do that. Name only a client that signs in people through a browser. An automated setup registers its servers in `mcp_config.json` before the start.
- Without sign-in, these operations count only on arbora's own page on the same computer. MCP calls, programs with the local secret and agent runs get `POLICY_DENIED` with the reason `local_page_required`. **Known limit:** a program under your own account can open that page as you can.
- Arbora refuses a decision record that states who approved it. `decide.recommendation.approve` keeps the approval of the person who calls it in the engine and answers its reference, `approval.approval_ref`. Name that reference as `approval` in `decide.commit`; before, the approval itself stood there. An engine method that carries other engine methods (`eg.cluster.BranchWrite`, `eg.transactions.ApplyChangeEnvelope*`) takes ordinary calls only.
- An administrator holds three rights of the engine by name: `service:read` for its state and load, `request:cancel` for own running requests and `service:control` for those of others. Run `arbora-identity setup` again after the update, so that the roles carry them.
- While the action rules in the store, or the file that `ACTION_POLICY_PATH` names, cannot be read, actions wait instead of running, and a damaged rule holds what it names. New: `policy.action_rules.list` and `policy.action_rules.remove` for a person with the role `operator`, and the health check `action_rules`. New rules go into the file that `ACTION_POLICY_PATH` names.
- Arbora no longer stores the result or the error text of a connector call. Repeating a call that already ran answers `already_done: true`, not the first result. Results that an earlier version stored stay in its data; treat that data and its backups as secret.
- Scheduled curation does not run in this version. `ARBORA_CURATOR_TICK_S` is `0` by default. The readiness report shows the curator as not available in this version.
- **Arbora checks an agent before each run.** A run gets its instructions and its tools only from the agent's own library record. Each refusal says its reason in a sentence, before anything is started.
  - **Action needed if you changed a built-in agent.** The built-in agents run only with exactly the content that arbora ships. A changed one is refused with `agent_changed`; save your version under a new name. A saved agent that sets limits, model settings or contracts in `runtime`, or another model or ontology than the shipped one, is refused too, because a run does not apply them yet. Removing a tool or skill stops every agent that names it. Arbora publishes only the ones that are missing, and an agent that an administrator removed stays removed.
  - An agent you saved needs a skill, and may use only the skills that arbora ships and the tools that a run offers.
  - `agents.run` refuses a skill that is not the agent's own, unless the run names a workflow that holds it.
- A message that names its agent in `metadata.agent_id`, `agentId`, `agentName` or `agent` is refused unless `metadata.agent_name` names the same one; only that field is read. It ran on the default agent before.
- **A command of an MCP server needs an approval, and an entry of your `mcp_config.json` is one.** Where people sign in over the network, Arbora starts a command that this file names if the file is on a read-only mount, or if it and its folder belong to root and Arbora can not write them. Where you use Arbora alone, a file of your own account counts too, and an entry that is new or changed after the first start waits until you confirm it on Arbora's page. **Action needed: check these rights before you upgrade.** If others can write the file, its commands do not start, and its remote servers get no login and no declared header until you correct the rights. In a container, put the file on a read-only mount and name it with the new setting `ARBORA_MCP_CONFIG_FILE`. A command that came any other way starts only after an administrator approved exactly this command with `fleet.server.approve_endpoint` in the console, and the engine must protect the server records (medulla 3.3.6 or later). `fleet.servers` shows each server that waits, with the call to use.
- **Action needed: an installation that serves people over the network with a sign-in starts only the commands of installed connectors from `mcp_config.json`.** Set `MCP_STDIO_PROHIBITED=false` to allow other commands there, such as `npx`, `uvx` or a shell.
- A pending remote server is probed without its declared credential and only on public addresses until a person approved its endpoint.
- **`fleet.deploy_watch.dispatch` and `fleet.reconcile.run` need `fleet:control` and a confirmed plan, and only a person may call them.** Before, `mcp:delegate` was enough to roll a service back with probes that the caller supplied. The plan names the connector, the tool and the workload that it changes.

### Removed

- `MESSAGING_SENDER_PRINCIPALS` and `MESSAGING_BURST_MAX_S`. Each person connects their own chat account with a code. Where people sign in, `MESSAGING_ALLOWED_SENDERS` has no effect any more, and arbora says so at the start.
- `agents.plan_run`, with which a client handed in a plan of its own. Start agents with `agents.run`: name the use case in `workflow`, or ask in your own words and the engine finds the agents. `agents.plan` shows the plan before a start. With it go the codes `USECASE_APPROVAL_UNBOUND`, `USECASE_APPROVAL_OPEN`, `USECASE_APPROVAL_DENIED`, `USECASE_PHASE_OUT_OF_ORDER` `USECASE_RUN_TRANSITION_ILLEGAL` and `USECASE_RUN_UNAVAILABLE`, and the five prompts `delegation-*`.
- `phases` in the data of a use-case prompt. It names the `workflow` with its inputs instead, and the text of the prompt starts `agents.run` with it. The run holds the order and asks before each change.
- The second A2A address `/a2a/agent` and the A2A server that a connector started itself. Agents run in arbora and are reached at `/a2a`. `ARBORA_AGENT_MODEL` has no effect any more.
- `arbora.plan/confirm`, the tool `graph_a2a` and the operation `chats.fork`.
- Reading over A2A without a token. The public card needs none. An arbora without sign-in takes its local secret as the token.
- The check of a reply before it is shown. No version could switch it on completely; a later one brings it for all doors.
- **Action needed for servers with a provider of their own:** the settings `REMOTE_OAUTH_PROVIDERS_JSON` and `REMOTE_OAUTH_SUCCESS_REDIRECT_URL`, the field `redirect_uri` of a provider and the routes `/api/providers/*` and `/api/oauth/callback` are gone. Declare the provider in the entry of its server, register `<web interface>/auth/connect/callback` at the provider, and connect each account again.
- `resources.list` and `resources.spawn` are gone. They were other names for `capacity.throttle.status` and `agents.run`, and the first always answered `INVALID_ARGUMENT`. Call the two operations by their own names.
- `GET /api/fleet/approvals` and `POST /api/fleet/approvals/grant` are gone. Use the operations `approvals.list` and `approvals.decide`. The desktop app still calls the two until its own next release: decide in the web interface until then.
- `messaging.alert` is gone, and the alert intake sends nothing to a chat. Arbora keeps each alert as an event. A later release lets an agent read the alerts first and tell a person what matters. Remove a row for `messaging.alert` from `standing_authorizations.json`: arbora does not start with a row for an operation it does not have.
- `POST /api/fleet/pause` and `POST /api/fleet/kill` are gone. They changed the state of sessions without asking whose they are. Stop a run with `agents.tasks.cancel` or in the web interface.
- `federation.sources.register` and query plans no longer take a Cypher text for a database outside. Reach a graph database through its connector with `fleet.call`, and another engine with UQL.
- **Action needed: arbora writes no memory file to a disk any more.** Memory files were copied to the folder `MEMORY_FILES_ROOT`; the engine keeps every revision, and nothing read the copies. The setting has no effect now. Arbora does not delete the folder; look through it and remove it.
- Sign-in with SAML. Use a provider with OpenID Connect; Keycloak can stand between.
- `ingest.submissions.create` and `ingest.pipeline.run`. They stored a job that nothing worked on. Sync a source with `ingest.sources.sync`, or read a page and keep it with `research.web`.
- `browser.desktop_action`, `bus.dispatch`, `ingest.repositories.index` and `market.forecast.sample`. Each lacks a part that this version does not have, so every call was refused. `bus.send` sends a message to a participant.
- `evolution.loops.status`, `evolution.loops.run` and `evolution.loops.pause`. Nobody could stop a run that they had started, and nothing in arbora creates a loop that can run. Use a schedule: `schedules.create`, `evolution.schedules.list`, `schedules.pause`, `schedules.resume` and `schedules.delete`.
- The setup code and its web route. The command `arbora-identity claim --username <name>` creates the first administrator.
- A SAML sign-in that starts at the provider. SAML starts at `/auth/saml/login?provider=<provider id>`, and each entry of `ARBORA_IDENTITY_SAML_PROVIDERS` needs `sso_url`.
- `arbora-production-ops backup` works with the current engine. `--archive-root` must be the backup root of the engine.
  - A backup that takes longer than one request goes on; the command waits for the finished bundle up to `ARBORA_BACKUP_WAIT_SECONDS` (3600).
  - A bundle that fails the check of arbora is kept. It was deleted before.
  - The report lists the stores that the bundle does not hold.
- `restore-validate` starts the restore tool of the engine from `MEDULLA_BIN`; `MEDULLA_RESTORE_BIN` is gone. A refused restore shows the reason of the engine.
- `restore-validate` starts its engine on a private socket. The setting `RESTORE_VALIDATION_PORT` is gone.

### Fixed

- `eg.query.Decide` answers people. Before, arbora refused each answer with `safety_verdict_absent`. An answer that a safety bound of the policy withholds is still refused, with the code and the reason of the engine.
- `decide.recommendation.approve` takes the digest of a record as the engine writes it, `sha256:...`. Before, it accepted no digest of a real record.
- `chats.create` stores a chat. Before, the engine refused each new one. A chat that you do not have answers `NOT_FOUND`.
- `finance.receipts.list` shows the receipts that arbora wrote for you. Before, they were missing from the list.
- The finance reads of a venue (`orders.*`, `markets.*`, `events.*`, the ledger, positions and performance) and `orders.change` read the answer of the connector. Before, they took its envelope for the answer and refused every call.
- `positions.list` and `orders.paper_submit` work for a signed-in person, for the account that the venue has verified. They refused everybody before. Another account gets `SUBJECT_ACCESS_DENIED`.
- A query can be saved without naming a version. The first version is 1; arbora sent 0, which was always refused.
- A server whose address or tools you just approved is asked at once. Before, a failure from before the approval held the next question back for a minute, and its tools were unknown.
- A run that waits for your word says so in its answer too, with the page to decide on. Before, a client that showed only the answer showed nothing.
- A secret that a model copies into its list of steps is masked before the list is stored.
- A question without a named agent no longer goes to the agent that works only in the folder of a person, where its run failed.
- To promote a skill to a tier and to ship a harness edit need the person at the approval page, also when an agent works under their login.
- The refusal of a call without an approval rule says what helps, instead of naming an operation that refuses everybody.
- `ingest.sources.list` names under `unavailable` each connector that Arbora has not read yet since its start. Before, the list was simply empty.
- A free question without a planner model is refused with the name of the setting that is missing.
- An approval rule that an operator stored holds every write that it names, also one that a person asks for themselves and one without a plan.
- The trace export signs in with the Langfuse keys of the settings. Before, the collector refused every batch. A refusal is logged once, and lost batches are counted.
- An unusual window of the gateway's latency is stored also where arbora serves over the network.
- The list of approvals shows all others when the record of one is damaged.
- The log names the reason when arbora refuses a bearer, never the token.
- The page is reachable where Compose, Swarm and the chart publish it. Before, it listened inside its container only, unless `HOST` was set.
- A step of a plan whose call was carried out stays done, also when its result cannot be written; it is never called again for that. Arbora writes an unknown object nowhere as a line of text, and a run can decide neither about a skill nor about an access to data.
- `rlm.run` works on a served arbora again. It always answered `operation_failed` there, because the program got ports that work only for a run.
- An answer of `rlm.run` names in `limit_reached` the limit that ended the program. A wrong field is refused with its name and its limit. A request with a larger body than arbora reads is refused with `PAYLOAD_TOO_LARGE` and the limit in bytes, for every operation.
- Small requests wait less while many agents work. Arbora asks the engine over connections that stay open, and makes the list of tools anew only after a change. `ARBORA_ENGINE_LOOP_CONNECTIONS` says how many requests of waiting code go to the engine at the same time, 16 without it.
- `ask` no longer answers "several operations match" when all but one of them need a value that the question does not give.
- A service client that starts an agent reads that a service sign-in can not do this in this version, and that the sign-in of a person works.
- A call that was refused for a moment and is sent again with its key no longer ends as `INDETERMINATE` after it worked.
- An agent run no longer ends when the access token of its person ends, nor when that person signs out on a device. It works until it is done, for at most `ARBORA_RUN_MAX_LIFETIME_SECONDS`. A disabled person, a withdrawn delegation or a lost right still ends it at its next step, and the end is always recorded.
- An agent from a connector's template starts. Arbora did not allow itself two of the questions that the start needs, and answered "try again later". A question that arbora stops itself is now reported as a fault of arbora.
- A run comes back by itself after a connection that could not be opened. Before, it took such a stop for an answer of the connector.
- The search for tools for a job loads and names only tools that the person may see. Before, one tool beyond them made the whole load fail and named it.
- `deploy.manifest.apply` records each finished rollout. Before, `deployment.record` refused the record, and each apply that changed something answered `UNAVAILABLE` after its rollout.
- Retiring an agent or a role instance works without its revision. Arbora reads the revision, shows it in the preview, and retires nothing when the agent changed after that.
- Properties of a node or an edge that are no map are refused with `INVALID_ARGUMENT` and the name of the field.
- `source.land` says what to do when no gates run in this process.
- Only arbora itself records the envelopes and the result of an agent run; the listing no longer offers `runs.envelope.record` and `runs.result.record` to the local person.
- A start no longer ends now and then with `_DeadlockError`, when the import of connectors or the web UI began while arbora still loaded the same library.
- `ingest.sources.list` and `ingest.packs.list` show in `connector_state` whether arbora has a connection to the connector now, as `fleet.status` does. `state` is about the last sync only.
- A connector can be used shortly after the engine has projected its pack. Before, a connector that the first read of the catalog lacked appeared only after Arbora's own packs. One that the engine does not show within two minutes is named in the status with `PACK_NOT_SHOWN_IN_TIME`, and Arbora looks for it again after a minute.
- An approved plan that somebody sent once with other arguments still runs. Before, the refused attempt used up the plan, and the right call answered `UNAVAILABLE`.
- A call of a connector directly after a start no longer asks a person about a tool that only reads. Until arbora has read the connector, the call answers that it is being read and can be sent again, and the list shows `not_read`.
- A state that this version does not know no longer makes a whole list fail, for example of incidents, payments or tasks. The row shows `unknown`, and `unknown_words` names the word. An ingest job that ran out of attempts is shown as failed; before, it was shown as queued.
- Results of tools and operations mask keys of GitHub, GitLab and Slack in running text too.
- `evolution.schedules.list` shows a schedule that waits for its owner as `awaiting_owner`. Before, one such schedule failed the whole list.
- The engine that arbora starts itself listens on port 27980 in place of 47980. The operating system could give the old port to any outgoing connection, and arbora then did not start. A taken port is named now, with the setting `ENGINE_LOCAL_PORT`. An installation that sets the port keeps it. When the engine ends early for another reason, arbora quotes what it said.
- A delivery write to a code host is not sent twice when its answer is lost. Its step stays reserved while the call may run, and after that only the same request can go out again. `development.delivery.effect.reconcile` answers `repeatable` in place of `absent`.
- A refused connector says in one way why nobody can use it and what ends that, for example that an administrator removed it, switched it off, or that its release does not fit. `fleet.servers` shows the same under `admission`.
- A server whose process has failed too often says how to try it again: `fleet.server.enable` gives it one new set of restarts, in every process of arbora.
- A use-case run goes on after its approved step has run. Before, it waited for ever. A confirmed call whose process ended is shown as unknown, and `security.evaluate` is in the audit log.
- A call that is refused while the connectors still come up says after how many seconds to try again.
- A person who sees less in a source no longer makes later syncs of other people skip records. Where a connector is reached with the caller's own credential, each person has a checkpoint of their own; the first sync after the update reads such a source again.
- What an imported pack declares counts from its import on. Before, arbora took the revision and the declared effects of a new pack over only at the next pass.
- A healthy connector is no longer called silent because arbora itself was busy during its start. One that does answer late is taken in at once, not after all others.
- Many connectors come in faster at a first start. When the engine refuses the catalogs of a group, arbora tries only the connectors that the refusal points at alone, and writes the others at once. A write that lost to another writer is sent again after a short pause.
- A pack that the engine refuses because its ontology contradicts itself is not sent again until the pack changes.
- A connector may declare classes in a namespace of its own that does not carry its name. It never declares a class of the engine or of another connector.
- Two access contracts of a connector on one entity work together. Each class keeps a mapping with only its own fields, and each is approved alone.
- A limit on the number of actions counts every action of its time window. When there are more than arbora can read, the limit counts as reached.
- `ingest.jobs.cancel` answers `NOT_FOUND` for a job that is not yours to cancel. Before, it answered that nothing was applied.
- Each request to the engine carries the identity of the one who asks. A request without an identity is refused before it is sent.
- `ingest.jobs.*` ask the engine as the caller and answer `NOT_FOUND` for work that is no ingest job.
- An approved step finds the record of its run again when a person confirms it.
- `identity.clients.list` and `identity.clients.get` work for a person who may only manage their own account. Before, they were refused with `ACCESS_DENIED`.
- No run stays active for good after a restart or a crash of arbora.
- One failed renewal no longer ends a run. Arbora renews its hold on a run every 40 seconds and tries once more before it gives up.
- The directory sync takes roles away from people who are in no mapped group any more, and it can give a role to a person who already exists. A failed or incomplete answer of the directory changes nothing. One person whom the engine refuses no longer stops the sync, and the last administrator keeps the roles. The first run after somebody's first sign-in does not end their sessions.
- Without sign-in, `fleet.servers`, `fleet.tools` and the catalog answered with an error. Arbora's own skill and tools stopped the catalog, and so could a component that a person published.
- `setup-config doctor` works in an installation without sign-in.
- The log names the error code of an engine refusal again.
- A signed-in person can sync a source with `ingest.sources.sync`. Only arbora's own identity could before.
- A connector opens for the first person who calls it. Until arbora itself had opened it, it was refused with `RELEASE_PIN_UNAVAILABLE`.
- `ingest.sources.*` names the missing right (`mcp:discover` or `mcp:delegate`). It answered `INTERNAL` before.
- `a2a.federation.forward` names why it refused, for example `PEER_UNKNOWN` or `TOPIC_NOT_IN_SCOPE`. It answered `INTERNAL` before.
- A `PLAN_MISMATCH` says what changed when the operation knows it, for example `the_record_changed`.
- `evolution.schedules.list` answers when a schedule exists. Before, the first schedule of a tenant made every call fail. The items are ordered by name, and `next_run_ms` is null.
- **Action needed for the directory sync beside a sign-in provider: set `ARBORA_LDAP_SAME_NAMES_AS_PROVIDER=true`** if the provider's user names are the directory's and people cannot edit them. Without it the sync leaves accounts from a sign-in as they are and says so in the log. The sync no longer makes accounts, because the person then got a second one at the sign-in.
- A fresh reading of the connector catalog is no longer refused when the engine confirms it within the same moment.
- arbora ends in order when it is told to stop while it still starts. In a container that signal was lost, and the start went on until the container was killed. An engine that arbora started is stopped too.
- Every refusal code of the engine now reaches the caller with a fitting HTTP status. Before, about 600 codes were answered as `INTERNAL`, which hid the reason.
- A graph that is still opening answers HTTP 503 with `Retry-After` and `retryable: true`; it was an HTTP 400 that looked final. Other refusals that end by themselves, for example a full queue, carry `Retry-After` too. A graph whose stored data can not be read says that trying again does not help.
- **The records of a connected source can be read by a person.** Before, a record that brought no access list was visible to arbora's own process only, also for an administrator. The administrators read it now, or the person whose own credential fetched it. A list of the source stays as it is.
- **Action needed: the chart, Compose and Swarm files set `ARBORA_AUTH_MODE` to `external`.** They set `local`, which arbora refuses at start. The chart's `identity.mode` no longer takes `local`. The chart does not render, and the Compose and Swarm files do not deploy, until the settings of your identity provider are there; the message names each missing one. The chart also refuses an identity provider address without https and a client secret in clear. Swarm needs two more secrets, `arbora_client_secret` and `arbora_broker_client_secret`, and Compose needs the file `arbora.env`.
- These operations failed at each call because arbora sent a request that the engine cannot read. They work now: `code.explanations.get`, `code.explanations.notes`, `config.layers.get`, `design.artifacts.get`, `spec.status`, `source.revert`, `evolution.proposals.decide`, `report.supply_chain_impact` and `audit.operator.read`.
- `defect.file`, `defect.transition` and `runs.metrics` list the values that the engine knows. Another value is refused as `INVALID_ARGUMENT`.
- When the engine cannot read a request body that you wrote yourself, for example for `skills.canary.decide` or `agents.certify`, the answer is `INVALID_ARGUMENT` and names the field. Before, it was `INTERNAL`.
- `loops.status`, `loops.run`, `loops.pause`, `defect.triage`, `revision.promote` and `revision.rollback` are no longer listed. They refused every call. Use the `evolution.loops.*` operations for the evolution loop.
- `work.items.list`, `work.items.get`, `work.offers.create`, `review.changeset`, `workbench.compatibility.get` and `workbench.extensions.admit` are not offered. Nothing in arbora could carry them out.
- `identity.mode_transition` and `ops.process.terminate` work. They refused every call. A person confirms them at the console, like every administrative operation.
- `runs.metrics`, `usage.index.query`, `evolution.proposals.metrics` and `development.delivery.list` read the answer of the engine. They answered `INTERNAL` or `UNAVAILABLE` at each call.
- A call of a tool that no connected server offers, or that you may not call, answers `UNKNOWN_TOOL` with HTTP 404. Before, it was `UNAVAILABLE` with a reason that named an internal part.
- A plan or an approval that is stored while the graph is busy is stored at the second try. Before, the operation answered that the plan store was unavailable.
- `ingest.drift.list`, `ingest.drift.get`, `ingest.drift.repair_propose`, `ingest.drift.repair_approve`, `ingest.embedding.admit` and `ingest.embedding.reembed` are not offered. Nothing in arbora could carry them out.
- `fleet.city.layout`, `meetings.providers.list` and the ecosystem widget answer again. They read the connector catalog in a way that the served gateway did not know.
- `agents.tasks.get` with an unknown or an invalid task id answers `NOT_FOUND`. Before, an invalid id was `INTERNAL`.
- `policy.bundle.validate` and `policy.bundle.bind` answer `INVALID_ARGUMENT` for a malformed file and `NOT_FOUND` for a missing one. The code `POLICY_BUNDLE_INVALID` was never declared.
- A preview of a call that only reads is refused with a reason: it has no plan, call it again without `require_plan`.
- `query.nl` on an engine without a planner names the missing engine setting `MEDULLA_NL_ENDPOINT`.
- `schedules.resume` takes the schedule as it was read (`seen`). If somebody changed it since, the engine refuses with `CONFLICT`.
- `a2a.federation.forward` sends a message at most once to a peer that may have received it. After a time-out it was sent up to three times, and each time could start a run on the peer. A lost answer is now `INDETERMINATE` with the message id; only a send that never reached the peer is repeated. A second call with the same idempotency key forwards nothing. When the peer answered but the reply could not be written to the topic, the error says so.
- An A2A task no longer has `null` fields, for example `artifacts` before the run has ended. The field is absent now. The A2A client of scion-sdk refused such a task and never read the reply. The metadata is unchanged, and the last page of a history or a list still says `null` for its cursor.
- People can read their own identity record and their own sessions. `identity.self.get` and `identity.self.sessions.list` answered 400 to everybody without administrator rights.
- The engine audit entry stores the id of the standing authorization a call used, and the called tool of a connector call. The id was collected but not stored.
- When an effect took place but its outcome could not be recorded, the `INDETERMINATE` error says so (`effect_applied`) and tells the caller not to repeat the request.
- Records that arbora writes as its process identity are sent with the scope the engine asks for.
- An A2A message over HTTP reaches the identity broker with the host's process identity instead of failing with an internal error; while no process identity is bound the call is refused.
- The brokered sign-in and the delegation of an A2A message are sent under the caller's verified claims; they failed as "Invalid params" before.
- A delegation that the engine refuses answers `DELEGATION_UNAVAILABLE` with the engine's reason instead of a server error.
- An A2A run delegates only the scopes it needs and the tool scopes that both the token and the user's engine role grant. Other scopes of the token no longer refuse the message, and a refusal names the scopes that the run needed in `required_scopes`.
- A repeated A2A message whose first try stopped after its delegation was recorded is admitted under that delegation, if it still fits the caller. It failed as "Invalid params" before.
- One caller may start 1,000 new agent runs per day over A2A. `A2A_RUNS_PER_PERSON_PER_DAY` and `A2A_RUNS_PER_SERVICE_PER_DAY` change it; a run over it answers 429 with the time to wait.
- The log line of a refused A2A message names the kind of the error and the fields, never the text of the message.
- Operations that take nested parameters work over every door. Schedule timings, preference and memory values, chat messages and server configurations were refused or failed before they reached the engine.
- A schedule timing needs every field of its form, and a refusal names the field that is missing or wrong.
- A schedule of agent runs is refused, because nothing runs its queued tasks yet.
- The check that a server configuration holds secrets only as references also covers lists.
- An unexpected fault of an A2A request answers with the code `INTERNAL` and a reference (`data.request_id`) that the log holds too. It was a bare HTTP 500 before. A stream ends with the same error in its last frame.
- The engine tools for a shortest path and for community detection answer with fields again. With medulla 3.3.6 the answer was one line of text.
- People without administrator rights can change things again: writes, connector calls and agent runs were refused with "audit reservation unavailable", because arbora wrote the audit entry with the right of the caller. Arbora now writes each entry itself, and the entry names the person, the client, the agent and the run.
- Ending somebody's session and sending an inbox message answer with success again and leave an audit entry that names the affected person and session. Both took effect, answered with an error and left no such entry.
- The audit entry of a run that has not failed has the status `ok`. It had `error`.
- People can start a named agent: arbora asked the engine for the route with the identity of the person and then refused the answer.
- `ops.config` shows no content of settings that can hold credentials under another name, such as headers, provider entries and commands. `ops.config.set` changes sizes, times and counts only; sign-in, approvals, guards, commands and providers change on the host.
- `arbora token` reads the settings of the installation from its `config.json`, as the service does.
- `arbora-identity claim` registers the identity broker in the engine's directory. Without that entry every sign-in through arbora ended with 503. If the identity broker is set up after the claim, run `arbora-identity register-broker`; arbora names the command at its start.
- Sign-in with an OIDC provider starts again. Arbora sent the engine a login state that it refuses and expected another reply kind, so every start ended with 503.
- A sign-in through a provider ends only in the browser that started it. Before, the answer of a sign-in opened a session in any browser that brought it.
- Arbora starts while the identity provider does not answer. The readiness reports the sign-in as unavailable until the provider is back.
- The chart with a separate engine (`topology: out-of-process-shared`) starts. It gives arbora a `tls://` address, which arbora refused as malformed. Arbora trusts the certificate authority under `ca.crt` in the secret `engine.tls.secretName`; `engine.tls.authorityKey` names another key, and an empty value uses the public authorities.
- **You decide who reads what a connected server brings in.** `fleet.server.set_readers` sets the readers: the owner for a personal server, an administrator for the others. `fleet.status` shows them. Saved research pages and imported account activity belong to the person who asked for them.

### Security

- The records of a call hide its secrets: the events of a run, its answer, kept results, the log, error details and messages. A secret is what a connector declares or what a name says, and it stays hidden wherever it comes back in the same run. Of a server with `holds_secrets` they show no value at all. `fleet.status` names the servers that change credentials and have no such mark.
- A token whose scopes name only rights of another program, for example `read:reports` or `payments.read`, now opens no operation. Before, arbora ignored such a scope and the person had all rights of their role. Before you upgrade, look at the scopes of the client that signs people in. Take scopes of other programs away from it, or let the token also name arbora's rights, for example `kg:read`. The log names the client and the scope. Scopes of the sign-in and single words such as `access` limit nobody. See `docs/identity.md`.
- A connector that is called with the person's own login gets a connection of its own for each call. Before, one shared connection could carry the login of the person who opened it, so another person's call reached the connector under that name.
- What such a connector lists for one person is shown to nobody else. The shared catalog shows it from its pack, so a connector of this kind is listed once its pack is admitted. Its own page asks it live, each time. A connector that does not answer within 3 seconds is named as slow and holds no page.
- Until the release of such a connector is proven, each of its tools counts as destructive in the catalog. A call is judged by what the connector declares to the caller and by its last proven pack, the stricter of the two. This lasts until the pack of a newly proven release is imported.
- An approval for a stricter effect stays valid when the connector declares a milder one before the call.
- An answer of a connector counts also when the connection does not close cleanly afterwards. Before, a finished change could look failed and be sent again.
- The settings `MCP_ALWAYS_LOAD` and `MCP_ALWAYS_LOAD_TOOLS` are gone. Nothing read them. Remove them from your configuration.
- A call that is repeated on a new connection, a read of a prompt or a resource and a request about a running task ask the engine directly before they are sent whether the connector is still allowed.
- A confirmed tool of a connector without a proven release asks again when its description or its input schema changes.
- The reason why a connector is out of service is shown only to who may use it. Everybody else gets the answer for an unknown tool.
- A local server that arbora starts loads no Python module from the folder in which arbora runs (`PYTHONSAFEPATH=1`). A server that is started as a script and imports files beside it names their folder in `PYTHONPATH`.
- `eg.graph.AddNode` needs a plan and an approval, because it replaces every field of a node that is there. To create a node call `eg.graph.CreateNodeIfAbsent`; to change single fields call `eg.graph.CompareAndSetNodeFields`, or `upsert_node` in a batch. `eg.transactions.TxnAddNode` is no longer offered. A source drain that also withdraws what is missing (`full`, `reconcile`) asks as well.
- A SPARQL update runs without a question only when it is one `INSERT DATA`. Every other update needs a plan and an approval. A query plan in packed bytes is refused; send the plan itself with `eg.query.UnifiedQuery`.
- A connector call that an operation makes passes the same confirmation, approval and audit as a direct `fleet.call`. A tool that asks a person is refused inside an operation; approve the operation or call the tool directly.
- Engine methods that remove data or take a right away, for example `eg.graph.RemoveNode` or `eg.storage.KvDelete`, need a plan and an approval. The same holds for a removal inside another method: a batch, an inner action such as `drop`, a SPARQL update with `DELETE`, or a graph write that replaces. `PUT` and `DELETE` on `/sparql/graphs` answer with a plan first; send its reference in the header `arbora-plan-ref`.
- `eg.graph.Reconcile`, `eg.transactions.TxnRemoveNode` and `eg.transactions.TxnRemoveEdge` are no longer offered. `eg.query.GraphQl` only reads; for a change, call the operation that the refusal names.
- arbora's login is sent only to addresses that the deployment declares. Before you upgrade, make sure that the address of each connector that needs this login is the `url` of an entry under `mcpServers` in `mcp_config.json`. A connector at another address answers with `SERVICE_ADDRESS_UNDECLARED`.
- A server gets a secret reference or a login provider only when its entry in `mcp_config.json` gives it. `fleet.server.register` and `fleet.server.update` refuse any other one, and a stored server that names one is not opened. Before you upgrade, add the header, environment and login provider of each such server to its entry. A pending server is opened without its header.
- arbora's own service credential opens none of arbora's doors. A caller that uses the same client as arbora needs a client of its own.
- Each Python that arbora starts for itself ignores files in the current folder. Before, a start inside a foreign project could load a module from there.
- The start and `arbora-identity setup` ask before a provider with another name takes the place of the present one. Everybody would start as a new person.

### Known limits

- **A signed-in person can load no ontology in this version, and an administrator can not either.** `ontology.portable.import` and `deploy.ontology.import` work only for arbora itself and for the one person of an installation without sign-in. Connector packs are not affected.
- `orders.paper_submit` sends an order only to a connector whose order tool declares the mode `paper` in its capabilities. Without that it answers `CAPABILITY_UNAVAILABLE` and sends nothing. The present connector SDK has no field for this declaration.
- Arbora can not ingest a single file or URL on request, except a web page through `research.web`. Everything else comes in through a connected source.
- To hand arbora a text, store it as a `Document` with `eg.graph.CreateNodeIfAbsent`; `retrieval.search` finds the matching passage. Set `_shared_scope` to `private` to keep it to yourself: without it, everybody in the tenant can read the text. The skill `graph-modeling-and-mutation` shows the call.
- Some reads need the right to write: the runs and the list of schedules (`jobs:write`), the skill measures (`telemetry:write`) and dashboards (`dashboard:write`). A person with the basic role cannot make them; an editor can. The refusal names the right.
- People who sign in, administrators too, are not offered some work on the engine: changes of policies (`policy.create`, `policy.update`, `policy.retire`, `policy.review.approve`, `policy.source.bind`), evaluation reports (`decisions.evaluations.read`, `skills.eval.report`), switches for single skills and tools (`fleet.skills.toggle`, `fleet.tools.toggle`) and grants of a finance delegation. The engine has only one right for all of its administration, and arbora does not give it to a person. The one local person of an installation without sign-in has these operations.
- `ops.restore` is not offered. Restore on the host; `docs/deployment.md` shows it. An administrator makes a backup with `ops.backup` and confirms it by a new sign-in, or the host makes it with `arbora-production-ops`.
- A backup does not hold stored files, time series, state machines and analytics jobs. A copy of the store folder is no backup: the engine refuses a store file that was copied.
- An installation without sign-in can not make a backup in this version.
- Without sign-in, another user of the same computer can reach the engine that arbora starts, because it asks for no secret. Use this mode only on a computer that you do not share.
- Arbora does not split a document into pieces on request. `ontology.document.process` and `eg.ingestion.EnrichDocument` are not offered, because only arbora itself could read the pieces. The same holds for the pieces of a page that `research.web` saves; the page itself can be found and read.
- Arbora can not index a source code repository on request, sample a forecast, or act on a native desktop.
- There is no loop that a person can start and stop. A schedule repeats work and can be paused and deleted; a job that a schedule has already started runs to its end.
- A person can not enrol a second factor in arbora in this version. The operations `identity.self.mfa.*` and the routes `/auth/mfa/totp/enroll` and `/auth/mfa/totp/confirm` are not offered. A factor enrolled earlier still works at sign-in and can be removed with `/auth/mfa/totp/disable`. Demand the second factor at your identity provider. Before the upgrade, remove the demand for one from each group of arbora's own accounts: a member without a factor can not sign in and can not enrol.
- Agents run from direct chats only, and only for an account that its person connected (`messaging.links.code`). A message in a channel or a group starts nothing. A message never decides an approval: the chat names the page where the person decides.
- Deleting a chat or a memory removes it from every view. The engine can keep the earlier text in its journal; the answer of `chats.delete` says so.
- A person who is disabled only at the sign-in provider keeps the runs that already work. Disable the person in arbora too, or end their sessions. Either ends the runs.
- Ending one session (`identity.sessions.revoke`) ends the runs of its person at that moment. A token that was issued before stays valid until it ends by itself. Ending all sessions of a person ends the tokens too.
- "Proven" at a connector means that it names a release that arbora knows. It does not mean that arbora checked the code that runs.
- Stored messages without an answer are not retried.
- No run starts with a limit that arbora would not hold. A run that names a role (`role_instance_id`), an assistant profile (`assistant_profile_ref`), `tool_allowlist`, `scope_ceiling` or `delegated_grants` is refused with `RUN_LIMIT_NOT_ENFORCED` and the name of the field, over `agents.run` and over A2A. A schedule with the target `roles.run` can not be saved.
- An agent run can not be scheduled. `schedules.create` refuses it and says so.
- The records of a run belong to arbora's process. A person reads them with `agents.tasks.get` and `runs.events`, not with a free graph query. Runs of an older version keep their history.
- A run that waits for its person stays through a restart and goes on after the answer. A restart of arbora ends the other runs that it works on. Each ends as failed with `RUN_INTERRUPTED` within about two minutes after arbora serves again, and its last message says so. Arbora repeats nothing and does not take the run up again: look at what it may already have done, then start it again. Once it has ended, an approval that was asked or given for it has no further effect. This also holds for a run that was cancelled or that failed. What a run asked for before it finished as usual can still be confirmed.
- A conversation turn that `participant.turn.append` stores is private to the account that stored it. The other participants do not read it, not even when `participant.scope.put` names them in `shared_with`.
- Arbora does not draw conclusions from conversations yet, so the operations that would read them, `participant.ask`, `participant.card` and `participant.derivation.status`, are not offered.
- Sharing through arbora is not available yet; it comes with the next engine version.
- When arbora cannot record who is affected by ending a session or by a message to another session, the call answers INDETERMINATE although nothing happened.

## [0.1.12] - 2026-12-10

### Added

- The world-query family serves over the geospatial world model: viewport and usage queries, a query workspace over the stored-query methods, and schema reads with query budgets and steward-gated curation.
- The built-in agent catalog ships, so a fresh install names the agents it can run.
- Harness plugins package for npm and publish with the release; the published packages reach a deployed door by URL setting, and the local stdio door runs as the principal the harness signed in with.

### Changed

- Pins medulla 3.3.5 and scion-sdk 0.15 or later. The harness floor stays on the 6.0 line; the lock resolves meristem 6.0.2.
- The served catalog projects client-side; the catalog view and its cache are retired.

### Fixed

- Each event loop owns its own engine client, so concurrent loops no longer share one connection.
- Logged tracebacks redact exception text and drop source lines as well as messages.
- The output redactor masks secrets instead of usage counters, a sensitive token reference declares no default, and the lease runner declares its child spawn to the security scan.

## [0.1.11] - 2026-11-19

### Added

- Native sign-in advertises the scopes a client may request, including `offline_access`, so an MCP client that asks for offline access receives a durable refresh token and stays signed in past the identity provider's session limits.
- The identity provider configuration is reconciled from one declared file.
- SPARQL 1.1 Protocol and Graph Store endpoints, covered schema projections, an engine-backed finance receipt store, and connector source approvals in the fleet catalog.

### Fixed

- Sign-in scopes are passed as typed arguments.
- An expired engine session is renewed during the catalog warm-up.
- A declared destructive tool needs a plan whatever its arguments say.
- Error text and docstrings no longer name a secret storage path.

## [0.1.10] - 2026-11-12

### Changed

- Requires scion-sdk 0.10.1 or later in the 0.10 line and uses its relocated modules and single HTTP client factory, so a fresh install imports and every test module collects.

## [0.1.9] - 2026-11-09

### Changed

- Pins medulla 3.3.3, which opens stores written by medulla 2.27.10, so a deployment upgrades its existing store in place.

## [0.1.8] - 2026-11-08

- Requires medulla 3.3.0 and the scion-sdk 0.9 line; the connector, identity and state-machine contracts follow the 3.3.0 engine.

### Added
- Audio prompts the harness: chat voice notes and audio attachments, A2A and `agents.run` audio file parts, the fleet agent's A2A application and WebUI dictation all go through one modality seam (`arbora/modality/`). Audio goes to the fleet's `speech-to-text` capability through `fleet.call`, found by contract; the harness runs on the transcript; the original is kept as a `MediaAttachment` record and the `Transcript` record links to it. Typed refusals (`TRANSCRIPTION_UNAVAILABLE`, `MEDIA_TOO_LARGE`, `MEDIA_TOO_LONG`, …) and limits `ARBORA_MEDIA_MAX_BYTES` and `ARBORA_AUDIO_MAX_DURATION_S`. Image and document handlers plug into the same seam.

## [0.1.8.dev13] - 2026-11-06

## [0.1.8.dev12] - 2026-11-06

## [0.1.8.dev11] - 2026-11-05

## [0.1.8.dev10] - 2026-11-05

## [0.1.8.dev9] - 2026-11-05

## [0.1.8.dev8] - 2026-11-05

### Removed
- `AGENT_UTILITIES_TOKEN_SECRET` and `AGENT_UTILITIES_MCP_TASK_CHANNEL_SECRET` are no longer read. Set `ARBORA_TOKEN_SECRET` and `ARBORA_MCP_TASK_CHANNEL_SECRET` instead; the secret values are unchanged.
- The Codex registration test that imported the removed `scion_sdk` is deleted.

### Changed
- Genesis environments and fleet child processes set `ARBORA_DATA_DIR` and `ARBORA_CACHE_DIR` in place of `AGENT_UTILITIES_DATA_DIR` and `AGENT_UTILITIES_CACHE_DIR`, matching meristem's `ARBORA_*_DIR` directory overrides.
- Requires meristem 4.2.0, the first release that reads `ARBORA_*_DIR` and defaults its data, cache and log directories to `arbora`.

## [0.1.8.dev7] - 2026-10-30

### Removed
- The configuration resolver no longer falls back to `GRAPH_OS_CONFIG_DIR`, `AGENT_UTILITIES_CONFIG_DIR`, `~/.config/graph-os` or `~/.config/agent-utilities`, and the deprecation warning is gone. Configuration lives under `ARBORA_CONFIG_DIR` / `~/.config/arbora` only; move any files still under the old directories. The multiplexer sandbox and child-environment allowlist pass `ARBORA_CONFIG_DIR`, the venv auto-sync queue lives under `~/.local/state/arbora`, and the Genesis seed paths and environment profiles point at `~/.config/arbora` and the `meristem` data directory.

### Fixed
- Versioned data migrations run at serving start under the process authority and are recorded as `DataMigration` nodes. Migration `0001-action-decision-node-type-label` labels the `ActionDecision` rows written type-only before 0.1.8.dev5, so the action-policy ledger reads again (ARBORA-HOST-R033.2).
- An unreadable action-policy ledger is denied as `ledger_unreadable` with its cause, never as "rate limit exceeded"; the connector-pack provisioning refusal carries the policy reason (ARBORA-FLEET-R015.3).
- One label model (`record_body`) for every served-engine write; a persisted-shape gate ties writer changes to a migration (ARBORA-HOST-R033.1, ARBORA-HOST-R033.3).

## [0.1.8.dev6] - 2026-10-29

- Fleet catalog engine reads run under the Arbora process authority, so operator callers see the admitted fleet and `fleet.call` resolves its tools (ARBORA-FLEET-R026.2).
- Depends on medulla, meristem and scion-sdk 0.5.9 in place of medulla, agent-utilities and scion-sdk.

## [0.1.8.dev5] - 2026-10-25

## [0.1.8.dev4] - 2026-10-24

Fixes the gaps found by the 0.1.8.dev3 validation run.

- Requires scion-sdk 0.5.5, which declares edges on declared sources (ARBORA-FLEET-R041.15).
- A destructive `fleet.call` under a confirmed plan answers the connector's confirmation request, so the delete runs. An unconfirmed call still fails closed (ARBORA-FLEET-R015.2).
- `agents.plan_run` has a replay owner and reaches dispatch. Its step keys `plan-step:<record>:<task>:<idx>` derive from the run's own idempotency key, so a replay repeats no step effect (ARBORA-RELEASE-R003.4.11).
- `fleet.packs.status` reads a connector's engine pack status as a read (ARBORA-FLEET-R041.16).
- Explicit onboarding reads the `connector://resources` declaration and `ontology://` bodies from the SDK 0.5 pack archive. Connectors then register their ingest sources and access contracts (ARBORA-FLEET-R041.15).
- `ask` routes plain data, catalog, lineage and ownership questions to the engine planner. A raw engine method or an op that shares one word no longer wins (ARBORA-FLEET-R014.3).
- A relay read re-establishes a child session after the child restarts. The child supervisor keeps reconnecting after its first generation dies (ARBORA-FLEET-R040.2).
- A failed ingest job names its cause on the receipt, the job status and the log. A child result may be one SSE event of up to 8 MiB (ARBORA-OPS-R020.6.8).
- An `INVALID_ARGUMENT` refusal names its fields, and an engine refusal names its reason code. A prompt called without its arguments gets a refusal that names them, not `INTERNAL` (ARBORA-OPS-R009.4).

## [0.1.8.dev3] - 2026-10-24

Pre-release for the validation deploy.

- Requires medulla 2.27.6 (and its server 2.27.6), scion-sdk 0.5.4 and, for the `webui` extra, agent-webui 2.8.2.
- `agents.plan_run` steps call named governed fleet tools through the invoke pipeline, with the idempotency key `plan-step:<record>:<task>:<idx>` (ARBORA-RELEASE-R003.4.5).
- The version configuration parses `.devN` pre-release versions, so the documented bump command works on a pre-release.
- Requires the scion-sdk connector resources cutover. Onboarding reads the connector resources declaration over MCP. Change detection uses content digests and `list_changed`. No manifest file is read (ARBORA-FLEET-R041.11, ARBORA-FLEET-R041.13, ARBORA-FLEET-R041.14).

## [0.1.8.dev2] - 2026-10-23

- `fleet.prompts.list`, `fleet.prompts.get`, `fleet.resources.list` and `fleet.resources.read` work on the served gateway (ARBORA-FLEET-R040.1).
- Request verbs such as "show" no longer route a question to an op (ARBORA-FLEET-R014.2).
- Pack capture paces its requests under the connector rate limit, so a large pack onboards (ARBORA-FLEET-R041.12).

## [0.1.8.dev1] - 2026-10-23

Pre-release for acceptance on the fresh-store `platform/arbora-prerelease` Deployment.

- Requires medulla 2.27.5. Connector sources declared by a connector list, sync through the SDK sync runner as a WorkItem, and land in EG (ARBORA-OPS-R020.6).
- `ask` no longer routes a plain question to an operation that needs a missing parameter. It falls back to the engine natural-language planner (ARBORA-FLEET-R014.1).
- Catalog, lineage and source questions route through `ask` to the engine planner, and a governed source executor serves virtual-graph reads (#432).
- A connector onboards when its MCP handshake completes (#433).
- Object-valued arguments to a governed `fleet.call` write no longer end INDETERMINATE (#434).

## [0.1.7] - 2026-10-18

- Creates unique records through the atomic create operation and refuses bindings that only support upsert.
- Preserves answered inbox state, retry attempts, and original timestamps when inbound messages are replayed.
- Corrects the inbox node-label call shape. The older-store producer refusal remains under investigation; this release does not qualify fleet onboarding.

## [0.1.6] - 2026-10-18

- Corrects A2A bearer refusal and unsupported-stream responses, and preserves process authority across supported token renewal.
- Updates served HTTP client operations, memory operations, channel adapters, and alert intake.
- Bundles the local model fixture for wheel qualification and requires the published TUI client for headless acceptance.
- Repairs the release version configuration and preserves package-index dependency installation.

## [0.1.5] - 2026-10-18
- Fixed `fleet.call` from an MCP client sending a child no arguments, and a
  read-only child tool resolving as a write. The served catalog took a tool's
  input schema and annotations only from a live child probe, and the served
  path never probed. A `fleet.call`, or a `fleet.catalog.search` naming up to
  8 servers, now probes each named server once (cached, retried after 60 s).
  An unfiltered search still never sweeps the fleet.
- `fleet.call` no longer requires `idempotency_key` for a read-only child tool
  (`readOnlyHint`). For a write without a key, the key is derived from the
  verified caller, the target tool, the arguments and the MCP request
  (`mcp:<session>:<request id>`), so a retry of the same request dedupes.
- Fixed agent runs on the fleet agent running without tools and recording no
  RunEvents. The served `find`/`act` verbs are now native run tools that call
  the same invocation pipeline under the run's session. The run takes the A2A
  task id as its run id. The run event sink writes each event as a `RunEvent`
  node through the served engine's `AddNode`, plus one `tool_call` event per
  verb call that names the op and connector tool. A completed task carries
  the agent's reply as its `artifacts`.
- The Agent Card is also served at `/a2a/.well-known/agent-card.json`, next to
  the endpoint it names, so A2A clients learn `streaming: false` and use
  `message/send`.

## [0.1.4] - 2026-10-18
- Fixed `fleet.catalog.search` (INTERNAL) and `fleet.call` (UNAVAILABLE) on the
  HTTP operation API: the fleet gateway now runs each catalog read and call
  under the verified caller's own session.
- Fixed `fleet.call` to deployed connectors outliving the caller's 300 s bearer
  (INDETERMINATE). Admission re-read the whole fleet catalog (about 1 min on a
  65-server fleet) several times per call. A verified snapshot is now reused
  per read context for `ARBORA_FLEET_CATALOG_TTL_S` (default 120 s), and
  component content is reused per immutable revision.
- `ask eg.graph.NodeCount` (and any EG method without params) accepts `{}`;
  it was INVALID_ARGUMENT.
- A2A `message/send` and `agents.run` without `metadata.agent_name` run on the
  fleet's default agent (`arbora`) instead of answering 503.
- The agent run model comes from the configured `CHAT_MODELS` registry when no
  `MODEL_REGISTRY_PATH` is set.
- The served engine exposes EG WorkItems (`work_items`) on `__control__`;
  WorkItem submits send EG's typed request context and non-empty digests. A
  failed A2A run logs its cause.

## [0.1.3] - 2026-10-17
- Fixed every Keycloak service-account (client-credentials) caller being refused
  UNAUTHENTICATED on MCP verbs, the ops API and A2A. Such a token carries no
  email. The served boundary mints it as an `automated_service` actor. The
  caller projection accepted only `human`/`service`. `automated_service` is
  now a service principal. A refused caller logs its static reason.
- Fixed readiness never passing: the engine probe sent `RETURN 1 AS ok`, which
  the engine's Cypher refuses (it requires MATCH). It now sends
  `MATCH (n) RETURN n LIMIT 1`.
- `/health/ready` names the essential checks holding it down (`failing`).
- The real-boot gate now asserts `/health/ready` is 200 against the real engine.
  It also asserts that a no-email service token is an accepted caller.

## [0.1.2] - 2026-10-17
- Fixed readiness never passing on a 0.1 deployment. A fleet supervisory
  authority this release does not serve (goal rehydration, the control store,
  the worker registry: `AuthorityNotServed`) now reports `not_served` in the
  `fleet.health.v1` evidence and the readiness body. It is not applicable and
  does not gate readiness; only served authorities do. Autoscaling and
  convergence still require every authority served and healthy.
- A fleet refusal now carries the child's own error text as a redacted,
  bounded `detail` next to `server` and `tool`, so `CHILD_REFUSED` is no longer
  opaque. The real-boot gate inherits only process environment, never an
  Arbora setting leaked by an earlier test.

## [0.1.1] - 2026-10-17
- Fixed the installed wheel crash-looping at startup with `EgContractError:
  cannot read EG exclusions`: `api/registry/eg_exclusions.yaml` and
  `api/policy/default_policy.json` were not package data. Package data is now
  one extension glob per data type (`json`, `yaml`, `yml`, `toml`, `ttl`, `md`,
  `txt`) across the whole package.
- Added a release-blocking wheel boot gate. The build fails when a non-Python
  file tracked under `arbora/` is missing from the wheel. Every install leg then
  installs the wheel into a clean venv outside the source tree. There it builds
  the full operation registry and runs `arbora --help` and `--version`. The Linux x64 leg
  also runs `tests/test_real_boot.py` against the installed wheel and the
  `medulla-server` binary.
- `ArboraConfig()` accepts JSON-encoded list and mapping text from the
  environment and `config.json`. List settings still accept comma-separated
  text. Empty text is an unset setting.
- `setup-config generate` and `save_config_item` write only flat scalars:
  lists and mappings are JSON text, and unset settings are empty text. The
  runtime loader accepts every generated profile.
- `setup-config doctor --config` reads the document with the runtime loader and
  builds the configuration the way the runtime does, so the two agree.
- `arbora --help`, `-h` and `--version` answer without loading configuration or
  resolving secret references.

## [0.1.0] - 2026-09-12
- Renamed the project to **arbora** before its first release, because PyPI
  refuses `graph-os` as too similar to an existing project. The distribution,
  import package (`arbora`), console scripts (`arbora`, `arbora-*`),
  environment variables (`ARBORA_*`), configuration directory
  (`~/.config/arbora`) and repository URL change. For one release, a
  configuration file found only under the previous project's directory (or its
  `*_CONFIG_DIR` variable) and then under `~/.config/agent-utilities` is still
  read, with one deprecation warning. Spec IDs (`GRAPHOS-*`) are unchanged.
  The rename is reproducible with `scripts/rename_to_arbora.py`.
- Initial scaffold: package skeleton (`graph_os` + the six RF-ADR-009 §2 Phase 5
  submodules), `graph-os` console entry point, pre-commit suite, GitHub Actions
  release workflow, GitHub Pages skeleton (RF-ADR-009 W0 / W5-prep).
