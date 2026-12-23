# Run stall verdict for a supervising host

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `decision-engine/contracts/run-stall-verdict.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DECISION-ENGINE-R133.9
Provider: medulla MEDULLA-DECISION-ENGINE-R133.9.3
Provider: medulla MEDULLA-DECISION-ENGINE-R133.9.4
Consumer: arbora ARBORA-A2A-R027
Consumer: arbora ARBORA-A2A-R027.1
Consumer: arbora ARBORA-A2A-R027.2

## Wire shape

- `ARBORA-A2A-R027.1`: n/a: the sampler is in-process and sends nothing; its snapshot is the request fact set of R027.2. Wire change: no.
- `ARBORA-A2A-R027.2`: request: `Decide` with `question_kind` `run_stall` and the params `run_id`, `last_act_ms`, `last_commit_ms`, `consecutive_failed_calls`, `now_ms`, `suspend_gap_ms` as decimal text and `hold_active` as text `true` or `false`; answer: the advisory option with the verdict, cause, idle time and limits and three `Claim` premises. Wire change: no.

## Refusal codes

- `STALL_CLOCK_REGRESSED`: the engine saw `now_ms` earlier than `last_act_ms` or `last_commit_ms`; the supervisor records the refusal and takes no action.
- `PARAMETER_INVALID`: the engine saw a missing or malformed fact; the supervisor records the refusal and takes no action.

## Authoritative types

- `ARBORA-A2A-R027.1`: `RunLiveness` (frozen dataclass: `run_id: str`, `last_act_ms: int`, `last_commit_ms: int`, `consecutive_failed_calls: int`, `suspend_gap_ms: int`, `hold_active: bool`); `RunLivenessSampler.note_act(run_id, now_ms) -> None`, `note_commit(run_id, now_ms) -> None`, `note_call_result(run_id, ok: bool, now_ms) -> None`, `note_hold(run_id, active: bool) -> None`, `tick(now_ms) -> None`, `snapshot(run_id, now_ms) -> dict[str, int | str | bool]`, `drop(run_id) -> None`.
- `ARBORA-A2A-R027.2`: `RunStallSupervisor(sampler, decide, lifecycle, now_ms, interval_s=30)` with `tick() -> list[StallDecision]`; `StallDecision` (frozen dataclass: `run_id: str`, `outcome: Literal["stalled","healthy","abstain"]`, `cause: str`, `idle_ms: int`, `acted: bool`).

## Test vectors

- `tests/a2a/test_run_stall.py::test_snapshot_carries_the_seven_facts_and_resets_the_failed_call_counter`.
- `tests/a2a/test_run_stall.py::test_a_stalled_verdict_requests_one_stop_and_a_healthy_or_refused_answer_changes_nothing`.
- `tests/a2a/test_run_stall.py::test_each_active_run_is_asked_within_a_bounded_number_of_ticks`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
