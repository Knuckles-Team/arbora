# Research: A2A

## ARBORA-A2A-R001.3.1: fork a conversation

- Turn identity: the source turn is the task id the conversation storage issued for that turn. Authorship is read from the stored first message of the turn, never from an index, a cached id or a text match.
- Revision: the source revision is a digest of the task ids, states and history lengths of the conversation. The preview digest covers the context, the turn, the revision and the retained turn ids. A mismatch of either refuses `STALE_REVISION`.
- Prefix: only completed text user and assistant pairs strictly before the source turn are kept; anything else refuses `FORK_PREFIX_UNSUPPORTED`. The source context is never changed.
- Idempotency: one key binds one exact source and edit (`IDEMPOTENCY_CONFLICT` otherwise). The new task ids derive from the key, so a retry rewrites nothing.
- Lineage: a fork record holds the lineage pointer and moves along an explicit machine (`admitted`, `seeded`, `started`); a retry resumes from the stored state.
- Run: the run id is the task id of the edited turn, handed to the SDK worker through the broker of the mounted application, so a fork starts exactly one run.
- Layering: the operation lives in `arbora.api.ops` and the host side (storage and broker binding) in `arbora.a2a`, so the unit layers keep their direction.

## Grounding

- JSON-RPC entry: `arbora/a2a/application.py:715` (`json_rpc`) and `arbora/a2a/application.py:377` (`_invoke_method`), row `ARBORA-A2A-R001`.
- Error map: `arbora/a2a/application.py:421` (`_ERROR_CODES`), rows `ARBORA-A2A-R012.2` and `ARBORA-A2A-R016.4`.
- Application factory: `arbora/a2a/application.py:736` (`create_a2a_application`) and `arbora/a2a/composition.py:99` (`build_a2a_service`), row `ARBORA-A2A-R008`.
- Service: `arbora/a2a/service.py:146` (`send_message`), `arbora/a2a/service.py:311` (`get_task`) and `arbora/a2a/service.py:382` (`agent_card`), rows `ARBORA-A2A-R017.5` and `ARBORA-A2A-R009.1`.
- Dispatch: `arbora/a2a/authority.py:873` (`dispatch`), row `ARBORA-A2A-R002.1`.
- Routing: `arbora/a2a/routing.py:122` (`route`), rows `ARBORA-A2A-R016.5` and `ARBORA-A2A-R023`.
- Admission: `arbora/a2a/admission.py:239` (`admit_tool_subset`), rows `ARBORA-A2A-R016.1` and `ARBORA-A2A-R017.2`.
- Confirm: `arbora/a2a/confirm.py:194` (`confirm_dispatch`), rows `ARBORA-A2A-R005.5` and `ARBORA-A2A-R006.5`.
- Tool-action admission: `arbora/api/domain/a2a/tool_action_admission.py:128` (`ToolActionAdmitter`), row `ARBORA-A2A-R005.4`.
- Held-item admission: `arbora/api/domain/a2a/held_item_admission.py:101` (`HeldItemAdmitter`), row `ARBORA-A2A-R006.4`.
- Audit reservation: `arbora/api/invoke/eg_audit.py:157` (`preflight`), row `ARBORA-A2A-R007`.
- Run events: `arbora/a2a/run_lifecycle.py:580` (`_publish`), row `ARBORA-A2A-R001.2.1`.
- History: `arbora/a2a/history.py:48` (`transition_history`), row `ARBORA-A2A-R011`.
- Delegated identity: `arbora/api/ops/pin_guards.py:82` (`require_delegated_identity`), row `ARBORA-A2A-R001.2.2.1`, bound by `contracts/delegated-run-identity.md`.
- Fork: `arbora/api/ops/chats_fork.py:375` (`handle_chats_fork`), row `ARBORA-A2A-R001.3.1`.
- Peer registry: `arbora/api/ops/a2a_peers.py:211` (`handle_peer_register`), row `ARBORA-A2A-R001.7`.

## Assumptions

- A-1: The engine answers every admission verdict, and Arbora decides none. Status: resolved-by-fact `arbora/a2a/admission.py:239`. Decision: a missing or partial answer refuses.
- A-2: A reclaimed run acts as its owner only through the delegation claim. Status: resolved-by-fact `arbora/api/ops/pin_guards.py:82`. Decision: Arbora never falls back to the host identity.
- A-3: A fork never changes the source conversation. Status: resolved-by-fact `arbora/api/ops/chats_fork.py:375`. Decision: the fork writes a new context with a lineage pointer.
- A-4: Cited rows of another repository may be renumbered. Status: decided D-6. Decision: an absent cited row is a recorded contradiction.

