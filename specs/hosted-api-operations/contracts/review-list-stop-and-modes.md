# Seam: review list, emergency stop and modes

Provider: arbora ARBORA-OPS-R918.3.1
Provider: arbora ARBORA-OPS-R918.3.2
Provider: arbora ARBORA-OPS-R918.61
Provider: arbora ARBORA-OPS-R918.62
Provider: arbora ARBORA-OPS-R918.63
Provider: arbora ARBORA-OPS-R918.64
Provider: arbora ARBORA-OPS-R918.65
Provider: arbora ARBORA-OPS-R918.68
Provider: arbora ARBORA-OPS-R918.70
Provider: arbora ARBORA-OPS-R918.71
Provider: arbora ARBORA-OPS-R022.2.24
Provider: arbora ARBORA-OPS-R022.2.30
Provider: arbora ARBORA-OPS-R022.2.31
Consumer: arbora-city CITY-CONTROL-R002.2
Consumer: overstory OVERSTORY-APPS-R058
Consumer: tuig TUIG-RUNTIME-R022

## Wire shape

- `reviews.list` `{ limit?: 1..100 = 50, cursor? }` -> `{ items: [item], elsewhere: [{ approval_id, reason, where, next_step? }], next_cursor? }`; `reviews.get` `{ approval_id }` -> `{ item }`; `reviews.count` `{}` -> `{ count, high }`.
- `item` is `{ approval_id, revision, agent, op, act, arguments, reason?, effect, money?, expires_at_ms, priority, gate_class, plan_digest, approvals, taken? }`. `approvals` is `{ given, needed, by: [name], mine }`; an item for two people shows `given: 1, needed: 2` after the first approval.
- `effect` is `write`, `destructive` or `money`. `money` is `{ payee, amount, currency }` with the amount as a decimal text. `priority` is `high` or `normal`. `taken` is `{ by, name, until_ms, mine }`.
- Without a sign-in an item with `money` stands only in `elsewhere`, with the reason `money_needs_a_signed_in_person` and the `next_step` to set up a sign-in. `approvals.decide` refuses it with `APPROVAL_REQUIRED` and the same reason, in every mode.
- `reviews.take` and `reviews.release` `{ approval_id, revision }` -> `{ item }`. `reviews.reviewers` `{ approval_id }` -> `{ people: [{ id, name }] }`. `reviews.hand_on` `{ approval_id, revision, to, note? }` -> `{ item }`.
- `approvals.decide` `{ approval_id, decision: "approved" | "denied", plan_digest, reason }` keeps its shape.
- `agents.autonomy.state` `{}` -> `{ person: stop, installation: stop, may_stop_installation, may_lift }`. `stop` is `{ state, revision, by?, via?, at_ms?, reason?, counts, age_ms }`. `state` is `free`, `raising`, `held` or `lifting`.
- `agents.autonomy.stop` `{ scope: "person" | "installation", reason? }` -> `{ stop }`. `agents.autonomy.held` `{ scope, limit?, cursor? }` -> `{ entries: [{ kind, id, agent, title, since_ms, can_restart }], next_cursor? }`. `agents.autonomy.lift` `{ scope, revision, restart: [{ kind, id }] }` -> `{ stop }`.
- `approvals.modes.get` `{}` -> `{ modes: [{ mode, level, first_sentence, runs_without_question, still_asks, who, bounds, spent_today?, ends_at_ms? }] }`. `mode` is `none`, `bypass`, `bypass-runs` or `bypass-danger`. `level` is `calm`, `notice` or `danger`.
- The record of an act that ran without a question carries `mode` with one of these names (`ARBORA-OPS-R918.70`).
- `GET /api/v1/reviews/events` is `text/event-stream`. Events: `review` `{ approval_id, state, revision, taken? }`, `stop` `{ scope, state, revision }`, `mode` `{ modes: [{ mode, level, first_sentence }] }` and `reset` `{}`. `Last-Event-ID` names the last event. Without an identity provider the local page session opens the stream for the one local person.

## Refusal codes

- `REVIEW_TAKEN`: another person holds the item; the detail names the holder and the end.
- `SELF_APPROVAL`, `ALREADY_DECIDED`, `PLAN_EXPIRED`, `PLAN_MISMATCH`, `NOT_FOUND`: as in `ARBORA-OPS-R918.3`.
- `ALREADY_APPROVED_BY_YOU`: the same person approves an item for two people again.
- `SCOPE_REQUIRED`: the right for the installation is missing. `POLICY_DENIED`: the caller is no person.
- `REVISION_CONFLICT`: the state changed; read it again.
- `AUTONOMY_STOPPED`: agents are stopped.
- `UNAUTHENTICATED`: the caller has neither a sign-in nor the local page session. `RATE_LIMITED`: too many streams.

## Authoritative types

The published schemas of the operations in arbora. The city and the web interface generate their types from them.

## Test vectors

The served tests of `ARBORA-OPS-R918.67` and `ARBORA-OPS-R022.2.33` record the answers that the consumers replay.
