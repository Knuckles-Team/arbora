# Contract — recipient eligibility before a send

Provider: medulla MEDULLA-BUSINESS-OPS-R010.2
Provider: medulla MEDULLA-BUSINESS-OPS-R010.3
Provider: medulla MEDULLA-BUSINESS-OPS-R010.4
Consumer: arbora ARBORA-OPS-R200.1
Consumer: arbora ARBORA-OPS-R200.3
Consumer: arbora ARBORA-OPS-R200.5
Consumer: arbora ARBORA-OPS-R200.7

## Wire shape

Arbora runs `EVALUATE RULE <eligibility rule> ASOF <milliseconds>` for one recipient and one message, at the preview and at the dispatch. The result is `{verdict: eligible|blocked, reasons: [..], rule_digest, message_digest, recipient_digest, notice}`. A changed `rule_digest` turns sending off until a new review.

## Refusal codes

Every refusal of the rule counts as blocked. Arbora adds `OUTREACH_RULE_UNAVAILABLE` when no result arrives.

## Authoritative types

The closed reason enum of the engine module `send_eligibility.rs`.

## Test vectors

`tests/api/test_outreach_gate.py` (planned) uses the unit vectors of the engine rule.
