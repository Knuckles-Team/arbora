# ARBORA-ACP — Test specification

| Test ID | Requirement | Level | Fixture and input | Expected observation |
|---|---|---|---|---|
| T-ACP-01 | ACP-01 | Unit | No principal, adapter available | Typed unauthenticated refusal; no session object returned. |
| T-ACP-02 | ACP-01 | Unit | Verified principal, adapter available | Admission succeeds with a bound snapshot. |
| T-ACP-03 | ACP-02 | Unit | Admitted session, attempted field mutation on the returned snapshot | Snapshot is immutable. A second admission call for a different principal produces an independent session. |
| T-ACP-04 | ACP-03 | Unit | Admitted session, clock advanced past idle limit with no activity | Next-use check returns typed idle-expired refusal. |
| T-ACP-05 | ACP-04 | Unit | Admitted session, recent activity but clock advanced past absolute limit | Next-use check returns typed expired refusal despite recent activity. |
| T-ACP-06 | ACP-05 | Unit | Verified principal, adapter unavailable, admission attempted | Typed `chat_adapter_unavailable` refusal; no session admitted. |
| T-ACP-07 | ACP-05 | Unit | Admitted session from a prior available state, adapter goes unavailable, message attempted | Typed `chat_adapter_unavailable` refusal on the message check. No synthesized reply. |
| T-ACP-08 | ACP-06 | Integration | Same credential resolved through the existing identity path and through ACP admission | Identical principal/tenant/scope snapshot on both paths. |
| T-ACP-09 | ACP-07 | Unit | Status/doctor read with adapter unavailable and configured limits | Output reports adapter state and limits. No token or session secret present. |
| T-ACP-10 | R001.3 | Unit | Request with empty root or unknown capability | Construction is rejected; types are frozen. |
| T-ACP-11 | R001.4 | Unit | Trusted root, read, write, then standing grant | Read passes; write needs permission; standing grant skips the prompt. |
| T-ACP-12 | R001.5 | Integration | App after `register_graph_routes` | ACP route exists; `session/new` reaches `CodingSessionAdmission.admit`. |
| T-ACP-13 | R001.6 | Unit | Untrusted root, undeclared capability, denied permission, no client | One typed refusal each; nothing forwarded. |
| T-ACP-14 | R001.7 | Unit | Admit, granted write, denied command | One trace record each; no file content. |
| T-ACP-15 | R001.8 | Integration | `session/new` with a temporary trusted root and a fake client | Read passes, write waits for permission, untrusted root refused. |

## Release proof

Record the exact commit, `uv run pytest` result for the targeted module, and the fast-subset hook results (`complexity-staged`, `kiss-staged`, `dupehound-changed`, `jscpd-differential`) on the changed files. A source test alone does not establish served or integration acceptance against a real meristem adapter. That remains open until a live receipt exists.


## R001.9 current-request authority guard

`tests/acp/test_session_policy.py` checks each message against a separately
resolved principal. Missing identity, a different principal or tenant, and
both widened and narrowed scopes refuse without updating activity. An equal
verified snapshot retains existing idle, absolute expiry and unavailable-adapter
behavior. These are policy tests only; they do not establish credential
verification, a served ACP transport, permission exchange or durable recovery.


## R001.9.1 SDK projection source qualification

`tests/acp/test_adapter.py` starts a real stdio subprocess and communicates
through the pinned ACP SDK. The host uses a FunctionModel and synthetic test
authority; client reads use a temporary file. Tests distinguish session identity
from conversation history, which remains host-owned. They cover cancellation,
refused effects and absolute client paths, bounded text and previews, absent
adapter authority and explicit unsupported recovery. These source-overlay tests
are not installed AU wheel or authenticated remote transport acceptance.

The protocol projection reuses `default_coding_presenter` from harness 0.57.0
and native Pydantic stream event types. It does not run the autonomous Pydantic
ACP adapter. Private thinking and raw tool arguments/results are not published.
Only selected client file locations and non-executing diffs are public.


`tests/acp/test_local_history.py` checks predecessor binding, completed-text codec compatibility, foreign sessions, stale runs and byte/turn limits.
It also checks failed and cancelled turns, uncertain saves and close cleanup.
`test_adapter.py` also drives two real SDK prompts through the source local
history composition and proves prior text reaches the scripted model while
cancelled/concurrent prompts and a different session do not. The local backend
startup tests use the existing ephemeral identity issuer and an unknown model
provider to prove startup/failure/exit behavior without provider credentials or
network traffic. No durable or installed release acceptance follows from these
source tests.


The stdio wrapper retains SDK JSON-RPC parsing but imposes hard 64 KiB newline
frames, 512 inbound frames, a 300-second receive idle limit and a one-hour
connection lifetime. SDK 0.11's buffer setting alone is not a hard frame limit.
EOF, truncated/oversized frames, caller cancellation and child cleanup are tested.
A streamed answer followed by a completion-store failure yields an error, never
an acknowledged persisted continuation. Local prompts are limited to 16 KiB and
outbound updates to 64 KiB per turn. None of these bounds establish durable replay.

