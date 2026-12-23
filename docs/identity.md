# Identity and authentication

For the current explicit credentialless local instance, follow
[the anonymous deployment runbook](deployment.md#explicit-local-anonymous-mode).
That path has a fixed anonymous principal, no bootstrap user or claim token,
and a separate anonymous graph store. It cannot be converted in place by the
identity-broker transition commands described below. Those commands describe
the separately released broker-managed account lifecycle.

> The identity broker, local users, and mode transitions are available from the identity-broker release. Check the installed release and [capability status](status.md) before following this runbook. Earlier releases use the external OIDC configuration described in [deployment](deployment.md).

People sign in through your identity provider, and arbora checks what the provider issued. Arbora keeps identity state in the engine. The durable mode is `none`, `local`, or `external`. `ARBORA_AUTH_MODE` seeds only a fresh store; a later environment edit does not change the stored mode. Use `arbora-identity transition` to change it. The engine still applies the same scopes and RBAC decisions in each mode.

## Before first boot

1. Generate the configuration for the chosen profile and run `setup-config doctor --profile <profile>`. A production profile must not use an automatically generated `GRAPH_SERVICE_AUTH_SECRET` or an exposed `none` mode.
2. Deliver the engine data-key reference, arbora service credential, issuer signer material, `ARBORA_IDENTITY_ISSUER` and `ARBORA_IDENTITY_TENANT` through the deployment's secret backend. Store references in configuration, not secret values. The arbora service credential must match the engine's copy.
3. Put a TLS endpoint in front of any non-loopback browser listener. Keep the `none` profile loopback-only. Do not use `ARBORA_AUTH_NONE_EXPOSE` to turn a demo into a production deployment.
4. Back up the engine store and test restore before changing a live identity mode. Record the running image digest as the rollback anchor.

The first administrator of a fresh store is created on the host that runs arbora, with a terminal: `arbora-identity claim --username <name>`. The web interface has no page for this step. The command makes itself a credential for this one run; do not grant `identity:admin` to the arbora service identity. The command also gives the identity broker its entry in the engine's directory; without that entry nobody can sign in through arbora. A second run answers `CLAIM_ALREADY_DONE`, unless the first one stopped before the broker's entry: then it adds that entry. If the identity broker was set up after the claim, run `arbora-identity register-broker` once. The start of arbora names this command in its log while the entry is missing.

The claimed administrator is an emergency account: it does not sign in through the web interface. This version has no documented way to set up local accounts for other people. Use an identity provider for them. The CLI prompts for passwords and second factors. Do not pass them on a command line or write them into a log.

### Prepare the sign-in with your provider

`arbora-identity setup` does the steps above and the ones for your provider in one run: it claims the store, registers the provider with its rules, gives the broker its entry, and turns the mode to `external`. It asks nothing and reads only the settings, also when they stand only in `config.json`. Run it on the host, or let the installation run it with `--wait <health address of arbora>`.

| Setting | Value |
|---------|-------|
| `AUTH_JWT_ISSUER`, `AUTH_JWT_JWKS_URI`, `AUTH_JWT_AUDIENCE` | the provider's issuer, its key address and the audience of its access tokens for arbora |
| `IDENTITY_BROKER_CLIENT_ID`, `IDENTITY_BROKER_CLIENT_SECRET_REF` | the client for the identity broker, and a reference to its secret |
| `ARBORA_ADMIN_CLAIM` | who administers, as the provider states it: `roles=<name>` or `groups=<name>` |
| `ARBORA_EDITOR_CLAIM` | who may change shared data; nobody when unset |
| `ARBORA_APPROVER_CLAIM` | who decides approvals; the administrators when unset |
| `ARBORA_REQUIRED_CLAIM` | who may enter at all, for example `groups=staff`; needed for a provider that signs in anybody |

The command checks arbora's two clients at the provider before it writes anything, and names what is missing. It may run again: it leaves alone what is as configured, and stops when a setting differs from the registered provider. `--accept-change` applies the difference.

A role that the provider keeps at a single client counts only for the clients that people sign in with here (`WEBUI_OIDC_CLIENT_ID` or `ARBORA_SIGN_IN_CLIENTS`). To read the roles of another client, name the place, for example `ARBORA_ROLES_CLAIMS=/resource_access/<client>/roles`; whoever manages that client then decides who administers arbora. Roles that you keep at the client of the API need this setting too; without it an administrator signs in with the rights of an ordinary person.

Run `arbora-identity rotate` once at a time. Two runs at the same moment can lose one of the two new keys.

## Harden a demo install

1. Run `setup-config doctor` and confirm the stored mode, bind address, issuer, tenant, secret delivery and policy status.
2. Claim the store with `arbora-identity claim`. Keep the password in the operator's secret store: the account is for emergencies on the host.
3. Rotate any auto-generated arbora service secret in both arbora and the engine, then restart the affected units together.
4. Configure an external IdP only after its issuer, redirect URI, trust roots and scope mappings are reviewed. Dry-run mapping rules on sample claims, especially rules that could grant `identity:admin` or an approver group.
5. A claimed store changes to `external` only when the claimed administrator is linked to an identity of the provider. Run the link migration dry-run and require **zero ownership changes**. Link with `arbora-identity link-claim`, then run `arbora-identity transition --to external`. The link does not open the web interface for this account; verify the browser path with an ordinary user of the provider.
6. Prove that a normal user and an administrator can sign in through the browser with the identity provider. Inspect `/auth/session` after each sign-in; a health request or a service-token call does not prove human login.
7. Export and verify the identity audit chain. Recheck sign-in, session revocation and engine authorization after the cutover.

Mode transitions rotate the local issuer signer and revoke sessions. Plan a maintenance window and a fresh administrator sign-in. A binary rollback cannot undo an identity-store transition; use the stored-mode CLI and an operator-tested recovery path. Never create a second identity store or copy a production reset token into a test environment.

## Native MCP client sign-in

Coding clients connect to the served `/mcp` endpoint with their own OAuth login (authorization code with PKCE). Arbora owns the OAuth client they sign in with. It declares the client and its client scopes, and it reconciles them in the identity provider at start and every five minutes. A client that a cleanup deletes is recreated without an operator.

This section needs a provider that has realms and an admin interface of the Keycloak kind. With another provider, leave `ARBORA_IDENTITY_CLIENT_CONTRACT` unset and create the client there yourself.

You start an agent, go on with your chat, and save your own settings and your own memory without a confirmation when you do it yourself: in the web interface, or in a program whose client `AUTH_PERSON_CLIENTS` names, for example a terminal program or an editor. Every other client gets a preview first, and so does every coding tool over MCP. What a started agent changes still needs its confirmation. Do not name the client of a coding tool or of an automation there: arbora could not tell it from you. At your provider, switch off password sign-in (direct access grants), the service account, the implicit flow and token exchange for the named clients and for the web client; otherwise a script can get a token in the client's name. Without sign-in, every program on your computer can read the local secret and start an agent without a preview.

What arbora declares:

- A public client (default id `arbora-native-mcp`) that allows the authorization-code flow only and requires PKCE `S256`. It has no secret, no implicit flow, no password grant and no service account.
- Loopback redirect URIs for the native clients: by default `http://localhost:33418/callback` and `http://127.0.0.1:19876/mcp/oauth/callback`.
- The default client scopes `mcp-fleet`, `roles`, `agent-services`, `offline_access`, `profile` and `email`. `offline_access` makes the refresh token an offline token, so a long session does not need a new login.
- The client scopes `mcp-fleet` and `agent-services`. `agent-services` carries an audience mapper for the configured audience, so issued tokens carry the audience that arbora verifies. `mcp-fleet` is shared with other clients, so arbora only makes sure it exists.

The deployment supplies configuration only, as one JSON object in `ARBORA_IDENTITY_CLIENT_CONTRACT`:

```json
{
  "admin_url": "https://idp.example",
  "realm": "<served realm>",
  "admin_realm": "master",
  "admin_client_id": "<scoped admin client>",
  "admin_client_secret_ref": "vault://<path>#client_secret",
  "native_client_id": "arbora-native-mcp",
  "native_redirect_uris": ["http://localhost:33418/callback"],
  "audience": "agent-services",
  "ca_bundle": "/path/to/ca.pem"
}
```

`admin_url`, `realm`, `admin_client_id` and `admin_client_secret_ref` are required. Without the other keys, `admin_realm` is `master`, `native_client_id` is `arbora-native-mcp`, `native_redirect_uris` holds the two loopback addresses named above, `audience` is empty and the system trust store checks the certificate. `admin_client_secret_ref` is a secret reference (`env://`, `vault://` or `secret://`), never a value. The admin client must be limited to managing clients and client scopes of the served realm. Arbora refuses a token that holds the realm role `admin` or `create-realm`, reporting `identity_admin_too_broad`.

Reconciliation only creates and updates the items arbora declares. It never deletes or changes any other client or scope, and it never removes a dynamically registered client. If the provider cannot be reconciled, arbora keeps serving: issued tokens stay valid, and native clients can still register dynamically. `/health/ready` then reports `"identity": {"status": "degraded", "reason": "identity_<code>"}` without changing `status`. It reports `"identity": {"status": "ready"}` once the contract matches. The codes are `admin_credential_missing`, `admin_refused`, `admin_too_broad`, `admin_unreachable`, `client_drift`, `client_missing` and `scope_missing`. A degraded reconciler retries with exponential backoff, capped at five minutes.

To run one pass on demand, for example from a deployment job, use:

```bash
arbora identity reconcile
```

It prints one JSON line with `state`, `code`, `items` and `changed`. It exits `0` when the contract has converged, `1` when it is degraded, and `2` when `ARBORA_IDENTITY_CLIENT_CONTRACT` is not set. Do not keep a separate provisioning script with its own copy of the client definition.

## External identity provider

People start at `/auth/oidc/login?provider=<provider id>` or, with SAML 2.0, at
`/auth/saml/login?provider=<provider id>`. Arbora accepts only the answer to a sign-in
that the same browser started in the last ten minutes. A SAML sign-in that starts at the
provider's own portal is refused. While the provider does not answer, arbora starts and
serves, and `/health/ready` reports the sign-in as unavailable.

`ARBORA_IDENTITY_SAML_PROVIDERS` is a JSON list with one entry for each SAML provider:

```json
[{
  "id": "corp",
  "entity_id": "https://arbora.example",
  "acs_url": "https://arbora.example/auth/saml/acs",
  "sso_url": "https://idp.example/saml/sso",
  "idp_certificate_ref": "vault://<path>#certificate"
}]
```

All five keys are required. `sso_url` is the provider's address for the HTTP-Redirect
binding. The provider must sign the assertion and post its answer to `acs_url`.

A provider that carries the tenant in a group name, a namespaced claim or a path claim
needs one setting: `ARBORA_TENANT_RULES`, a JSON list tried in order. Each rule has a
`kind` and a `value`.

| kind | value | tenant |
|------|-------|--------|
| `claim` | a claim name, or a JSON pointer such as `/https:~1~1idp.example~1ns/tenant` | the claim's value |
| `group_prefix` | a prefix such as `tenant:` | the first matching group, prefix removed |
| `group_regex` | a pattern with exactly one capture group | the capture of the first matching group |

```json
[{"kind":"group_prefix","value":"tenant:"},{"kind":"claim","value":"org"}]
```

Left unset, the tenant is read from `tenant_id`, `tenant`, `org_id`, `tid` or `org`, the
first present winning, and a caller with none has an empty tenant. A configured list is
strict. A tenant is 1 to 128 characters of `A-Z a-z 0-9 . _ : -`. Refusals are HTTP 403:

- `TENANT_UNRESOLVED`: no rule yielded a tenant.
- `TENANT_AMBIGUOUS`: two rules yielded different tenants.
- `TENANT_INVALID`: the value is outside the allowed characters or length.
- `TENANT_RULE_INVALID`: the configured list is not valid (unknown kind, bad pattern,
  not a JSON list). It is refused at start.

## Browser acceptance

A qualifying probe follows the IdP redirect, then requests `/auth/session` with the resulting browser cookie. It asserts the expected principal and server-resolved role. The external path starts at `/auth/oidc/login?provider=<provider id>`, follows the IdP authorization-code redirect, and verifies the callback sets `__Host-arbora_session`. A successful discovery document or Keycloak token endpoint is preparatory evidence only.

Use dedicated, non-production test users and keep their credentials in the deployment secret backend. Run the browser probe again against the production URL after rollout; a test namespace pass alone does not qualify production. Keep probe output free of cookies, tokens, credentials, and one-time codes.

For scopes, approver groups, service identities and mode-specific troubleshooting, see the deployment skill's `identity-and-access.md` reference. Browser UI role rendering never grants engine authority; the API and engine check the caller on every operation.
