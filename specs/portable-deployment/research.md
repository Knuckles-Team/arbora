# ARBORA-DEPLOY research

## The endpoint transition preview and the admin effect (ARBORA-DEPLOY-R604.4)

- Unknown: how `inventory.endpoints.transition` returns its own preview, and which effect class it carries.
- Finding: the invoke pipeline answers every plan-gated call with the generic plan reference before the handler runs, so a handler cannot add the current state, next state, violations and digest to that answer. The effect authority rule also requires the console confirmation for an `admin` effect, and the operator command has no console surface.
- Decision: the transition has effect `write` with `confirm=PLAN`. The preview is a read: `inventory.endpoints.check` given the host, service and event returns it, and its `inventory_digest` is a parameter of the transition, so the plan seals the digest the operator saw. The effect journal owns replay by idempotency key.
- Decision: a transition refuses `ROUTING_RULE_BROKEN` only for violations the file did not already carry, so a file with an older violation can still move unrelated entries.

## The sandbox child environment (ARBORA-DEPLOY-R019.5)

- Unknown: whether scrubbing only the demo flag keeps credentials out of a sandbox child.
- Finding: the child inherited the whole environment of the parent, so any credential, token or client secret set in the operator's shell reached a no-auth process.
- Decision: the child environment is an allow-list of declared names read through the settings accessor, plus the rendered profile, and nothing else. A deny-list by name pattern was rejected because it passes every credential whose name it does not anticipate. The rule is stated in R019.5, which already owns the isolation of the sandbox.