## R001.9.2 Experimental HTTP/SSE source qualification

`tests/acp/test_http_transport.py` uses the actual ACP SDK over a real loopback
HTTP/SSE carrier, including the shared identity middleware with an ephemeral
RSA-signed JWT and injected test JWKS. It checks invalid/expired/wrong-audience
credentials, foreign principals/tenants/scopes, bounded queues/messages/body
read time, cancellation, connection lifetime, disconnect and application shutdown.
The model is scripted; this does not qualify live providers, installed producer
wheels, durable recovery or standardized ACP Streamable HTTP. Registration
without a trusted application factory fails closed with authenticated 503.

`test_native_observer.py` checks concurrent principal/run isolation and unchanged request/tool binding.
It checks absent, foreign and reused native admission, plus copied observer revocation.
It also checks callback failure, cancellation and missing producer APIs.
These host-plumbing tests are not central operation admission or history proof.
Separately admitted child runs do not inherit the parent's observer.
This includes child asyncio tasks from server tools.
The same native run cannot bind twice. Central cancellation requires an actual task-owner cancellation receipt.
Canceling an awaiting Python task alone does not settle its native lease.
The admission callback test drives the real authority dispatch with a controlled
work-item owner. It checks returned owner IDs before execution, ignores forged
message IDs and proves callback failure prevents execution. It covers owner
cancellation, callback cancellation, failed settlement and inconsistent readback.
Each case admits once without replay. These tests do not prove live engine storage.

`test_real_local_composition_success_history_cancel_and_close` starts the actual
local entrypoint in a subprocess. Only the public model provider supplies a
FunctionModel; local authority minting, default planning and bounded history stay
unchanged. It checks a successful turn, continuation, cancellation without saving
the cancelled turn, and wire close. Existing startup tests cover missing explicit
local selection, invalid limits and invalid roots without protocol success.

## R001.9.3 Governed central source qualification

`tests/acp/test_central_runtime.py` drives the real ACP SDK and HTTP/JWT path
through HostedInvocation, operation policy and A2A admission.
It retains the native task plan, AU dependency execution, server tools and owner commit. FunctionModel and
controlled graph/effect owner ports replace external services. The final answer
is published without private thinking, tool results or intermediate node output.
Tests cover first-turn success, second-turn refusal, nonterminal outcomes,
cancellation before admission and during execution, uncertain cancellation, and
same-connection bearer renewal before the original token expires. The prompt
after original expiry uses the new verified caller. These are source-path tests,
not live graph storage, provider, deployment or installed-release acceptance.

Shutdown tests delay threaded admission beyond the cancellation and shutdown waits.
The factory reports uncertainty but retains the operation callback. Late admission
then cancels through the owner without execution. Expired credentials cannot
renew between authority-watch checks.

Renewal tests refuse changed groups, roles, actor kind, policy, audience, issuer,
JWKS location and configured algorithms. Rotated expiry with unchanged verified
authorization remains supported. Active execution retains its admitted authority.

## Row coverage

