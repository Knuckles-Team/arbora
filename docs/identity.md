# Identity and authentication

## Choose your sign-in

Read this first when you install arbora. Pick one way.

| Way | For whom | What you need |
|-----|----------|---------------|
| [No sign-in](#no-sign-in) | One person who tries or develops arbora on their own computer. | Nothing else. |
| [Keycloak](#keycloak) | People who have accounts in your Keycloak. | A realm, two clients in it, a secrets store and an `https` address. |
| [Okta](#okta) | People who have accounts in your Okta organisation. | Two app integrations, an authorization server, a secrets store and an `https` address. |
| [Another OpenID Connect provider](#an-openid-connect-provider) | People who already sign in somewhere else, for example with [Microsoft Entra ID](#microsoft-entra-id) or [Auth0](#auth0). | Two clients at the provider, a secrets store and an `https` address. |

A provider works through standard OpenID Connect discovery. The names on this page are
examples, not a list of products that were tested.

### No sign-in

There is no password, so only this computer may connect.

```bash
export ARBORA_AUTH_MODE=none
arbora --transport streamable-http --host 127.0.0.1 --port 18765 --auth-type none
```

`arbora --transport stdio` serves a client that starts arbora itself. In this mode arbora
starts only with stdio or a literal loopback address, without a proxy. It does not start in
a container.

**How you see that it works:** the start writes
`UNSECURED local anonymous mode: no credentials, loopback access only` to the log, and a
client that connects sees the tools `find`, `ask`, `why`, `write`, `act` and `manage`.

**Accounts at other services:** `arbora open --connect <server>` connects your own account at
a server that asks for one. [The page about connectors](fleet.md#a-server-that-asks-for-a-persons-own-account)
says where the token lies.

**How you decide:** `arbora open` shows the page of the arbora that runs. There you confirm what
can not be undone. It needs the web interface: `pip install 'arbora[overstory]'`.

**Change later:** set `ARBORA_AUTH_MODE=external` and configure a provider as below. The
data of this mode lives in its own store and is not moved over.

### An OpenID Connect provider

**What the provider must be able to do.** It signs people in with OpenID Connect, and it gives
the web interface a **signed access token (JWT)** that names arbora as its audience. The roles
or groups that decide who administers are in that token. A provider that gives only opaque
access tokens, such as Google, can not be used directly: put Keycloak or a similar provider in
between and let that one ask Google. Sign-in with SAML is not offered.

Register **two clients** at your provider, each with a secret of its own:

1. **For people:** a web application with the authorization code flow. Its redirect address is
   `<WEBUI_ORIGIN>/auth/callback`. For the confirmation of approvals by a fresh sign-in, add
   `<WEBUI_ORIGIN>/auth/fresh/callback` to the same client. Where no web interface runs, that
   second address starts with `MCP_PUBLIC_BASE_URL` instead.
2. **For the identity broker:** a service client that signs in as itself. Its access token
   carries exactly the scope `identity:authenticate` and the audience of `AUTH_JWT_AUDIENCE`.
   In Keycloak, remove the client scopes `profile`, `email`, `roles` and `web-origins` from
   this client and keep `basic`: the others add rights to the token.

Two clients are needed because a person's client must never carry the broker's right.

Arbora also needs an identity of its own: set `KG_AUTH_TOKEN_REF` or `KG_IDENTITY_OAUTH2`. In
the second one, `client_secret` is a reference such as `vault://<path>#client_secret`, never
the secret itself. Then set:

| Setting | Value |
|---------|-------|
| `ENABLE_WEB_UI` | `true` |
| `WEBUI_ORIGIN` | the exact address that people open |
| `WEBUI_OIDC_CLIENT_ID`, `WEBUI_OIDC_CLIENT_SECRET` | the client for people and its secret |
| `AUTH_JWT_ISSUER`, `AUTH_JWT_JWKS_URI`, `AUTH_JWT_AUDIENCE` | the provider's issuer, its key address and the audience of its access tokens for arbora |
| `IDENTITY_BROKER_CLIENT_ID`, `IDENTITY_BROKER_CLIENT_SECRET_REF` | the client for the identity broker; a reference to the secret, never its value |
| `ARBORA_ADMIN_CLAIM` | who administers, as the provider states it, for example `roles=arbora-admin` or `groups=it` |
| `ARBORA_TENANT_RULES` | only when the provider states no tenant: `[{"kind":"everyone","value":"my-company","issuer":"<the issuer>"}]` |
| `ARBORA_PERSON_TOKEN_MINUTES` | only to change how long a person's access token may live: `90` minutes when unset, at most `120` |
| `ARBORA_SERVICE_TOKEN_MINUTES` | only when the provider can not give services a token of 5 minutes: how long it may live, at most `120` |
| `WEBUI_OIDC_SCOPE` | only when the provider needs a scope to name arbora as the audience; `openid profile email` when unset |

Leave `ARBORA_AUTH_MODE` and `WEBUI_AUTH_MODE` unset. Arbora makes its own keys at the first
start and keeps them.

For a first try with a provider on the same machine, plain `http` is accepted when the issuer
states the address itself, for example `http://127.0.0.1:8080/realms/demo`, not `localhost`.

The issuer must be written exactly as the provider states it at
`<issuer>/.well-known/openid-configuration`. The key address is the `jwks_uri` in the same
document.

Then prepare the store once. The command asks nothing and may run again:

```bash
arbora-identity setup
```

It asks the provider for a token of each service client and reads what is in it. It also asks
whether the provider knows the client for people and its redirect address. When something is
missing, it stops and names the setting at the provider.

**How you see that it works:** open the address, sign in, and send a message in the chat.
`/auth/session` in the same browser shows who is signed in.

**Who may enter, and what a person may do:** see
[Sign-in with your provider](#sign-in-with-your-provider).

The examples below follow the documentation of each provider. Names in the consoles change;
what counts is the content of the access token.

### Keycloak

1. In the admin console, select your realm. Open **Clients**, then **Create client**.
2. Leave **Client type** at OpenID Connect and enter a client ID.
3. Turn **Client authentication** on. Under **Valid redirect URIs**, enter
   `<WEBUI_ORIGIN>/auth/callback` and `<WEBUI_ORIGIN>/auth/fresh/callback`.
4. On the client's **Client scopes** tab, open its dedicated scope and add an **Audience**
   mapper with the value of `AUTH_JWT_AUDIENCE` and **Add to access token** on.
5. Take the client secret from the **Credentials** tab.

This is the client for people. Create the
[client for the identity broker](#an-openid-connect-provider) as a second one.

The issuer is `https://<your Keycloak>/realms/<realm>`. Realm roles are in the access token
already, so `ARBORA_ADMIN_CLAIM=roles=arbora-admin` works with a realm role of that name.
Access tokens live 5 minutes unless you changed **Access Token Lifespan** in the realm.

**Another provider behind Keycloak.** Keycloak then passes the sign-in on. When arbora asks for
a fresh sign-in, Keycloak passes that wish on as well (`prompt=login`), and the provider behind
has to follow it. Keycloak reports a fresh sign-in in both cases, so arbora can not see the
difference. Try it once: sign in, then confirm an approval. If you are not asked to type or
touch anything, that provider ignores the wish; do not let its people decide approvals until
it asks. Do not add `prompt` to **Forwarded query parameters** in Keycloak: it is then sent
twice, and nobody can sign in afresh. With a provider behind Keycloak, the confirmation is only
as good as the browser: a program that controls the person's browser could remove the wish on
its way. Without one, Keycloak itself asks again.

### Okta

Use an authorization server of your own or Okta's `default` one. The tokens of the Okta
organisation itself are not meant for other services.

1. In the Admin Console, open **Applications**, then **Create App Integration**. Choose
   **OIDC - OpenID Connect** and **Web Application**.
2. Under **Sign-in redirect URIs**, enter `<WEBUI_ORIGIN>/auth/callback` and
   `<WEBUI_ORIGIN>/auth/fresh/callback`.
3. Under **Assignments**, limit access to selected groups unless everybody in your
   organisation may enter.
4. Open **Security**, **API**, and your authorization server. **Audience** is
   `AUTH_JWT_AUDIENCE`. Add a claim `groups` to the **access token**.
5. In the server's access policy, allow both clients. The rule also sets the life of access
   tokens, which is one hour at first.

The issuer is `https://<your Okta domain>/oauth2/default` for the default server. Okta knows no
tenant, so name it yourself:

```bash
ARBORA_ADMIN_CLAIM=groups=it
ARBORA_TENANT_RULES='[{"kind":"everyone","value":"my-company","issuer":"https://<your Okta domain>/oauth2/default"}]'
```

### Microsoft Entra ID

1. Under **App registrations**, register an application for people, with the platform **Web**
   and the redirect addresses `<WEBUI_ORIGIN>/auth/callback` and
   `<WEBUI_ORIGIN>/auth/fresh/callback`.
2. Under **Expose an API**, set the application ID URI and add a scope, for example `access`.
   Without a scope of your own, Entra gives a token for Microsoft's services, which arbora
   refuses.
3. In the manifest, set the version of access tokens to `2`.
4. Under **App roles**, create `arbora-admin` and assign people or groups to it.
5. Under **Token configuration**, add the optional claim `auth_time` to the ID token. Without
   it, nobody can confirm an approval by a fresh sign-in.

The issuer is `https://login.microsoftonline.com/<directory id>/v2.0`, never the one for all
organisations. `AUTH_JWT_AUDIENCE` is the application (client) ID. Entra picks a life between
60 and 90 minutes for each access token, which arbora allows:

```bash
WEBUI_OIDC_SCOPE='openid profile email api://<application id>/access'
ARBORA_ADMIN_CLAIM=roles=arbora-admin
```

### Auth0

1. Under **Applications**, **APIs**, create an API. Its identifier is `AUTH_JWT_AUDIENCE`. Set
   **Token Expiration** to at most 5400 seconds; Auth0 begins with a whole day, which arbora
   refuses.
2. In the tenant settings, enter the same identifier as **Default Audience**. Without it, Auth0
   gives an opaque access token.
3. Create a **Regular Web Application** with the callback addresses
   `<WEBUI_ORIGIN>/auth/callback` and `<WEBUI_ORIGIN>/auth/fresh/callback`.
4. Add an Action to the login flow that puts the person's roles into the access token, under a
   name of your own such as `https://arbora.example/roles`.

The issuer is `https://<your Auth0 domain>/`, with the slash at the end.

```bash
ARBORA_ROLES_CLAIMS='/https:~1~1arbora.example~1roles'
ARBORA_ADMIN_CLAIM=roles=arbora-admin
ARBORA_TENANT_RULES='[{"kind":"everyone","value":"my-company","issuer":"https://<your Auth0 domain>/"}]'
```

### Who may name a secret

Arbora reads a secret with its own access, so it looks at who wrote the reference:

- Your configuration files and environment may name any secret.
- An administrator who registers a peer hub names a secret of their tenant:
  `openbao:<mount>/tenants/<tenant>/<path>#<field>`. Put the secret there first. A name outside this
  folder, or an environment variable, is refused with `SECRET_REFERENCE_REFUSED`.
- A person hands in the value itself, for example the token of the receiver of a notification.
  Arbora keeps it for this person alone and deletes it when the notification has ended.

Arbora signs what it sends to a memory webhook or to the receiver of a notification with a
random key that it makes itself. The answer to the registration shows the key once. When it is
lost, register again; the old key then ends.

To give a peer hub another secret, for example an environment variable, write the peer into
`~/.config/arbora/a2a_peers.yml` yourself, without `revisions`.

### Locking somebody out

Do it in both places:

1. At your provider, disable the account and end its sessions.
2. In arbora, an administrator runs the operation `identity.users.disable` with the
   person's `user_id`. `identity.users.list` shows it. On the host,
   `arbora-identity disable --person <user name>` does the same without a sign-in.

Signing in again does not bring them back. Do not unlink the person instead: their next sign-in
would create a new, active person. `identity.users.enable` undoes the step, or
`arbora-identity enable --person <user name>` on the host.

Disabling a person in arbora or through the directory sync acts at once. Disabling only at the
provider ends the browser session when the current access token runs out; a run that has
already started can go on until its time limit (4 hours by default). To stop somebody at once,
disable them in arbora.

## Running it in production

For the local instance without a sign-in, follow
[the anonymous deployment runbook](deployment.md#explicit-local-anonymous-mode).

`ARBORA_AUTH_MODE` is read at every start and accepts `external` (the default) or `none`;
`local` is refused. The engine keeps the directory of people and applies the same scopes and
RBAC decisions in each mode.

## Before first boot

1. Generate the configuration for the chosen profile and run `setup-config doctor --profile <profile>`. A production profile must not use an automatically generated `GRAPH_SERVICE_AUTH_SECRET` or an exposed `none` mode.
2. Deliver the engine data-key reference, arbora service credential, issuer signer material, `ARBORA_IDENTITY_ISSUER` and `ARBORA_IDENTITY_TENANT` through the deployment's secret backend. Store references in configuration, not secret values. The arbora service credential must match the engine's copy.
3. Put a TLS endpoint in front of any non-loopback browser listener. Keep the `none` profile loopback-only. Do not use `ARBORA_AUTH_NONE_EXPOSE` to turn a demo into a production deployment.
4. Back up the engine store and test restore before changing a live identity mode. Record the running image digest as the rollback anchor.

`arbora-identity setup` does everything a fresh store needs; see [Sign-in with your provider](#sign-in-with-your-provider). It makes itself a credential for this one run; do not grant `identity:admin` to the arbora service identity. If the identity broker was set up later, run `arbora-identity register-broker` once; the start of arbora names this command in its log while the broker's entry is missing.

A role that the provider keeps at a single client counts only for the clients that people sign in with here (`WEBUI_OIDC_CLIENT_ID` or `ARBORA_SIGN_IN_CLIENTS`). To read the roles of another client, name the place, for example `ARBORA_ROLES_CLAIMS=/resource_access/<client>/roles`; whoever manages that client then decides who administers arbora. Roles that you keep at the client of the API need this setting too; without it an administrator signs in with the rights of an ordinary person.

Run `arbora-identity rotate` once at a time. Two runs at the same moment can lose one of the two new keys.

## Harden a demo install

1. Run `setup-config doctor` and confirm the bind address, issuer, tenant, secret delivery and policy status.
2. Configure the identity provider and run `arbora-identity setup`. It also creates the first administrator, which is for emergencies on the host. This version offers no enrolment of a second factor for arbora's own accounts; demand one at the identity provider.
3. Rotate any auto-generated arbora service secret in both arbora and the engine, then restart the affected units together.
4. Configure an external IdP only after its issuer, redirect URI, trust roots and scope mappings are reviewed. Dry-run mapping rules on sample claims, especially rules that could grant `identity:admin` or an approver group.
5. For a store that already has local people, run the link migration dry-run and require **zero ownership changes** before `arbora-identity setup`. Verify the browser path with an ordinary user of the provider.
6. Prove that a normal user and an administrator can sign in through the browser with the identity provider. Inspect `/auth/session` after each sign-in; a health request or a service-token call does not prove human login.
7. Export and verify the identity audit chain. Recheck sign-in, session revocation and engine authorization after the cutover.

`arbora-identity setup` on a fresh store ends all sessions. A binary rollback cannot undo it, so use a tested backup. Never create a second identity store or copy a production token into a test environment.

## Native MCP client sign-in

Coding clients connect to the served `/mcp` endpoint with their own OAuth login (authorization code with PKCE). Arbora owns the OAuth client they sign in with. It declares the client and its client scopes, and it reconciles them in the identity provider at start and every five minutes. A client that a cleanup deletes is recreated without an operator.

This section needs a provider that has realms and an admin interface of the Keycloak kind. With another provider, leave `ARBORA_IDENTITY_CLIENT_CONTRACT` unset and create the client there yourself.

You start an agent, go on with your chat, and save your own settings and your own memory without a confirmation when you do it yourself: in the web interface, or in a program whose client `AUTH_PERSON_CLIENTS` names, for example a terminal program or an editor. Every other client gets a preview first, and so does every coding tool over MCP. What a started agent changes still needs its confirmation. Do not name the client of a coding tool or of an automation there: arbora could not tell it from you. An editor that lets a model start agents is a coding tool in this sense. At your provider, switch off password sign-in (direct access grants), the service account, the implicit flow and token exchange for the named clients and for the web client; otherwise a script can get a token in the client's name. Without sign-in, every program on your computer can read the local secret and start an agent without a preview.

What arbora declares:

- A public client (default id `arbora-native-mcp`) that allows the authorization-code flow only and requires PKCE `S256`. It has no secret, no implicit flow, no password grant and no service account.
- The public clients `arbora-terminal` for the terminal program and `arbora-desktop` for the desktop program, of the same kind, with the callback `http://127.0.0.1:33421/callback`. A person writes the messages there, so both count as named in `AUTH_PERSON_CLIENTS`. With a provider where you create the clients yourself, create them with these settings and name them in `AUTH_PERSON_CLIENTS`.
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

## Sign-in with your provider

Arbora works with any provider that follows OpenID Connect. One installation has one
provider. Configure it, then run one command on the host, for example in the installation
job:

```bash
arbora-identity setup
```

The command reads the settings below, prepares the engine's directory, and asks nothing.
Repeat it as often as you like: it changes nothing that is already as configured. When a
setting has changed, it names the difference and stops; `arbora-identity setup
--accept-change` applies it. Until the setup has run, arbora serves and says that people can
not sign in yet.

An installation starts it beside arbora, in the same container:

```bash
arbora-identity setup --wait http://127.0.0.1:8000/health &
exec arbora --transport streamable-http --host 0.0.0.0 --port 8000
```

With `--wait` the command waits until arbora answers, and repeats while the provider or the
engine is away. `sign_in_setup` in `/health/ready` shows `running`, `done` or `failed` with the
reason.

| Setting | Meaning | Default |
|---|---|---|
| `ARBORA_ADMIN_CLAIM` | who administers, for example `roles=arbora-admin` or `groups=it` | none; the setup asks for it |
| `ARBORA_EDITOR_CLAIM` | who may change shared data | nobody but administrators |
| `ARBORA_APPROVER_CLAIM` | who may decide approvals | the value of `ARBORA_ADMIN_CLAIM` |
| `ARBORA_REQUIRED_CLAIM` | the one role, group or claim that everybody must have to come in | none |
| `ARBORA_ROLES_CLAIMS` | where the provider states roles: claim names or JSON pointers, separated by commas | `roles`, `role`, `realm_access.roles`, `resource_access` |
| `ARBORA_GROUPS_CLAIMS` | where it states groups | `groups`, `group` |
| `ARBORA_SIGN_IN_CLIENTS` | the provider's clients whose sign-in may change a person's roles | the value of `WEBUI_OIDC_CLIENT_ID` |

**Who comes in.** Without `ARBORA_REQUIRED_CLAIM`, everybody whom the provider signs in comes
in and gets the role `person`, which may write their own data and start agents. If your
provider also signs in customers, guests or anybody who registers, set it. With a provider
that is known to sign in anybody, such as Google accounts, arbora does not start without it.
`/health/ready` says in one sentence who may enter.

**What each role may do.** Nobody gets more because a claim is missing.

| Role | May |
|---|---|
| `person` | read shared data; keep their own chats, memory and settings; start agents; use the tools of the connectors |
| `editor` | also change shared data |
| `administrator` | also manage the installation and its fleet |

Each tool of a connector keeps its own rule: one that may destroy something asks before it runs,
and a connector can name further rights that its callers need. The token does not have to name
`mcp:delegate` for this. A token that names other rights only is limited to those, so a call
through it is refused with `SCOPE_REQUIRED`.

A scope limits in every form in which providers write it: `kg:read`, `KG:READ`, `kg.read`,
`kg_read`, `api://arbora/kg:read` and `urn:arbora:kg:read` name the same right. Behind another
name, as in `api://other/kg:read`, it belongs to another program. Such a scope, and each with a
colon, a dot or a path that arbora does not know, such as `payments.read`, names no right and
still limits. The log then names the client and the scope. Scopes of the sign-in (`openid`, `profile`, `email`,
`offline_access`) and single words such as `access` limit nobody.

When people can sign in but every operation answers `SCOPE_REQUIRED`, look for this log line. Then
do one of two things at the provider. Take the named scope away from the client that signs people
in to arbora. Or, when the client must keep it, let the token name arbora's rights too, for
example `kg:read` and `kg:write`; the person then has these and no others. People sign in again
after the change.

The exact rights of a role follow from what the operations of the installed version declare.
Nobody gets a right to money or to other people's content through a role; those are given by
name.

Who may decide approvals is a separate group, `action-approvers`. `ARBORA_APPROVER_CLAIM` names
its members; set it when other people than the administrators should decide. A service or agent
login never becomes a person, whatever its token says.

A person is created at the first sign-in, with a name that the engine gives (`usr:...`). At
each sign-in in the browser the roles follow the provider: a role that the provider no longer
states is gone. Rights are read from the engine at each request, so a change there counts at
once. A token can narrow the rights of a request and never widens them.
Page names (`webui:admin`, `webui:maintainer`, `webui:reader`, `webui:user`) do not limit what a
client may do; to limit a client, name rights.

A token has to show who uses it: a person, by a claim such as `email` or by coming from the
client for people, or a service, whose subject is its own client. Any other token is refused
with `CALLER_UNCLEAR`. A client that you list for people must not be allowed to get tokens for
itself (client credentials); some providers give such a token no sign that it is no person's. The token of a client that is not listed for people narrows the rights
of a request, but the roles and groups in the answer are still the person's own.

**Where arbora looks for the facts.** The tenant, the roles and the groups are read from the
ID token, then from a signed access token of the same person and client, then from the
provider's userinfo endpoint. An earlier place wins. If the tenant is found in none of them,
the sign-in is refused with the name of the missing claim. For a provider that knows no
tenants, name it yourself; the rule counts for this one issuer only:

```json
[{"kind":"everyone","value":"my-company","issuer":"https://idp.example"}]
```

**Shut somebody out.** See [Locking somebody out](#locking-somebody-out).

An older token never brings back a role that a newer one took away. There is one limit: right
after a restart arbora compares the provider's clock with the engine's. If the provider's
clock runs ahead, a token that is still valid can bring a role back once, for that difference.

**How long a token may live.** A person's access token may live 90 minutes, at every door: web
page, API, MCP and A2A. When the provider gives longer ones, shorten them there or raise
`ARBORA_PERSON_TOKEN_MINUTES`, at most to `120`; a lower value makes arbora stricter.
Tokens for acting in a person's name stay at 5 minutes. A refused token names the setting, and
the log says the life that arbora measured.

A service's own token may live 5 minutes. Many providers give an hour, and some can not give
less: then set `ARBORA_SERVICE_TOKEN_MINUTES`, for example to `60`. `arbora-identity setup`
measures a real token of the provider and says what to set. The longer life has a price: arbora
does not ask about a service at each request, so a service that you disable at the provider
stays in until its token ends.

For people, a long life does not delay a change in arbora: rights and the state of the person
are read again at each request. Somebody whom you disable only at the provider stays in until
the token ends or the directory sync has run; `arbora-identity disable` counts at once.

**Use of models.** Everybody who may sign in can start agents, and agents use model time. The
limits of time and steps apply to each run; there is no limit for each person.

**Sign out.** Signing out in the browser ends that session on the server, so a copy of its
cookie is worth nothing. It also ends every access token that the person got before. Other
devices and tools fetch new ones by themselves. Agents that the person started go on; cancel a
run to stop it.

**Runs of agents.** A sign-in starts a run, and the run does not need it afterwards. It goes on
when the access token ends or when the person signs out on a device. Before each step arbora asks
again what the person may do. When you disable the person, take a right away or, as an administrator, end
all of the person's sessions, the next step is refused and the run ends with that reason. An approval always needs a
person who is signed in at that moment. A run ends after `ARBORA_RUN_MAX_LIFETIME_SECONDS`, four
hours unless you change it. A run that waits for its person then goes on waiting, and its next
step is refused.

Earlier tokens end as well when a person is locked out or loses a role, and such a token then
never brings the role back. Take the role away at the provider too: a token from after the change brings it back
when the provider still states it. Who signs in during the first 30 seconds after losing a role
has none of the provider's roles until the next sign-in. An access token of another device that is less than 30 seconds old at the sign-out
can still work until it ends.

**Confirm a change of the installation.** Arbora asks the person again before it changes what
concerns the whole installation, for example a setting, a role, a backup or the removal of a
server. The web interface shows what will happen. The person then signs in once more at the
provider and comes back to the same page. This sign-in counts for this one request, in this
browser, for five minutes and once. No program and no agent can confirm, also not with the
token of an administrator.

The provider must send the claim `auth_time` in the ID token; most do when a client asks for
a new sign-in. Without it arbora refuses and names the reason. Then use the commands of
`arbora-identity` on the host for what they offer. Register `<WEBUI_ORIGIN>/auth/fresh/callback`
at the provider as a second address to come back to. The provider decides how the person signs
in, for example with a password and a code. Arbora records the method that the provider names.
`ARBORA_CONFIRM_ACR` (one of these values) and `ARBORA_CONFIRM_AMR` (all of these values), each
separated by spaces, demand a certain method for every confirmation. When you are the only
approver, one of them must be set before you can approve a payment that you or your agent
asked for: name what your provider says after a second factor. The request must also show
every value of the payment.

An installation without sign-in asks for the confirmation on its own page on the same machine.
The secret of the installation is not enough.

Without sign-in you confirm what you ask for yourself, and nobody else has to approve it. Ask on
the page, with a command, or from a program that holds the local secret: the first answer is the
preview, and sending the same request with its plan carries it out once.

What can not be undone needs your own click on the page, whoever asks for it. An assistant that
you connect with the local secret looks like you, so its word is not enough. Arbora then answers
that the call waits and gives you the command that shows it, for example
`arbora open --port 41873 --approval action_approval:…`. Run it yourself, decide there, and
let the assistant send the same call with the same plan again. A changed call asks anew. What an agent run asks for
waits on the page as well. Payments keep their own rules.

The page needs a code that only `arbora open` makes, never the local secret. A program that can
run commands or write files under your own account can get past this; arbora can not prevent it.
After an hour without use, and after twelve hours in any case, you open the page again. What the
page reads by itself to stay current is no use. The command opens the browser and prints no
address, so the code does not get into the record of an assistant. `--print` prints it all the
same, for a computer without a browser; whoever reads it can decide as you.

Each arbora has its own page, also one that an assistant starts over stdio, and only this page
decides about its calls. The page is on this computer only. Without `ENABLE_WEB_UI=true` it shows
nothing but decisions. `arbora open` finds the arbora that runs; where several run it lists them
and you name one with `--port`. The page comes with the web interface:
`pip install 'arbora[overstory]'`. Without it arbora runs, but nobody can confirm what can not be
undone, and the answer says so.

**The directory sync** (`ARBORA_LDAP_HOST`) follows the groups of an LDAP directory.
`ARBORA_LDAP_GROUP_ROLES` says which group gives which roles. Who is in no such group any more
loses the roles that the setting names, administrator included, and keeps every other role. One
run takes something from at most `ARBORA_LDAP_MAX_DEPROVISION_FRACTION` of the people in the
directory (0.2 by default; a small directory needs more), together with those whom it disables.
A run that would take more changes nothing, and neither does one whose answer is empty, cut
off or names no mapped group for anybody. The last administrator keeps every
mapped role, also one that does not administer; the log says
so at each run until somebody else administers. A person who is missing from the directory
altogether keeps their roles, because the entry can also be hidden by a filter or a lost right
of the reading account: the log names these people and the report counts them as `missing`;
disable the ones who left. The sync never changes the emergency account. A role that you take out of the setting is no longer the directory's, so
take it away in arbora.

The sync finds a person by the user name. It leaves an account alone that somebody got by signing
in at the provider, and its log says so, because at some providers people can choose or change
their own user name. Whoever takes the name of an administrator there would otherwise get that
person's roles. Set `ARBORA_LDAP_SAME_NAMES_AS_PROVIDER=true` only if both hold: the provider's
user names are those of the directory, and people cannot edit them. It is off by default.
The sync makes no accounts. The first sign-in does, and the next run then gives the roles.

**End all sessions of a person.** Run `arbora-identity end-sessions --person <user name>`
on the host, or use the page of the person in the web interface, where an administrator
confirms it.
Everything from a sign-in before that moment is refused, also a token that a program renewed
since. The person's running agents end too, before their next step: a model request, a tool
call or any other effect. Such a run ends as failed and names this reason; what it did before
stays done. A run counts from the moment arbora accepted it, also when it waited or goes on
after a restart. Who signs in during the first 30 seconds afterwards is refused once and has to
sign in again. Arbora sees the time of the sign-in only in the claim `auth_time`. Without it a program
can fetch new tokens, which count as a new sign-in, until its session at the provider ends, so end that session there too. To
lock somebody out, use `arbora-identity disable`: it refuses every token of the person, new
ones as well. After `enable` the person can sign in again, at the earliest 30 seconds after the
lock-out.

A token for acting in the person's name, which arbora makes for a connector or another
server, is not taken back. It lives at most 5 minutes, and arbora makes no new one.

The operation `identity.sessions.revoke` ends one recorded session of a client. It stops the
runs that its person has at that moment. They can start new ones after they sign in again, at
the earliest 30 seconds later.

**Who signs which token.** The provider and arbora sign different tokens with different keys.
Arbora refuses a token with one's name and the other's key.

| Token | Signed by | Checked by, with which key | Issuer | Audience | Life |
|---|---|---|---|---|---|
| access token of a person | the provider | arbora, with the provider's keys at `AUTH_JWT_JWKS_URI` | `AUTH_JWT_ISSUER` | `AUTH_JWT_AUDIENCE` | 90 minutes, or `ARBORA_PERSON_TOKEN_MINUTES` |
| access token of another service or an agent that calls arbora | the provider | the same | the same | the same | 5 minutes, or `ARBORA_SERVICE_TOKEN_MINUTES` |
| ID token of a sign-in | the provider | the web interface, and arbora at a fresh sign-in, with the same keys | the same | `WEBUI_OIDC_CLIENT_ID` | used once, at the sign-in |
| token for a person's call to a connector | arbora, with the key that `setup` makes | the connector, with arbora's published key | `ARBORA_IDENTITY_ISSUER`; `urn:arbora:issuer` when unset | the connector (its client ID or name) | at most 5 minutes |
| token for a call to another MCP server | this arbora process, with a key it makes at each start | that server | `arbora` | that server | at most 1 minute |

A token without an issuer or an audience is refused, and arbora does not start when
`AUTH_JWT_ISSUER` or `AUTH_JWT_AUDIENCE` is missing beside a provider.

**Arbora's own keys.** The first start makes them, readable by arbora only, on its data volume
or in the secret store when one is configured. All instances use the same ones, and a restart
keeps them. The key of the sign-in cookie is also in the environment of the arbora process, so
a program that arbora starts with its whole environment can read it. If one is lost or unreadable, arbora says so and makes no new one by itself.
`arbora-identity rotate` makes a new signing key. The old one signs nothing from that moment;
tokens that it signed are accepted for 10 more minutes, then it is removed. When somebody else
may have a key, use `arbora-identity rotate --stolen` and restart arbora: nothing made with the
old keys is accepted any more, and everybody signs in again.

**Change of provider.** Arbora does not start when its settings name another provider than the
one the store was set up with, because equal names at two providers are different people.
`arbora-identity setup --accept-change` confirms the change. Everybody then starts as a new
person; earlier data stays with the earlier people and is not deleted.

**Emergency.** The first administrator that `setup` creates can not sign in with a browser or a
token. If nobody can administer any more, correct the settings and run the commands of
`arbora-identity` on the host. They need no password. With a provider, arbora offers no sign-in
with a password. This version can not set up local accounts for other people.

## External identity provider

People open the address in `WEBUI_ORIGIN` and are sent to the provider. Arbora accepts only the
answer to a sign-in that the same browser started. While the provider does not answer, arbora
starts and serves, and `/health/ready` reports the sign-in as unavailable.

A provider that carries the tenant in a group name, a namespaced claim or a path claim
needs one setting: `ARBORA_TENANT_RULES`, a JSON list tried in order. Each rule has a
`kind` and a `value`.

| kind | value | tenant |
|------|-------|--------|
| `claim` | a claim name, or a JSON pointer such as `/https:~1~1idp.example~1ns/tenant` | the claim's value |
| `group_prefix` | a prefix such as `tenant:` | the first matching group, prefix removed |
| `group_regex` | a pattern with exactly one capture group | the capture of the first matching group |
| `everyone` | the tenant, with the provider's `issuer` beside it | that tenant for everybody of this issuer |

```json
[{"kind":"group_prefix","value":"tenant:"},{"kind":"claim","value":"org"}]
```

Left unset, the tenant is read from `tenant_id`, `tenant`, `org_id`, `tid` or `org`, the
first present winning, and a caller with none has an empty tenant. A configured list is
strict. A tenant is 1 to 128 characters of `A-Z a-z 0-9 . _ : -`. Refusals are HTTP 403:

- `TENANT_UNRESOLVED`: no rule yielded a tenant.
- `TENANT_AMBIGUOUS`: two rules yielded different tenants.
- `TENANT_INVALID`: the value is outside the allowed characters or length.
- `TENANT_DENIED`: the token names another tenant than this installation serves.
- `TENANT_RULE_INVALID`: the configured list is not valid (unknown kind, bad pattern,
  not a JSON list). It is refused at start.

## People from a directory over SCIM

Your directory can create, disable and remove people in arbora over SCIM 2.0. Arbora serves
this only when `SECRETS_VAULT_URL` is set and the secret store holds the entry
`arbora/identity/scim-credentials`: one JSON object from the id of a sign-in provider to
the token of its directory, for example `{"primary-oidc": "<token>"}`. The id is the one of
`AUTH_IDP_ID` (`primary-oidc` unless you set it). The address for that directory is then `https://<arbora>/scim/v2/primary-oidc`.
A directory under another name creates nobody: arbora answers with 403
`SCIM_PROVIDER_UNKNOWN`.

These calls work, and no others:

| Call | What it does |
|---|---|
| `GET /Users` with `startIndex` and `count` | Lists the people of this directory, 100 for each page at most |
| `GET /Users?filter=userName eq "..."` or `externalId eq "..."` | Finds one person |
| `GET /Users/{id}` | Reads one person |
| `POST /Users` | Creates a person, or finds the account of somebody who signed in before |
| `PUT /Users/{id}` | Changes `userName` and `active` |
| `PATCH /Users/{id}` | Changes `active` |
| `DELETE /Users/{id}` | Takes the person out and keeps what they own |

- Send `externalId`, and send in it exactly what your sign-in provider states as `sub`. This is how arbora knows whose sessions to end. Without it arbora refuses to create the person, and with another value the person who signs in is somebody else.
- Whoever is disabled or removed loses the sessions and tokens at once.
- Whom you disabled in arbora stays disabled. The directory can send `active: true`; it then reads `active: false`. Enable the person in arbora. When both disabled a person, both have to enable them, in any order. `users.enable` tells you when the directory still keeps the person out. If you removed that directory for good, it can never do so: run `identity.users.enable` with `directory_too` set to true, or `arbora-identity enable --person <user name> --directory-too` on the host. The audit names who did it. Do not use this for a directory that still runs.
- A removal for good is final. `identity.users.enable` then refuses with `USER_REMOVED`.
- When arbora can not write down that the directory disabled a person, it answers 503 and the person keeps the access until the directory sends the call again. `ops.doctor` lists these people by id under `directory_removals`, until arbora restarts.
- When you disable a person in arbora and the record of that can not be written, arbora puts the person out at once and tries for 12 seconds to write it. `ACCOUNT_CHANGE_UNRECORDED` then says that a change under way can still undo it, or that the engine refused and the person can still be put out later: look at the account and send the same call again. `ops.doctor` lists by id under `active_beside_a_mark` who is active although they were disabled. Disable or enable such a person once more.
- When an administrator takes the link of a person away, the directory does not get the account back. It is answered with 409.
- A directory sees and changes only the people that it named itself and that sign in at its provider. For all others it gets the answer for an unknown person. The emergency account and services are always among the others.
- Arbora keeps `userName`, `externalId` and `active`. The answer shows what is kept; other fields that you send are not there. `userName` is the name for your directory and does not rename the account in arbora.
- Arbora keeps no groups of a directory: `GET /Groups` answers with an empty list, and to create one is answered with 501. Switch the provisioning of groups off. Another filter is answered with 400 `invalidFilter`, and every other call, for example a bulk call or the schema discovery, with 501.
- A PATCH that changes another field than `active` is answered with 400. In a directory that sends single fields, send only `userName`, `externalId` and `active`, and only when a person is created. A PATCH that also disables the person disables them all the same.
- After 503 send the same call again: it was not finished. A creation that stopped halfway is then completed, with the same account.

## Work without approvals for a while

By default a person approves each critical operation. A person can let arbora approve in
their place. That has two parts. First, root of the host allows it, for named people:

```bash
sudo arbora-identity bypass allow --tenant <tenant> --person <directory id> --client <client> \
  --longest 8h --for 30d
sudo arbora-identity bypass forbid
arbora-identity bypass status
```

`--person` and `--client` can be given more than once. A client is one of your identity
provider through which a person works. `--longest` bounds one switching on, and `--for` says
how long the permission lasts. Both take hours (`8h`) or days (`3d`), at most `30d`.

Then the person switches it on for themselves, and only at arbora's page `/console/bypass`,
after signing in there again. It holds for one session or for all of their sessions, and it
ends at its time. No operation, message, agent or program can switch it on. Everybody who has
it on can see it and end it from any client with `approvals.bypass.off`. That holds from the
next call. `bypass forbid` ends it for everybody at once.

**While it is on, most critical actions do not stop.** Arbora deletes and releases when you or
an agent in your session ask for it. A page, a mail or a tool result that an agent reads can
then lead to such an action. A command can do everything your account can, also read
passwords, send data and extend this mode. Use it for a limited time.

- In a coding session it covers each file and command in the folder that you opened, also a
  file with secrets. The bounds of the folder stay. Your client asks once in each window
  whether it takes steps that no person confirmed.
- It covers reads at outside systems and addresses that an agent chose. One combination goes
  on asking: after a file with secrets was read in the session, a call that leaves for the open
  web or an outside system waits for you. That does not stop a command, which can do both.
- It never covers rights, people, passwords and the settings of arbora.
- It covers a change that an agent proposes on arbora's own open page. The page shows that the
  mode answered and nobody clicked. The first connection of the page still needs a sign-in.
- No website is covered: agents do not act on foreign sites with it.
- In a chat of a linked account, `bypass` shows the mode and `bypass off` ends it. `bypass on`
  only answers with the address of the page.
- Without sign-in there is one person. The host names them with
  `--tenant local --person anonymous --client local`, and a click at the local page of arbora
  switches it on.
- It covers what you ask for over the named clients, also through agents in your own session.
  A request that somebody else passes on, a service, a run that arbora took up again and a
  step of a process wait for an approval as before. So does what waited before you switched it on.
- It never covers a payment or an order. A connector tool waits for you as before when its
  server is an external one, when it does not say whether it destroys, when the accepted
  package of the connector does not name it, or when its arguments
  decide whether it posts a payment. Arbora knows the payment tools of the known connectors by
  name, and others from what the connector declares. A tool also waits for you when its name is
  about buying, credits, a subscription, a renewal, a bill or a spending limit. So does a tool
  that does whatever its arguments say: a raw request, a query language, a shell, a browser.
- A tool that destroys is covered only when the accepted package of its connector says what its
  calls lead to, and money is not among it. A connector that says nothing about it asks you each
  time. Another writing tool that moves money and says so nowhere, not even in its name, is not
  recognised: before you switch it on, use only connectors that you trust.
- When a call brought no certain answer, you decide the next call of the same tool, also after a
  restart of arbora. Look at the target first: the change may be there already. After you
  approved one call and it was answered, the tool is covered again.
- It takes the place of one approval. Your rights, the console step, the operations that only
  a person may do on the approval page, a rule for two people, every approval rule that an
  operator stored (a request says `above_every_bypass`), a rule that can not be read,
  and a server set to `all` in `FLEET_ALWAYS_ASK` stay as they are.
- An operator sets such a rule on their own page with `approvals.rules.set`, and takes it back
  with `approvals.rules.remove`, which waits for the approver of that rule. Arbora's own rule
  counts again at once. `approvals.rules.list` shows each rule with who set it and when.
- `approvals.bypass.get` says whether it is on, for which session, until when and what it
  covers. Other people see only that somebody has it on.
- Arbora records each execution before it happens. You see them in `approvals.list`, and you
  get a message once a day while it is on. Without that record nothing runs.
- What the host allows is the file `/etc/arbora/bypass/bypass.json`. It belongs to root, and arbora sees
  the folder read-only. A file that arbora could write itself counts as off. In a container,
  mount the folder, not the file, read-only. The chart does it with `approvalBypass.enabled`;
  run the command on the node of that pod.
- **It is only as safe as root of that host.** Where `sudo` asks for no password, or an
  account can start privileged containers, every program of that account can allow the mode
  or prolong it, an agent too. So can an agent with a connector tool that runs commands
  as root on this host. The command warns about `sudo` without a password and goes on.
- Rootless containers are not supported: their root is an ordinary account of the host, so the
  file would not be safe from that account.

## Browser acceptance

A qualifying probe follows the IdP redirect, then requests `/auth/session` with the resulting browser cookie. It asserts the expected principal and server-resolved role. The path starts at `/auth/login` and follows the redirects of the provider back to `/auth/callback`. A successful discovery document or Keycloak token endpoint is preparatory evidence only.

Use dedicated, non-production test users and keep their credentials in the deployment secret backend. Run the browser probe again against the production URL after rollout; a test namespace pass alone does not qualify production. Keep probe output free of cookies, tokens, credentials, and one-time codes.

For scopes, approver groups, service identities and mode-specific troubleshooting, see the deployment skill's `identity-and-access.md` reference. Browser UI role rendering never grants engine authority; the API and engine check the caller on every operation.
