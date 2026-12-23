# Seam: choice of model and reasoning

Provider: medulla MEDULLA-DECISION-ENGINE-R815.1
Consumer: arbora ARBORA-OPS-R878.1
Provider: medulla MEDULLA-DECISION-ENGINE-R039.4
Consumer: arbora ARBORA-OPS-R930.1
Provider: medulla MEDULLA-DECISION-ENGINE-R801.10
Consumer: arbora ARBORA-OPS-R930.3
Provider: medulla MEDULLA-DECISION-ENGINE-R158.8
Consumer: arbora ARBORA-OPS-R930.4
Provider: medulla MEDULLA-DECISION-ENGINE-R158.9
Consumer: arbora ARBORA-OPS-R930.5

## Wire shape

A wish is one of `off`, `least`, `most`, `free` or `{exact: <value>}`. The answer names the model, the value, the reason, the expected quality, cost and time, and whether the wish was changed. The question for a next attempt has the end of the last one and its grade; the answer names one knob or the end.

## Refusal codes

`REASONING_VALUE_UNKNOWN`, `REASONING_VALUE_FORBIDDEN` and `ATTEMPTS_EXHAUSTED` pass through unchanged.

## Authoritative types

The engine module `crates/medulla-decision-policy-types/src/decision/reasoning_choice.rs` (new) owns the types.

## Test vectors

`tests/api/test_reasoning_choice.py` (planned).
