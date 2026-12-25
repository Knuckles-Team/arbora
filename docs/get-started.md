# Start Arbora

Arbora is the process the operator runs when clients need the Knuckles platform over MCP,
REST, A2A, or Overstory. The `tiny` profile provides the smallest complete
local composition and keeps its generated configuration in the standard XDG
location.

## Install the bundled runtime

Arbora supports Python 3.12 through 3.14. Install the runtime and the optional
WebUI host with `uv`:

```bash
uv tool install --compile-bytecode "arbora[overstory]"
```

## Create the local profile

```bash
setup-config generate --profile tiny
setup-config doctor --profile tiny
```

The generated profile uses secret references instead of plaintext credentials.
The doctor reports any authority that is unavailable before Arbora accepts
traffic.

## Connect a client

Clients that launch Arbora as a child process configure this launcher:

```bash
arbora --transport stdio
```

A terminal or desktop program in which you write messages yourself starts agents without a preview when `AUTH_PERSON_CLIENTS` names its client.

When Arbora hosts HTTP routes or Overstory, those surfaces use the same
composed services rather than starting another Arbora instance.

## Who administers

On your own machine without sign-in, you may do everything. With a sign-in provider, nobody
becomes administrator by signing in first. Name the people who administer before you run
`arbora-identity setup`, for example `ARBORA_ADMIN_CLAIM=groups=it`; everybody else who signs
in may use agents and keep their own data. [Choose your sign-in](identity.md) explains it.

## Two optional models

**Two models are optional.** With a planner model you can ask free questions;
without it, `ask` runs named operations only. With an embedding model Arbora finds
texts by meaning; without it, by words only. Set the embedding model before you add
content: texts from before must be added again.

These are settings of the engine. Set them in the environment Arbora starts in; in
a Compose start, in `local.env` beside the Compose file.

```bash
# Planner: the full chat-completions URL of an OpenAI-compatible service
MEDULLA_NL_ENDPOINT=https://models.example/v1/chat/completions
MEDULLA_NL_MODEL=your-planner-model
# Only where a key is needed: the NAME of the variable that holds it
MEDULLA_NL_API_KEY_ENV=PLANNER_API_KEY

# Embedding model; an answer of another width than DIMS is refused (default 384)
MEDULLA_EMBEDDING_URL=https://models.example/v1/embeddings
MEDULLA_EMBEDDING_MODEL=your-embedding-model
MEDULLA_EMBEDDING_DIMS=384
```

The chat model of Arbora's agents is a third, separate setting (`CHAT_MODELS`).

Continue with [Deployment and configuration](deployment.md) for authenticated
network serving, production profiles, diagnostics, and release canaries.
