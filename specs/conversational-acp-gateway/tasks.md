# ARBORA-ACP — Implementation tasks

Governing [spec](spec.md) and [plan](plan.md). Rows: [requirements.md](requirements.md).

Each task line reads `- [ ] T001 [P] [US1] <ID>-R012.4 description`. Tasks run producer first.

- [x] T001 [US1] ARBORA-ACP-R001.1 Implement the typed ACP session-policy model and admission check with the unauthenticated, expiry and `chat_adapter_unavailable` refusals.
- [x] T002 [US1] ARBORA-ACP-R001.3 Define the frozen coding-session request, grant and admitted types in `arbora/acp/coding_session.py`.
- [x] T003 [US1] ARBORA-ACP-R001.4 Add `decide_effect` with the workspace trust and permission rules.
- [ ] T004 [US1] ARBORA-ACP-R001.6 Add `PERMISSION_DENIED` and return every typed reason as ACP error -32001 before any forwarded request.
- [ ] T005 [US1] ARBORA-ACP-R001.5 Add `ClientTransport` so the effect path reaches the session policy.
- [ ] T006 [US1] ARBORA-ACP-R001.7 Emit one trace record per admission and capability request.
- [ ] T007 [US1] ARBORA-ACP-R001.8 Prove the coding session over the registered route with a fake connected client.
- [x] T008 [US2] ARBORA-ACP-R001.9.1 Project admitted AU runs through the ACP SDK over stdio.
- [x] T009 [US2] ARBORA-ACP-R001.9.2 Mount the authenticated, bounded HTTP/SSE profile on the gateway.
- [x] T010 [US3] ARBORA-ACP-R001.9.3 Project the governed central final answer through `agents.run`.
- [x] T011 [US2] ARBORA-ACP-R001.10.1 One question for one effect.
- [x] T012 [US2] ARBORA-ACP-R001.10.2 A model gets the tools that the client can serve.
- [x] T013 [US2] ARBORA-ACP-R001.10.3 A person sees each step of a run.
- [x] T014 [US2] ARBORA-ACP-R001.10.4 Each limit of a coding session is a setting.
- [x] T015 [US2] ARBORA-ACP-R001.11.1 The folder of a person is not a folder of the server.
- [x] T016 [US2] ARBORA-ACP-R001.11.2 Who may work in a client folder.
- [x] T017 [US2] ARBORA-ACP-R001.11.3 A folder run is a governed run.
- [x] T018 [US2] ARBORA-ACP-R001.11.4 One conversation has many turns.
- [x] T019 [US2] ARBORA-ACP-R001.11.5 A person finds only their own sessions.
- [x] T020 [US2] ARBORA-ACP-R001.11.6 One connection holds the client side of a session.
- [x] T021 [US2] ARBORA-ACP-R001.11.7 A yes for the session can be seen and withdrawn.
- [x] T022 [US2] ARBORA-ACP-R001.11.8 The run record tells each start and each effect.
- [x] T023 [US2] ARBORA-ACP-R001.11.9 The word of the client is content.
- [x] T024 [US2] ARBORA-ACP-R001.11.10 The running arbora serves the door.
- [x] T025 [US2] ARBORA-ACP-R001.11.11 A held call is asked for in the session.
- [x] T026 [US2] ARBORA-ACP-R001.11.12 What a folder run sends out is asked for first.
- [ ] T027 [US2] ARBORA-ACP-R001.11.13 The engine knows which process holds a session.
- [x] T028 [US2] ARBORA-ACP-R001.11.14 A yes for the session can cover the reads at one connector.
- [x] T029 [US2] ARBORA-ACP-R001.11.15 The history of a session names each step.
- [x] T030 [US2] ARBORA-ACP-R001.11.16 A planned end of arbora ends its folder runs first.
- [x] T031 [US2] ARBORA-ACP-R001.11.17 A turn may work longer than one sign-in lasts.
- [x] T032 [US2] ARBORA-ACP-R001.11.18 A turn works on without its connection.
- [x] T033 [US2] ARBORA-ACP-R001.10.5 A person sees each call inside of a program.
- [x] T034 [US2] ARBORA-ACP-R001.10.6 A card says in one line what was asked and how much came.
- [x] T035 [US2] ARBORA-ACP-R001.11.19 A conversation keeps its model.
