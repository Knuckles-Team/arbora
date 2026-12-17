# ARBORA-FLEET — Research

## When a capability earns a dedicated tool (ARBORA-FLEET-R092.6)

- Unknown: whether the generic `op` plus `params` path is hard enough for a small model that some families need their own tool.
- Finding: the generic path has three places where a small model guesses: the op id, the nesting of `params`, and the preview then resubmit step. Rows `ARBORA-FLEET-R092.1` to `.5` remove each guess with a copyable example, a fix-naming refusal, ranked candidates and a stated resubmit call. A dedicated tool adds a surface that every client must load into a small context, so it has a standing cost.
- Decision: add a dedicated tool for a family only when its first-try pass rate stays below 0.80 on the reference profile in two consecutive recorded runs after the usability rows are delivered, and the dominant failure kind is not a capability that does not exist. The threshold is the knob `dedicated_tool_threshold`.
- Decision: the first-try gate threshold for a release is 0.90 on the reference profile; the gate row `PIPE-GATES-R107` owns it and its research entry gives the reasoning.

## R093.2 carries no exemption list

The first cut of the coverage check allowed a closed exemption file. A file of exemptions only
grows: each new family is the cheapest to exempt and the suite stops measuring it. Every
family now needs a task, and the refusal names the file and the shape to add, so covering a
new family is one data entry.

## R092.5 names the file that registers the tools

The row named a registration module that does not exist. The six intent tools are built by
`make_verb` and attached by `arbora/mcp_server/registration.py`, so the caller chain now names
that file. The descriptions are data in one module that `make_verb` reads.

## R101 external servers: authority follows proof

Findings behind the two server classes.

- A class never relaxes a check. A failed check never moves a server to another class. A connector with stale release evidence stays refused with its exact code and cannot be admitted as external (`SERVER_CLASS_CONFLICT`).
- A server's own tool annotations are claims. They are kept for display only. The approved effect decides, and it defaults to write.
- A write tool needs the person's approval for each call unless the operator listed it. Enforcing this in the effect pipeline alone leaves the direct paths open. Each direct path therefore refuses on its own, and one test fails if the list is ignored.
- Skills, prompts and instructions of an external server are text from an untrusted party. They are never composed into a system prompt or an always-on set. The digest covers the instructions, so a change returns the server to pending.
- A literal secret in the seed file is refused. Dropping it silently hid the cause. The row and the log now name the variable and the reference form, never the value.
- A stdio command of an external server runs with the rights of arbora's process. The closed environment limits what it inherits and nothing more. A sandbox row is planned.
- Medulla 3.3.5 has no `DeregisterServer` and no typed record for class, auth, host or command. The registry therefore uses a generic node with a tombstone.
