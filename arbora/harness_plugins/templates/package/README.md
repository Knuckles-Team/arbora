# {package}

The arbora plugin for {harness}: one door to the ecosystem's operations, skills and
agents, plus a workstream that a session hands to the next one, in any harness.

## Connect to a deployed door (the primary mode)

The plugin connects to a deployed arbora door over streamable HTTP. It reads the door's
base URL from the setting `ARBORA_DOOR_URL` in the environment that starts {harness}:

```bash
export ARBORA_DOOR_URL=https://door.example.com
```

The door entry is `$ARBORA_DOOR_URL/mcp`. On first use, {harness} signs you in through the
door's identity provider with the native client `arbora-native-mcp`; no token is stored in
this package. With `ARBORA_DOOR_URL` unset, the plugin registers no door.

{install}

## Run a local door over stdio

This package does not start a local door. A local door is a bundle written by an installed
arbora (`pip install arbora`) with no endpoint:

```bash
arbora plugin login --harness {harness}
arbora plugin install --harness {harness}
```

The local door is the `arbora --transport stdio` console script. It starts the packaged
local engine and needs every setting below in its environment or in the arbora
configuration directory. With one missing, the local engine refuses to start and its log
names the setting.

| Setting | What it is |
|---------|------------|
| `GRAPH_SERVICE_AUTH_SECRET` | The shared secret between arbora and the local engine (at least 32 characters). |
| `MEDULLA_AUDIENCE` | The audience the engine verifies on each request. |
| `MEDULLA_TENANT` | The tenant the engine serves. |
| `MEDULLA_POLICY_VERSION` | The policy version the engine admits; `KG_POLICY_VERSION` names the same value for arbora. |
| `MEDULLA_SIGNER_KEYS_JSON` | The signer key of the arbora process principal, as a JSON object keyed by that principal. |
| `MEDULLA_REQUIRE_OIDC` | `false` for an engine with no identity provider of its own; otherwise set the engine's OIDC issuer, audience and JWKS URL. |
| `KG_AUTH_TOKEN_REF` | Where arbora reads its process token. |
| `AUTH_JWT_JWKS_URI`, `AUTH_JWT_ISSUER`, `AUTH_JWT_AUDIENCE` | The identity provider that signs the access token of `arbora plugin login`. |

On a fresh store, the operator also admits the arbora process principal as the engine's
system identity and provisions arbora's semantic content once, before the first serve
(`arbora-production-ops provision-semantic-content`). The stdio door then runs as the
principal you signed in as, with that principal's roles; with no sign-in it refuses with
`AUTH_REQUIRED`.
