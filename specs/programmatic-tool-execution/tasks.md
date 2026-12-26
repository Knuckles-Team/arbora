# ARBORA-PTE — Implementation tasks

Governing spec: [spec.md](spec.md). Design: [plan.md](plan.md). Rows: [requirements.md](requirements.md).

Each task names exactly one row and lands with its proof. Tasks run producer first: the operation entry registers before the behaviour that rides it, and each row's test lands with its producer task. `[P]` marks a task that may run in parallel with its siblings; `[US1]` to `[US3]` name the user story.

- [ ] T001 [P] [US1] ARBORA-PTE-R001 Inventory the existing owners and reuse candidates: the registry factory module tuple, the fleet.call operation entry, the FleetCaller decision helper, the three audit writers and the capacity partition limiter.
- [ ] T002 [US1] ARBORA-PTE-R001 Add the operation module with the parameter and result models and the operation entry; register it in the factory tuple with verb act, effect write, audit event, scope mcp:delegate, the HTTP shape and the idempotency rule.
- [ ] T003 [P] [US1] ARBORA-PTE-R001 Bind the served proof test: the operation registers, lists by discovery and answers one composed run over MCP and HTTP.
- [ ] T004 [US2] ARBORA-PTE-R002 Implement admitted-set resolution: compute the admitted set at invoke time, intersect a requested subset, refuse outside names with the closed code, and expose no registration surface.
- [ ] T005 [P] [US2] ARBORA-PTE-R002 Bind the admission tests: two admitted tools compose, an outside name refuses UNKNOWN_TOOL and never executes.
- [ ] T006 [US2] ARBORA-PTE-R003 Implement per-call governance through the fleet gateway decision path, one privacy-safe tool-call record per call under the run trace, and the run-level audit event.
- [ ] T007 [P] [US2] ARBORA-PTE-R003 Bind the audit privacy tests: digests, counts and timing only; no program text or argument values in any record.
- [ ] T008 [US3] ARBORA-PTE-R004 Implement the budgets: wall-clock timeout, tool-call count cap, output-size cap and memory limit, host-enforced; expiry ends the sandbox, settles in-flight calls and leaves no process.
- [ ] T009 [P] [US3] ARBORA-PTE-R004 Bind the budget tests: expiry settles and reaps; a memory kill classifies distinctly from a timeout; a never-settling call settles at chain end.
- [ ] T010 [US2] ARBORA-PTE-R005 Implement the effect boundary: destructive items refuse with a typed refusal naming the item; writes follow the direct-call classification and capacity partitions; plan confirmations cannot be manufactured.
- [ ] T011 [P] [US2] ARBORA-PTE-R005 Bind the effect tests: a destructive item refuses by name with no effect; a write item lands under the direct-call rules.
- [ ] T012 [US3] ARBORA-PTE-R006 Implement the isolation boundary: hand the program to the harness code step and its disposable sandbox, remove the arbora worker and supervisor, and refuse UNAVAILABLE naming a missing code step or layer.
- [ ] T013 [P] [US3] ARBORA-PTE-R006 Bind the isolation tests: program text that escapes the language surface reaches no host file, socket but the run door, or server variable.
- [ ] T015 [US3] ARBORA-PTE-R007 Implement the run door: one door-issued, opaque, revocable run credential, issued after the caller's token is verified, bound to the caller, the run, the admitted set, the write list, the door audience and the wall time, checked on every use and revoked at disposal.
- [ ] T016 [P] [US3] ARBORA-PTE-R007 Bind the credential test: only the minted credential reaches the gate, as the caller, and nothing does after disposal.
- [x] T9646 ARBORA-PTE-R007.1 A socket opens however long the temporary folder is. Bound to tests/core/test_socket_folder.py. Size: S.
- [ ] T014 [P] [US1] ARBORA-PTE-R001 Run the repository gate set over the family: the commit and pre-push stages, the public-spec check and the pipelines spec group, with no suppression and no ratchet.
- [ ] T017 [US3] ARBORA-PTE-R008 Probe the code step sandbox layers once at startup and report execution.run available or UNAVAILABLE in the runtime health check `code_step`.
- [ ] T018 [P] [US3] ARBORA-PTE-R008 Bind the probe tests: a missing namespace, every layer present and a raising probe.
- [ ] T019 [US1] ARBORA-PTE-R009 Serve find_tools through the run door as fleet.catalog.search under the caller, never widening the run and counted against the cap.
- [ ] T020 [P] [US1] ARBORA-PTE-R009 Bind the find tests: callable marking, no widening, the scope refusal and the cap.
- [ ] T021 [US1] ARBORA-PTE-R010 Build the composition benchmark and its evals subcommand.
- [ ] T022 [P] [US1] ARBORA-PTE-R010 Bind the benchmark test through the real invoke pipeline.
- [x] T023 [P] [US1] ARBORA-PTE-R011 Bind the code-mode benchmark: one stubbed door, a four-call program in one `execution.run` against sequential `fleet.call`; round trips and wall time measured; the fan-out driver and the empty program refuse.
- [ ] T024 [US1] ARBORA-PTE-R005.1 A wait that lasts too long is put aside and goes on later.
- [ ] T025 [US1] ARBORA-PTE-R005.2 A refused call is not asked again in the same run.
- [ ] T026 [US1] ARBORA-PTE-R012 Each connector tool is a function with names and types.
- [ ] T9803 [US1] ARBORA-PTE-R013 Arbora offers, stores and withdraws programs that worked. Next release.
- [x] T9756 ARBORA-PTE-R007.2 Each door gives the model programs and no other tool. Bound to tests/execution/test_programs_only_real_boot.py. Size: S.
- [x] T9757 ARBORA-PTE-R004.1 The operator sets each bound of a program. Bound to tests/core/test_run_bounds.py. Size: S.