| Row | Test |
|---|---|
| `ARBORA-ACP-R001.4` | `tests/acp/test_coding_session_behavior.py::test_trusted_root_read_write_and_standing_grant` (planned; T-ACP-11) |
| `ARBORA-ACP-R001.5` | `tests/acp/test_acp_routes_wiring.py::test_effect_path_reaches_decide_effect` (planned; T-ACP-12) |
| `ARBORA-ACP-R001.6` | `tests/acp/test_coding_session_refusal.py::test_each_reason_is_typed_and_forwards_nothing` (planned; T-ACP-13) |
| `ARBORA-ACP-R001.7` | `tests/acp/test_coding_session_evidence.py::test_record_fields_without_content` (planned; T-ACP-14) |
| `ARBORA-ACP-R001.8` | `tests/acp/test_coding_session_hot_path.py::test_read_passes_write_waits_untrusted_root_refused` (planned; T-ACP-15) |
| `ARBORA-ACP-R001.10.1` | `tests/acp/test_client_effects.py::test_a_yes_is_for_one_exact_effect_and_is_spent_once`, `tests/acp/test_client_effects.py::test_the_question_holds_the_exact_change_and_no_is_the_first_answer`, `tests/acp/test_client_effects.py::test_a_yes_for_the_session_covers_plain_edits_only`, `tests/acp/test_client_effects.py::test_the_client_hears_the_start_text_and_its_refusal_reaches_the_model`, `tests/acp/test_client_effects.py::test_only_a_command_with_a_yes_can_be_watched`, `tests/acp/test_client_effects.py::test_a_person_can_think_longer_than_an_idle_session_lives`, `tests/acp/test_client_effects.py::test_a_question_names_the_danger_of_a_command`, `tests/acp/test_client_effects.py::test_a_plain_command_has_no_danger_mark` |
| `ARBORA-ACP-R001.10.2` | `tests/acp/test_client_effects.py::test_the_model_gets_the_tools_that_the_client_can_serve` |
| `ARBORA-ACP-R001.10.3` | `tests/acp/test_client_effects.py::test_a_tool_call_is_one_card_from_its_start_to_its_end`, `tests/acp/test_client_effects.py::test_a_refused_tool_call_fails_and_a_long_answer_is_marked`, `tests/acp/test_client_effects.py::test_thinking_is_shown_only_where_the_setting_allows_it`, `tests/acp/test_client_effects.py::test_no_update_shows_a_secret_of_a_call` |
| `ARBORA-ACP-R001.10.4` | `tests/acp/test_client_effects.py::test_each_limit_is_a_setting_and_an_ended_turn_names_it` |
| `ARBORA-ACP-R001.9.1` | `tests/acp/test_adapter.py::test_real_stdio_streams_au_text_and_reads_client`, `tests/acp/test_local_runtime.py::test_real_local_composition_success_history_cancel_and_close` |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-ACP-R001.4` | ARBORA-ACP-R001.4 (an unknown method refuses) | ARBORA-ACP-R001.4 (no connected client refuses) | n/a: one session decides one step at a time | n/a: a decision does nothing by itself | n/a: a decision is not retried | ARBORA-ACP-R001.4 (an idle or old session refuses) | ARBORA-ACP-R001.4 (only a trusted root and a declared step pass) | n/a: nothing is stored |
| `ARBORA-ACP-R001.5` | ARBORA-ACP-R001.5 (a path outside the root refuses) | ARBORA-ACP-R001.5 (no connected client refuses) | n/a: the order of the connection holds | ARBORA-ACP-R001.5 (a refused step is not sent) | n/a: a step is not sent twice | ARBORA-ACP-R001.5 (the session limits hold) | ARBORA-ACP-R001.5 (the policy decides before the client is asked) | n/a: nothing is stored |
| `ARBORA-ACP-R001.6` | ARBORA-ACP-R001.6 (an undeclared step refuses) | ARBORA-ACP-R001.6 (no connected client refuses) | n/a: a refusal changes nothing | ARBORA-ACP-R001.6 (nothing is sent after a refusal) | n/a: a refusal is not retried | ARBORA-ACP-R001.6 (a session past its limit refuses) | ARBORA-ACP-R001.6 (a no refuses) | n/a: nothing is stored |
| `ARBORA-ACP-R001.7` | n/a: the row refuses nothing | n/a: the record goes to the log | n/a: one record for one decision | n/a: a record is whole or absent | n/a: no retry | n/a: no limit | ARBORA-ACP-R001.7 (the record names the person and the tenant) | n/a: no migration |
| `ARBORA-ACP-R001.8` | ARBORA-ACP-R001.8 (an untrusted root refuses) | n/a: the test brings its server | n/a: one session | ARBORA-ACP-R001.8 (the write waits and the read passes) | n/a: no retry | n/a: no limit of its own | ARBORA-ACP-R001.8 (a foreign person is refused) | n/a: no migration |
| `ARBORA-ACP-R001.9.1` | ARBORA-ACP-R001.9.1 (a path that leaves the root refuses) | ARBORA-ACP-R001.9.1 (a missing host refuses) | ARBORA-ACP-R001.9.1 (a second prompt during a run refuses) | ARBORA-ACP-R001.9.1 (a cancelled read ends the run) | n/a: a turn is not repeated | ARBORA-ACP-R001.9.1 (prompt, frame and turn have bounds) | ARBORA-ACP-R001.9.1 (a changed identity refuses) | n/a: nothing is stored |
| `ARBORA-ACP-R001.10.1` | ARBORA-ACP-R001.10.1 (an answer that was not offered is a no) | ARBORA-ACP-R001.10.1 (a client that is gone refuses) | ARBORA-ACP-R001.10.1 (a file that changed meanwhile is refused by the client) | ARBORA-ACP-R001.10.1 (a no sends nothing) | ARBORA-ACP-R001.10.1 (a yes is spent by one effect) | ARBORA-ACP-R001.10.1 (a session that waits for a person is not idle) | ARBORA-ACP-R001.10.1 (a yes covers one digest, or plain edits in the folder) | n/a: a yes ends with its session |
| `ARBORA-ACP-R001.10.2` | ARBORA-ACP-R001.10.2 (an undeclared step refuses) | ARBORA-ACP-R001.10.2 (a client without files gets no file tools) | n/a: the declaration is read once | n/a: the set is whole | n/a: no retry | n/a: no limit | ARBORA-ACP-R001.10.2 (an offered tool still needs its yes) | n/a: nothing is stored |
| `ARBORA-ACP-R001.10.3` | ARBORA-ACP-R001.10.3 (arguments that can not be read show the name only) | n/a: the display needs no service | ARBORA-ACP-R001.10.3 (two open calls keep their own cards) | ARBORA-ACP-R001.10.3 (a failed call ends as failed) | n/a: no retry | ARBORA-ACP-R001.10.3 (a long answer is cut with a marker) | ARBORA-ACP-R001.10.3 (thinking follows its setting) | n/a: thinking is not stored |
| `ARBORA-ACP-R001.10.4` | ARBORA-ACP-R001.10.4 (a value that is not above zero refuses to start) | n/a: the settings are local | n/a: the limits are read once | ARBORA-ACP-R001.10.4 (a turn that a limit ended names the setting) | n/a: no retry | ARBORA-ACP-R001.10.4 (each limit names its setting) | ARBORA-ACP-R001.10.4 (an unknown failure tells its kind only) | n/a: a setting is read at the start |
| `ARBORA-ACP-R001.1` | ARBORA-ACP-R001.1 (a request without a verified principal is refused with the reason unauthenticated, without an error code; the code gives a reason in lower case and no taxonomy code) | ARBORA-ACP-R001.1 (an unavailable chat-adapter probe refuses admission and messages with the reason chat_adapter_unavailable, without an error code) | ARBORA-ACP-R001.1 (the principal binding of a session is immutable) | n/a: admission either binds the session or refuses it, so no half admitted session exists | n/a: the row adds no retried operation and admission keeps no retry state | ARBORA-ACP-R001.1 (a passed idle or absolute limit refuses with the reason idle_expired or absolute_expired, without an error code) | ARBORA-ACP-R001.1 (only a verified principal is admitted) | n/a: the session model is new and migrates no stored session |
| `ARBORA-ACP-R001.3` | ARBORA-ACP-R001.3 (an empty workspace root and an unknown capability name are refused as invalid) | n/a: the model is a plain in-process value with no outside service to reach | n/a: a frozen value is read-only and has no writer to race | n/a: a model value is built whole or not at all, so no partial state exists | n/a: building the same request again gives an equal value with no side effect | n/a: the model holds no time, size or count limit of its own | n/a: the model only stores values and grants no caller any right | ARBORA-ACP-R001.3 (the session snapshot keeps its fields and gains no mutable one) |
| `ARBORA-ACP-R001.9.2` | ARBORA-ACP-R001.9.2 (duplicate IDs, stale responses and event replay are refused; the code gives a reason in lower case and no taxonomy code) | n/a: the profile reuses the gateway identity path and starts no other service | n/a: each connection has its own correlation and queue so connections share no state | ARBORA-ACP-R001.9.2 (a disconnect cancels the active work) | ARBORA-ACP-R001.9.2 (SSE replay is refused so a repeated event is not delivered twice) | ARBORA-ACP-R001.9.2 (frames, connections and queues are bounded) | ARBORA-ACP-R001.9.2 (identity comes only from the gateway verified path and never from a query or body) | n/a: the profile is experimental and stores no replay data to migrate |
| `ARBORA-ACP-R001.9.3` | ARBORA-ACP-R001.9.3 (a continuation or a nonterminal outcome is refused and not answered; the row and its code name no error code) | ARBORA-ACP-R001.9.3 (when the task owner does not confirm a stop, the result reports uncertainty) | ARBORA-ACP-R001.9.3 (a stop before or after admission is settled by the task owner and readback) | ARBORA-ACP-R001.9.3 (an unconfirmed settlement is reported as uncertain and not as done) | n/a: each turn is served on its own admitted receipt, so nothing is replayed | n/a: the answer waits on the owner readback and not on a time limit of its own | ARBORA-ACP-R001.9.3 (renewed credentials supply the current caller only with unchanged verified authorization and verifier configuration) | n/a: the factory is opt in, so no stored run changes on upgrade |
| `ARBORA-ACP-R001.10.5` | n/a: each card reads the call the program made and takes no input of its own | ARBORA-ACP-R001.10.5 (only the watched run tells its calls, so a run that is not watched shows none) | n/a: each call keeps its own number in its program, so calls do not share a card | ARBORA-ACP-R001.10.5 (the result of the program itself is not shown, since it may hold the text of a file) | n/a: the run events keep each call in the same form, so a replay adds no second card | n/a: each card is one row with no size or wait part of its own | ARBORA-ACP-R001.10.5 (the masking and hidden answers of the direct answer hold for each call inside) | n/a: the card is built from existing run events and adds no stored format |
| `ARBORA-ACP-R001.10.6` | n/a: the card is built from the call's own ended record and takes no input | ARBORA-ACP-R001.10.6 (a refused step shows one sentence and never its code) | n/a: each call's card is built on its own, with no shared state between calls | ARBORA-ACP-R001.10.6 (the answer stays in the card for the person who opens it) | n/a: a repeated call shows its own card and does not merge with the first | ARBORA-ACP-R001.10.6 (the card says in its line how many rows the whole answer has) | ARBORA-ACP-R001.10.6 (a no from the person, a place outside the folder and a rule each get a different sentence) | n/a: the card reads run events already kept, so no stored format changes |
| `ARBORA-ACP-R001.11.1` | ARBORA-ACP-R001.11.1 (a session path is only a label, and no server code opens or runs anything under it) | ARBORA-ACP-R001.11.1 (an empty trusted roots list admits no folder of the server) | n/a: each session admits its own folder with no shared state between sessions | ARBORA-ACP-R001.11.1 (when the client is gone or lacks a capability, nothing falls back to the disk or the shell of the server) | n/a: opening a session keeps no retry state, so a repeat opens only the same label | n/a: the label is a string with no size or wait part of its own | ARBORA-ACP-R001.11.1 (only the client of that person is reached for steps in a client folder) | n/a: the folder kind is a new field on sessions and stores no data to migrate |
| `ARBORA-ACP-R001.11.2` | ARBORA-ACP-R001.11.2 (a refusal names the setting that caused it) | ARBORA-ACP-R001.11.2 (without sign-in a client folder opens only for a caller on the loopback address) | n/a: each check decides one open or use, with no shared state | n/a: the check is one decision per open, with no partial access | ARBORA-ACP-R001.11.2 (the rights are asked again at each load, each turn and each effect, so a repeated use is checked again) | n/a: the check reads the present right and sets no time limit of its own | ARBORA-ACP-R001.11.2 (the switch turns client folders off, and the groups limit them to the named groups, and an empty group list means every such person) | n/a: the row adds one access class and stores no data |
| `ARBORA-ACP-R001.11.3` | ARBORA-ACP-R001.11.3 (a call that names another command than the one shown is asked again) | ARBORA-ACP-R001.11.3 (before the question and again after the yes, arbora asks whether the run may still act) | ARBORA-ACP-R001.11.3 (a stop between the yes and the step does nothing) | ARBORA-ACP-R001.11.3 (the effect sent is the effect that was shown) | ARBORA-ACP-R001.11.3 (a yes that comes after the stop does nothing, so a late answer repeats nothing) | n/a: the run is bounded by the budget and stop of its person, and this row sets no limit of its own | ARBORA-ACP-R001.11.3 (the client side is bound by the host to exactly the run that the person watches, and no caller sets it) | n/a: the row adds one host-only field and stores no other data |
| `ARBORA-ACP-R001.11.4` | n/a: each turn takes the person's words as its input with no typed field | n/a: a turn starts its own run and needs no other service to begin | ARBORA-ACP-R001.11.4 (a session has one turn at a time) | n/a: a run that stops midway is awaited to its end, so no half turn is kept | n/a: a repeated message is a new turn in the same conversation with no retry state | ARBORA-ACP-R001.11.4 (a turn has no time limit for a call, and its run is awaited to its end) | ARBORA-ACP-R001.11.4 (thinking goes only to the person who owns the run, and only when the setting to show it is on) | n/a: the conversation keeps earlier turns in existing session state, with no stored format change |
| `ARBORA-ACP-R001.11.5` | ARBORA-ACP-R001.11.5 (the session of another person is refused like one that does not exist, with UNKNOWN_SESSION) | n/a: the list reads the stored conversations of the tenant and needs no other service | n/a: each list and load reads its own conversations and shares nothing | n/a: a load gives the earlier turns and the folder label in one answer, with no partial load | n/a: a repeated load asks the rights again and brings back no yes | n/a: the row sets no limit and reads stored data | ARBORA-ACP-R001.11.5 (a load asks the rights again and brings back no yes, so a loaded session has no standing yes) | ARBORA-ACP-R001.11.5 (a person may delete a session, and its folder label goes with it) |
| `ARBORA-ACP-R001.11.6` | ARBORA-ACP-R001.11.6 (an answer from another connection counts for nothing) | ARBORA-ACP-R001.11.6 (a session whose run works in another process does not open twice, and that run is told to stop on a take over) | ARBORA-ACP-R001.11.6 (only the holding connection gets questions and steps, and a take over happens only when the other connection says so) | ARBORA-ACP-R001.11.6 (after a break the load says for each open effect whether it happened, did not happen or is unknown) | ARBORA-ACP-R001.11.6 (an effect is sent once and is never sent again after a break) | n/a: the row sets no deadline of its own for a hold | ARBORA-ACP-R001.11.6 (a session held by another process is refused with SESSION_OPEN_ELSEWHERE) | n/a: the row adds an effect book type and stores no earlier data |
| `ARBORA-ACP-R001.11.7` | ARBORA-ACP-R001.11.7 (a session that is not known is refused with UNKNOWN_SESSION) | n/a: the standing yes lives in the admission of the session and needs no other service | n/a: each withdrawal removes one yes and shares nothing | n/a: a withdrawal removes the yes as one step, so no half withdrawn yes remains | n/a: a repeated withdrawal removes nothing more, since the yes is already gone | ARBORA-ACP-R001.11.7 (a yes ends with the session, and a load asks again) | ARBORA-ACP-R001.11.7 (the yes is bound to the person, the session and the folder) | n/a: the row adds a listing of allowed calls and stores no data |
| `ARBORA-ACP-R001.11.8` | n/a: the record is written from the call the client made and takes no typed input | ARBORA-ACP-R001.11.8 (an effect that has no record does not start) | n/a: each effect is recorded under its own entry, so two effects share no record | ARBORA-ACP-R001.11.8 (an effect whose end has no record is reported as done but not recorded) | n/a: a repeated effect is a new entry with its own begin and end | n/a: the entry is written once per effect with no size or wait part | ARBORA-ACP-R001.11.8 (only the owner of the session reads the folder label, and no log or trace holds it) | n/a: the record is a new entry kind and changes no stored data |
| `ARBORA-ACP-R001.11.9` | ARBORA-ACP-R001.11.9 (an answer with a wrong shape ends the step and not the connection of another person) | n/a: the check reads the settings and the answer and calls no other service | n/a: each answer is checked on its own, with no shared state | n/a: a checked answer is kept or dropped whole, with no partial step | n/a: a checked answer is kept as content only, and a repeat is checked again with the same settings | ARBORA-ACP-R001.11.9 (the size, the encoding and the count of what a client sends are checked against the settings) | ARBORA-ACP-R001.11.9 (nothing that a client sends is an instruction, a right or an approval for arbora) | n/a: the check adds one function and no stored data changes shape |
| `ARBORA-ACP-R001.11.10` | n/a: the door takes no request input when the process starts | ARBORA-ACP-R001.11.10 (a door that is not composed says why in the log) | n/a: the door is composed once at start, so no two compositions race | n/a: the door is composed once at start and has no stored state to repair | n/a: a restart composes the door again and keeps no state from the last one | n/a: composing the door has no size limit and waits for no request | ARBORA-ACP-R001.11.10 (without a token there is no connection to the door, and the switch ends the door for everybody) | n/a: the door adds no stored data and changes no existing route |
| `ARBORA-ACP-R001.11.11` | ARBORA-ACP-R001.11.11 (a question without an answer decides nothing) | ARBORA-ACP-R001.11.11 (a person who does not decide here reads where the decision is made, and the run waits for it) | ARBORA-ACP-R001.11.11 (a stop ends the wait, and a decision that has begun still runs to its end and its audit entry is closed) | ARBORA-ACP-R001.11.11 (the session asks arbora in the name of its person only for a question, its decision and a stop) | ARBORA-ACP-R001.11.11 (the yes covers this one call, so a repeated call asks again) | n/a: the wait for a decision is ended by a stop, and the row sets no time limit of its own | ARBORA-ACP-R001.11.11 (approvals decide alone, with the rights of the person of the connection and all its rules, and no yes for the folder covers a connector) | n/a: the row adds a question class and stores no data |
| `ARBORA-ACP-R001.11.12` | ARBORA-ACP-R001.11.12 (an address inside a text counts as well, including a host without a scheme) | ARBORA-ACP-R001.11.12 (a read at a connector that is not an own one waits for the person) | ARBORA-ACP-R001.11.12 (one yes covers one call, and the exact shown call leaves once) | ARBORA-ACP-R001.11.12 (a part of a graph query that goes to another place counts as well) | ARBORA-ACP-R001.11.12 (the model does not send a plan back for its own call) | n/a: the row sets no time limit and waits for the person | ARBORA-ACP-R001.11.12 (a tool that runs commands or programs waits each time, whatever the mark says) | n/a: the row adds a shown first rule and stores no data |
| `ARBORA-ACP-R001.11.13` | n/a: the holder is named by the session alone, with no typed input | ARBORA-ACP-R001.11.13 (an installation with one process keeps its holder table in that process) | ARBORA-ACP-R001.11.13 (a take-over moves the holder in one step, and the earlier process stops its turn at once) | n/a: the holder moves in one step, so no half-moved holder is left | n/a: a repeated take-over moves the holder to the same process with no new state | ARBORA-ACP-R001.11.13 (the holder of a session stands in the engine with a time limit) | ARBORA-ACP-R001.11.13 (a session open in another process is turned away as open elsewhere) | n/a: the next release adds the engine holder and the one-process setup keeps its table |
| `ARBORA-ACP-R001.11.14` | ARBORA-ACP-R001.11.14 (a call that writes or names an address asks each time) | n/a: the yes is a stored option of the session and needs no other service | n/a: one yes covers one connector, so two connectors do not share it | ARBORA-ACP-R001.11.14 (each read under the yes is in the run record with the word session) | n/a: a repeated read under the yes asks nothing new, as the yes stands until the session ends | ARBORA-ACP-R001.11.14 (the yes stands until the session ends) | ARBORA-ACP-R001.11.14 (the option names the connector, and the person withdraws the yes in the list of the session) | n/a: the row adds one option kind and stores no data |
| `ARBORA-ACP-R001.11.15` | n/a: a step is built from the tool event the run emits, with no typed input of the person | ARBORA-ACP-R001.11.15 (a turn whose steps have no room says that they are missing) | n/a: each step is kept under its own run event, so two runs share no card | ARBORA-ACP-R001.11.15 (a turn that was stopped or that failed says so below its question) | n/a: a repeated load shows the same stored steps and writes none back | ARBORA-ACP-R001.11.15 (the start and the end of a command output are kept, with a mark for the part left out) | ARBORA-ACP-R001.11.15 (the text of a file is never kept in the history, only its size, and secrets are masked as in every run record) | n/a: the steps are kept in the existing event log, so no stored format changes |
| `ARBORA-ACP-R001.11.16` | n/a: the stop request takes no caller value beyond the process | ARBORA-ACP-R001.11.16 (a run that arbora did not end this way ends when its hold is over, and a load answers that the session is ending until then) | ARBORA-ACP-R001.11.16 (each stop is a request of its own, so a later one ends a run without a worker) | ARBORA-ACP-R001.11.16 (arbora waits at most five seconds until the end of each run is stored) | ARBORA-ACP-R001.11.16 (a later stop request ends a run that an earlier one did not end) | ARBORA-ACP-R001.11.16 (the session opens again as soon as arbora serves again, since no hold remains) | n/a: the stop acts on this process own runs and adds no access rule | n/a: the row adds a stop step to the host lifespan and changes no stored record shape |
| `ARBORA-ACP-R001.11.17` | n/a: the request check reads the sign-in it is given, with no caller value | ARBORA-ACP-R001.11.17 (a person who is disabled or has lost the right ends the turn at the next step, and the reason names it) | ARBORA-ACP-R001.11.17 (arbora looks at a person once for all open connections of that person) | ARBORA-ACP-R001.11.17 (a connection ends when its person is no longer allowed or its sign-in was not renewed, and its last message says why) | ARBORA-ACP-R001.11.17 (a newer sign-in takes the place of the earlier one for the same person with the same rights) | ARBORA-ACP-R001.11.17 (a change found by the provider or another process is found after ACP_PERSON_CHECK_SECONDS, default 5, and at most one second later) | ARBORA-ACP-R001.11.17 (before each step arbora asks whether the person still holds the right, and the run works under its own delegation) | n/a: the row adds a person check and stores no data |
| `ARBORA-ACP-R001.11.18` | n/a: the carried turn takes the place the client names and checks no other input | ARBORA-ACP-R001.11.18 (a connection from another place ends the turn, and a session without a place ends its turn with its connection) | ARBORA-ACP-R001.11.18 (the next connection of the same person from the same place takes the running turn) | ARBORA-ACP-R001.11.18 (a step that was sent and changes something is not sent again, and the model reads that its end is unknown) | ARBORA-ACP-R001.11.18 (a read is sent again after the break, and a question is asked again) | ARBORA-ACP-R001.11.18 (the wait ends after ACP_SESSION_IDLE_SECONDS, and the model reads that setting) | ARBORA-ACP-R001.11.18 (before each step, and while it waits, arbora asks whether the run may go on, and a stop, a disabled person or a lost right ends it) | n/a: the row adds a carried turn and stores no data of its own |
| `ARBORA-ACP-R001.11.19` | ARBORA-ACP-R001.11.19 (without a choice the load says none) | ARBORA-ACP-R001.11.19 (a model that is not there any more, or not for this person, is named with those that the person may choose) | n/a: each load reads one session and shares nothing | n/a: the load reads one stored field, so no partial model is shown | n/a: a repeated load gives the same model from the same stored turn | n/a: the load waits for no deadline and reads stored data | ARBORA-ACP-R001.11.19 (arbora takes no other model in place of the one that is gone) | n/a: the row adds fields to the answer and stores no data |

## Row test entries

- `ARBORA-ACP-R001.1`: `tests/acp/test_session_policy.py::test_admit_refuses_without_principal` observes that an unauthenticated caller, an expired session and an unavailable chat adapter are each refused at admission.
- `ARBORA-ACP-R001.3`: `tests/acp/test_coding_session.py::test_frozen_model_and_no_grant_injection` observes that the request and grant types are frozen and that an empty root or an undeclared capability name is refused.
- `ARBORA-ACP-R001.9.2`: `tests/acp/test_http_transport.py::test_real_http_sdk_stream_and_client_file_read` observes that unauthorized and cross-caller requests, duplicate or stale responses and replayed events are each refused and that a disconnect cancels active work.
- `ARBORA-ACP-R001.9.3`: `tests/acp/test_central_runtime.py::test_central_actual_dependency_run_projects_only_committed_answer` observes that only the committed final answer reaches the client and private events stay out of it.
- `ARBORA-ACP-R001.10.5`: `tests/acp/test_inside_calls.py::test_a_call_inside_of_a_program_is_a_card_below_it` observes that each call inside a program shows as its own card in order, and that a question names that call.
- `ARBORA-ACP-R001.10.6`: `tests/acp/test_inside_calls.py::test_a_call_of_arbora_says_in_one_line_what_was_asked_and_how_much_came` observes that a finished call of arbora shows one line with its title and its count, and that a refused step shows one sentence.
- `ARBORA-ACP-R001.11.1`: `tests/acp/test_client_folder.py::test_a_label_that_exists_on_the_server_causes_no_file_or_process_call` observes that a client folder causes no file or process call on the server, and that nothing falls back to the server.
- `ARBORA-ACP-R001.11.2`: `tests/acp/test_client_folder.py::test_the_switch_and_the_groups_name_their_setting` observes that a client folder opens only for a person with a verified sign-in and the right, that the switch and the groups name their setting, and that a withdrawn right ends the next effect.
- `ARBORA-ACP-R001.11.3`: `tests/acp/test_effect_book.py::test_a_yes_that_comes_after_the_stop_does_nothing` observes that a folder run acts only as an ordinary run of its person, and that a yes after a stop or for another command does nothing.
- `ARBORA-ACP-R001.11.4`: `tests/acp/test_central_door.py::test_a_second_turn_knows_the_first_one` observes that a second turn of a session gets the earlier turns, and that text and tool cards come while the run works.
- `ARBORA-ACP-R001.11.5`: `tests/test_folder_runs.py::test_the_item_of_a_folder_run_names_its_session_and_label_and_no_other_run` observes that a person lists and loads only their own sessions, and that the session of another person is refused like one that does not exist.
- `ARBORA-ACP-R001.11.6`: `tests/acp/test_central_door.py::test_two_windows_answer_the_same_question_and_one_counts` observes that two connections of one person take over a session only by a take over, and that after a break each open effect is told as happened, did not happen or unknown.
- `ARBORA-ACP-R001.11.7`: `tests/acp/test_client_folder.py::test_a_standing_yes_is_listed_and_withdrawn` observes that a standing yes for a session is listed and withdrawn, and that the next edit after a withdrawal asks again.
- `ARBORA-ACP-R001.11.8`: `tests/acp/test_client_folder.py::test_the_path_of_a_person_is_in_no_log` observes that each folder effect is recorded by name without its content, and that an effect without a record does not start.
- `ARBORA-ACP-R001.11.9`: `tests/acp/test_client_folder.py::test_an_answer_of_the_client_is_checked_and_stays_content` observes that a client answer is checked and stays content, and never becomes an instruction or an approval.
- `ARBORA-ACP-R001.11.10`: `tests/acp/test_central_door.py::test_the_served_process_has_the_door` observes that the served process has its door, and that a refusal names whether the door or its adapter is missing.
- `ARBORA-ACP-R001.11.11`: `tests/acp/test_run_question.py::test_the_question_shows_the_whole_call_and_arbora_judges_the_answer` observes that a held call is asked for in the session with the whole call shown, that a yes covers only that call, and that a stop ends the wait.
- `ARBORA-ACP-R001.11.12`: `tests/acp/test_outgoing_calls.py::test_an_address_is_asked_about_also_when_nothing_was_read` observes that an address in a call, a query, a program or a page is asked about, and that a read at an own connector is not shown.
- `ARBORA-ACP-R001.11.13`: `tests/acp/test_door_rights.py::test_two_processes_never_hold_one_session` (planned) observes that a session held by one process is never held by a second process, also between two turns.
- `ARBORA-ACP-R001.11.14`: `tests/acp/test_outgoing_calls.py::test_a_yes_for_the_session_covers_the_reads_of_one_connector_only` observes that one yes for a session covers the reads at one connector only, and that a write or an address asks each time.
- `ARBORA-ACP-R001.11.15`: `tests/acp/test_central_door.py::test_the_steps_of_a_turn_come_back_and_the_next_turn_knows_them` observes that a loaded session shows each step of a turn as a card that has ended, in its order.
- `ARBORA-ACP-R001.11.16`: `tests/acp/test_central_runtime.py::test_an_orderly_end_stops_the_folder_runs_and_waits_for_them` observes that an orderly end of arbora stops the folder runs and waits for their end, and that the session opens again once arbora serves again.
- `ARBORA-ACP-R001.11.17`: `tests/acp/test_long_turn_real_engine.py::test_a_turn_works_on_after_its_first_sign_in_has_ended` observes that a turn goes on while its person holds the right and ends by name when the person is disabled, and that many connections of one person ask once in the set time.
- `ARBORA-ACP-R001.11.18`: `tests/acp/test_long_turn_real_engine.py::test_a_turn_works_on_when_nobody_renews_its_sign_in` observes that a turn keeps working after its connection breaks, that the next connection of the same place takes the running turn over, and that a sent change is never sent again.
- `ARBORA-ACP-R001.11.19`: `tests/acp/test_session_comes_back.py::test_a_conversation_keeps_its_model_or_says_that_it_is_gone` observes that a load says which model the last turn was started with, and that a model no longer allowed is named with the models the person may choose.
