# Owner escalation message and answer seam

Seam between `ARBORA-MONITORING` and arbora's messaging. Owner rows: `ARBORA-MONITORING-R039` to `ARBORA-MONITORING-R042` in this repository and `ARBORA-MESSAGING-R008` and `ARBORA-MESSAGING-R007.1` in the messaging spec.

Provider: arbora ARBORA-MESSAGING-R008
Provider: arbora ARBORA-MESSAGING-R007.1
Consumer: arbora ARBORA-MONITORING-R039
Consumer: arbora ARBORA-MONITORING-R040
Consumer: arbora ARBORA-MONITORING-R042

## Wire shape

The escalation is one message with these parts, in order: `what` (the agent summary and the impact), `case` (the case id), `proposal` (the proposed action in one sentence), `effect` (the effect class and the blast radius: the named workload or host, and whether it is data-bearing), `yes` (what Yes does; absent for a step that needs the console, and the message then names the console), `no` (what No does: nothing runs, the case stays open and assigned to the owner, and the owner may reply with an alternative), `plan_ref` (the plan the answer binds to), `link` (the case in the console), `expires` (the end of the approval item) and `untriaged` (true when the deadline sent it). Without a prepared step `proposal`, `effect`, `yes` and `plan_ref` are absent and the message asks for a choice. Yes and No are answered in the console on the approval item of the plan (`ARBORA-MONITORING-R039`). For the answer in the chat (`ARBORA-MONITORING-R040`) the question ends 30 minutes after the send, and the reply options are two buttons Yes and No where the channel has them, each carrying the case id and plan reference, or a typed reply of `yes` or `no` that names the case id when more than one question is pending. The follow-up has `receipt`, `verification`, `undo` (the offered revert as a new question, or `cannot be undone`) and `case`.

The inbound answer arrives as an inbound messaging turn with a verified sender. Arbora maps it to exactly one pending plan or refuses.

## Refusal codes

- `ESCALATION_PLAN_MISSING`: a named plan that has no approval item.
- `ANSWER_SENDER_REFUSED`: the sender is not the linked chat identity of the owner role; audited.
- `ANSWER_AMBIGUOUS`: the reply maps to no plan or to more than one; arbora re-asks.
- `ANSWER_ALREADY_USED`: the approval of that plan is spent.
- `ANSWER_NEEDS_CONSOLE`: the step is not recoverable or always needs a single approval; the message names the console.
- `ANSWER_EXPIRED`: the question is older than 30 minutes; arbora asks again.

## Authoritative types

- The message and answer records in `arbora/monitoring/escalation.py` and `arbora/monitoring/answer.py` (planned). The approval record belongs to the governed action machine (`ARBORA-OPS-R945`); arbora keeps no second approval store.

## Test vectors

- `tests/monitoring/test_answer.py::test_wrong_sender_is_refused_and_audited`, `test_expired_question_is_refused_and_reasked`, `test_replayed_yes_is_refused`, `test_ambiguous_reply_is_refused_with_a_reask` and `test_no_runs_nothing_and_keeps_the_case_with_the_owner` (all planned).
