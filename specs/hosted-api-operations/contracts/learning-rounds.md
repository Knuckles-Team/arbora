# Seam: a learning round

Provider: medulla MEDULLA-DECISION-ENGINE-R915
Provider: medulla MEDULLA-DECISION-ENGINE-R916
Provider: medulla MEDULLA-IDENTITY-R966
Provider: meristem MERISTEM-HARNESS-CYCLE-R001
Consumer: arbora ARBORA-OPS-R068.6

Arbora starts, pauses and stops a round and holds its budget. Meristem proposes and tries candidates. Medulla takes the learning inputs, checks the consent, keeps the judging tasks hidden and decides the promotion. Arbora judges nothing and promotes nothing itself.

## Wire shape

The round sends each learning input through `DecisionLog` op `learn`, with the ids of its sources and never with a claim of consent. It drives one tick of the harness cycle for each proposal. It asks `Decide` with kind `Promotion` for the candidate and the current version. The answer is a receipt with wins, losses, ties and the digests of the task set, the model, the sampling and the budget. The run record of the round keeps the receipt unchanged.

## Authoritative types

- The promotion receipt: medulla (`MEDULLA-DECISION-ENGINE-R915`).
- The judging mark of a task set: medulla (`MEDULLA-DECISION-ENGINE-R916`).
- The consent record: medulla (`MEDULLA-IDENTITY-R966`).
- The state and the budget of a round: arbora (`ARBORA-OPS-R068.6`).

## Test vectors

- A candidate that wins by luck only: `PROMOTION_NOT_PROVEN`; the round ends that proposal as refused and the current version stays.
- A learning input that is a near copy of a judging task: `JUDGING_TASK_IN_LEARNING`; the round leaves it out and names no judging task.
- A run of another person without consent: `LEARNING_CONSENT_REQUIRED`; nothing of it is learned.
- A round at its budget: it stops with `LEARNING_BUDGET_EXHAUSTED` and promotes nothing more.

## Refusal codes

- `PROMOTION_NOT_PROVEN`, `PROMOTION_REGRESSION`, `RECEIPT_KEY_MISMATCH`, `JUDGING_TASK_IN_LEARNING`, `JUDGING_SET_SPENT` and `LEARNING_CONSENT_REQUIRED` come from medulla and pass through unchanged.
- `LEARNING_BUDGET_EXHAUSTED` and `LEARNING_ALREADY_RUNNING` come from arbora.