## Gap sweep

- crud: ARBORA-A2A-R001.7
- consumers: ARBORA-A2A-R015
- config: ARBORA-A2A-R001.5.4
- docs: ARBORA-A2A-R009.1
- observability: ARBORA-A2A-R007
- security-privacy: ARBORA-A2A-R006.2.1.1
- performance: ARBORA-A2A-R001.4.1
- deploy: n/a: A2A serves inside the Arbora process and adds no image or service
- non-goals: n/a: Arbora decides no admission or approval itself, because the engine answers every verdict

## Contradictions

- same-repo: C-1 to C-9 below.
- cross-repo-index: C-10 below. Every other cited row of another repository exists in the index.
- constitution: none found. A2A methods are served through the registry, and the engine answers every verdict.
- ecosystem-boundaries: none found. Arbora owns A2A serving, and the engine owns admission and approval decisions.
- C-1: `ARBORA-A2A-R001.1`, `ARBORA-A2A-R005.1` and `ARBORA-A2A-R006.1` describe fail-closed stubs that the code replaced. Resolution: decided D-3.
- C-2: `ARBORA-A2A-R005.2.5`, `ARBORA-A2A-R005.5` and `ARBORA-A2A-R006.5` run the effect through shared invoke, but the composed runner only acknowledges. Resolution: decided D-3.
- C-3: `ARBORA-A2A-R005.7` and `ARBORA-A2A-R006.7` name audit fields, but the composed sink records a digest of them. Resolution: decided D-3.
- C-4: `ARBORA-A2A-R006.2.2` composes `validate_contract_admission`, which the code does not define. Resolution: decided D-3.
- C-5: `ARBORA-A2A-R016.1` names `EG_ASSEMBLE_UNAVAILABLE`, which the code removed. Resolution: decided D-3.
- C-6: `ARBORA-A2A-R002.2.3.2` stops the consumer after releasing leases, but leases lapse instead. Resolution: decided D-3.
- C-7: `ARBORA-A2A-R026` maps malformed plan JSON to `TASK_PLAN_INVALID`, but it raises an untyped error. Resolution: decided D-3.
- C-8: `ARBORA-A2A-R002.2.4` names refusal reasons that reach the wire without `data.reason`. Resolution: decided D-3.
- C-9: Many rows cited moved files, stale line numbers and renamed functions. Resolution: decided D-5.
- C-10: `ARBORA-A2A-R025` cites `MERISTEM-BOUNDARY-R043.13`, which the index lacks. `MERISTEM-BOUNDARY-R043.8`, `MERISTEM-BOUNDARY-R043.9` and `MERISTEM-CONTROL-R035` are also absent. Resolution: decided D-6.

## Alternatives

- Rewrite each row to match the code. Rejected: that changes the specified behaviour, so each gap is a contradiction instead.
- Drop the absent meristem citations. Rejected: the owner of those rows must restore or renumber them first.
- Delete the names of missing test files. Rejected: the bound test name is the contract a later change must meet.

## Decisions

- D-1: Clauses follow the code. A `Refuses:` clause lists the codes the cited code returns, including codes the row prose does not name.
- D-2: The readiness pattern needs an underscore in each code. A row that refuses only a single-word code, such as `UNAVAILABLE`, says `Refuses: none.` It names that code in its Outcome and failure-mode cells.
- D-3: A row keeps its specified behaviour where the code differs. Its clauses state the code behaviour, and the computed status shows the gap.
- D-4: A missing test file stays named and carries `(planned)`, so the bound test is not lost.
- D-5: Stale paths, line numbers and function names were corrected from the code. Examples are `arbora/api/domain/a2a/models.py`, `arbora/api/ops/pin_guards.py` and `arbora/a2a/application.py:715`.
- D-6: An absent cited row of another repository stays cited and is reported to that repository's owner.

## Review

- Author: spec-readiness author agent ARB-C
- Reviewer: spec-readiness reviewer agent REV-A2A
- Hand-checked rows (code opened at the cited file and symbol): ARBORA-A2A-R001.1, ARBORA-A2A-R001.2.1, ARBORA-A2A-R001.2.2.1, ARBORA-A2A-R001.4.1, ARBORA-A2A-R001.5, ARBORA-A2A-R001.5.5, ARBORA-A2A-R001.7, ARBORA-A2A-R002, ARBORA-A2A-R002.1, ARBORA-A2A-R002.2, ARBORA-A2A-R002.2.1, ARBORA-A2A-R002.2.2.1, ARBORA-A2A-R002.2.2.2, ARBORA-A2A-R002.2.3.1, ARBORA-A2A-R002.2.3.2, ARBORA-A2A-R002.2.3.3, ARBORA-A2A-R002.2.4, ARBORA-A2A-R003, ARBORA-A2A-R005.1, ARBORA-A2A-R005.2.1, ARBORA-A2A-R005.2.2, ARBORA-A2A-R005.2.3, ARBORA-A2A-R005.2.4, ARBORA-A2A-R005.2.5, ARBORA-A2A-R005.3, ARBORA-A2A-R005.5, ARBORA-A2A-R005.6, ARBORA-A2A-R005.7, ARBORA-A2A-R005.8, ARBORA-A2A-R006.1, ARBORA-A2A-R006.2.1, ARBORA-A2A-R006.2.2, ARBORA-A2A-R006.4, ARBORA-A2A-R006.5, ARBORA-A2A-R006.7, ARBORA-A2A-R007, ARBORA-A2A-R011, ARBORA-A2A-R012, ARBORA-A2A-R012.1, ARBORA-A2A-R013.2, ARBORA-A2A-R016.1, ARBORA-A2A-R017.3, ARBORA-A2A-R022.1, ARBORA-A2A-R023, ARBORA-A2A-R024, ARBORA-A2A-R025, ARBORA-A2A-R026
- R-1: R001.1, R005.1, R005.2.2, R005.2.3, R005.2.4, R005.3, R005.5, R005.8, R006.1 and R006.5 still described the retired confirm and resubscribe stubs as the caller chain. Closed by: ARBORA-A2A-R005.1 (rewritten to `confirm_dispatch`, `_stream_response`)
- R-2: R005.2.5, R006.5 and R005.5 claimed the effect runs through shared invoke. The composed effect only acknowledges. Closed by: ARBORA-A2A-R005.2.5
- R-3: R005.7 and R006.7 named audit fields the sink does not store; it stores a digest. Closed by: ARBORA-A2A-R005.7
- R-4: R006.2.2 composed `validate_contract_admission`, which no code calls. Closed by: ARBORA-A2A-R006.2.2
- R-5: R016.1 kept the removed reason `EG_ASSEMBLE_UNAVAILABLE` and a stale call site in its prose, against its own Refuses. Closed by: ARBORA-A2A-R016.1
- R-6: R002.2 described `require_tool_allowed` in `steps.py`, which does not exist; the test files of R002 and R002.2 do not exist. The test names are marked planned. Closed by: ARBORA-A2A-R002.2 (decided D-3, D-4)
- R-7: R002.2.1 lists `TOOL_NOT_ALLOWED`, which the harness raises and Arbora never does. The row now says so. R002.1's test text said every subset refuses; it refuses only without `action_space`. Closed by: ARBORA-A2A-R002.2.1
- R-8: R012 named a test that does not exist; R012.1 said `A2ATransitionHistoryUnavailable` is absent while `tasks/get` raises it. Closed by: ARBORA-A2A-R012.1
- R-9: R002.2.2.1, R002.2.2.2, R002.2.3.1, R002.2.3.2 and R002.2.3.3 cited `host_bindings.py` and served `invoke` as callers and said leases are released on stop. The consumer is a host poll loop and leases lapse. `EgWorkItemFence` does not read `effect_phase`. Closed by: ARBORA-A2A-R002.2.3.2
- R-10: R005.6 listed `ACTION_CLASS_UNKNOWN`, which nothing raises; `GRANT_STORE_UNAVAILABLE` reaches the wire as -32017. R017.3 and R026 had a wrong signature, caller and error type. R003 called a static scan a runtime check. R013.2 and R022.1 named the wrong modules. Closed by: ARBORA-A2A-R005.6
- R-11: The author's disagreement for R001.7 said the p99 bound was unverified. `tests/a2a/test_peer_registry_served.py` asserts it at 200 microseconds, so the row stands. Closed by: ARBORA-A2A-R001.7
- R-12: `contracts/delegated-run-identity.md` said Arbora refuses `ACCESS_DENIED` and `UNAVAILABLE`. The code raises `RunDelegationRefused` with code `DELEGATION_INVALID` for both, and checks the pin-lag claim before the scope. Closed by: ARBORA-A2A-R001.2.2.1
- R-13: C-10 (four absent meristem rows) was checked against the index and is true; the other external citations all resolve. Closed by: decided D-6
