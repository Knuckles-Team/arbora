# Kubernetes and Helm

One postcondition contract across a managed cluster, an existing cluster or a
new one. Distribution-specific steps are adapters, not workflow semantics.

## Authority modes

### Existing namespace (`namespace-only`)

- Use the supplied namespace and service account.
- Create only namespaced resources allowed by RBAC.
- Do not install CRDs, ClusterRoles, admission controllers, CNI, CSI, ingress
  controllers, cluster issuers or cluster-wide operators.
- Preflight those capabilities and emit a precise administrator requirement
  when one is missing (e.g. "an ExternalSecret store named X", "ingress class
  Y", "Kubernetes 1.29+ for native sidecars").

### Existing cluster with platform authority (`existing-cluster`)

- Create a dedicated namespace and service accounts.
- Install shared operators only when selected and absent or incompatible.
- Keep application workloads namespaced and least-privileged.

### New cluster (`provision-cluster`, `provision-multi-node`)

Select an approved managed service, Cluster API provider, kubeadm, RKE2, k3s,
Talos or equivalent. Pin versions. Inventory nodes; choose non-overlapping pod
and service CIDRs, CNI (with NetworkPolicy), CSI, control-plane endpoint,
ingress, load balancing, registry trust and failure domains. A multi-node
production control plane uses an odd number of voters across failure domains.
Record node CPU baselines: images compiled for a newer instruction set crash on
older nodes, so label nodes and constrain placement accordingly.

After bootstrap, run the same existing-cluster preflight. Provider installation
does not prove substrate readiness.

## The chart

The chart is at `deploy/helm/arbora` in the arbora source tree (use the tree
at the release being deployed). Render before apply:

```bash
helm lint <chart> --strict --values <operator-values>
helm template <release> <chart> --namespace <namespace> \
  --values <operator-values> > <rendered>
kubectl apply --dry-run=server --namespace <namespace> -f <rendered>
```

Use `--create-namespace` only when the contract grants namespace creation.

### Values that matter

| Value | Meaning |
|---|---|
| `topology` | `unified-in-process` (default, one pod, one writer) or `out-of-process-shared` (engine StatefulSet + arbora replicas behind an HPA) |
| `engine.placement` | unified only: `sidecar` (default; native sidecar container, Unix socket on a shared `emptyDir`) or `child` (arbora supervises the engine in its own container) |
| `engine.image` | empty = reuse the arbora unified image; set it for the shared StatefulSet |
| `engine.tcp.enabled`, `engine.tls.secretName` | expose the engine's TLS listener to in-cluster connectors; required TLS for any non-loopback listener |
| `engine.tls.authorityKey` | `out-of-process-shared`: the key of `engine.tls.secretName` with the certificate authority that arbora trusts (default `ca.crt`; empty uses the public authorities). The certificate must name `<release name>-arbora-engine`, with `fullnameOverride` `<that name>-engine` |
| `identity.mode` | forward configuration only — arbora does not read it yet (see identity-and-access.md's "Not available yet"); the chart still refuses to render `none` without `identity.noneExposeAck` set to the exact acknowledgement |
| `identity.issuer`, `identity.tenant` | forward configuration for the same not-yet-served identity mode |
| `identityBroker.*` | the client that arbora signs people in with: `clientId`, `clientSecretRef` (a reference, never the secret) and, for another endpoint, `tokenUrl`; required with `AUTH_JWT_ISSUER` |
| `arbora.config` | extra runtime settings; set `AUTH_TYPE=jwt` and `AUTH_JWT_ISSUER`/`AUTH_JWT_JWKS_URI`/`AUTH_JWT_AUDIENCE` here for today's external OIDC issuer |
| `policy.eunomia.type` | empty derives from `identity.mode`; configured but not yet enforced at request time (see fleet-and-control-plane.md) |
| `secrets.backend`, `secrets.vaultUrl` | `vault` (OpenBao or another Vault-compatible store, default) or `engine` |
| `telemetry.*`, `capacity.prometheusUrl` | OTLP export and throttle-controller metrics source; browser RUM relay is not available yet |
| `runtimeSecret.name` | the existing Secret both containers read (engine HMAC secret, engine secrets, optional setup code) |
| `ingress.api`, `ingress.webUi` | separate hosts for MCP/REST/A2A and for the browser UI |
| `arbora.probeHostHeader` | Host header for kubelet probes; it must be an allowed host, or probes get `400 host rejected` |
| `arbora.extraVolumes`, `arbora.extraVolumeMounts` | Eunomia policy file, trust bundles |
| `connectors` | fleet MCP connector Deployments/Services |
| `connectorApprovals.*`, `connectors[].package` | give each connector an identity of its own, so that it can check the approval of a destructive call at arbora |

The chart accepts only references to an existing Secret. Create or synchronize
it through the selected secret provider before installation. Production values
pin image digests. Every pod sets `enableServiceLinks: false`, because
Kubernetes service-link variables collide with runtime configuration names.

### Approvals that a connector checks

A connector runs a destructive tool only after arbora confirms the approval of that call.
For this the connector proves who it is with a token of its own service account.

1. Set `connectorApprovals.enabled: true`, and give `url` the https address of arbora as
   the connectors reach it.
2. Set `issuer` and `jwksUri` to the service account issuer of the cluster. Read them from
   the cluster's `/.well-known/openid-configuration`; do not guess them.
3. Set `dispatcher`, `dispatcherIssuer` and `dispatcherTenant` to the subject, issuer and
   tenant claim of arbora's own token.
4. Name the `package` of each connector under `connectors`.
5. Allow arbora egress to `jwksUri`. A key that arbora cannot read means refusal.
6. Prove it: a destructive call with an approval runs once, and the same call without one
   is refused.

A connector without a `package` has no identity, and it refuses its destructive tools.
Never give two connectors one service account.

### Rules

- Never raise the unified workload above one replica; the chart forces 1 and
  `Recreate`. Its PDB allows zero available: a drain stops the service.
- The engine's metrics listener is loopback-only by design; scrape arbora's
  `/metrics`, which carries the engine series. Do not add a proxy sidecar.
- Choose `child` placement only when the cluster predates native sidecars
  (Kubernetes < 1.29) or the operator wants one container; `sidecar` gives the
  engine its own restarts, resources and logs.
- A large store recovers for minutes on a cold start; the chart's startup
  probes allow 30 minutes. Keep that budget when overriding probes.
- Connectors and extra components are data-driven lists; their dependency
  closure and configuration come from `arbora-deployment`.

## Required preflight

- Kubernetes version (1.29+ for native sidecars) and API versions used by the
  chart;
- namespaced RBAC for get/list/watch/create/update/patch/delete of the kinds;
- Pod Security and admission policies (the chart runs non-root, read-only root
  filesystem, all capabilities dropped);
- a StorageClass and access modes for one `ReadWriteOnce` volume;
- CNI NetworkPolicy support; ingress class or GatewayClass and a certificate
  mechanism;
- the metrics API before enabling an HPA (shared topology only);
- node architectures and CPU baselines, topology labels, taints, quotas,
  LimitRanges; registry pull and signature policy;
- DNS, MTU, NTP and egress to the declared providers.

## Production gates

Chart schema validation, lint, template, policy checks, server dry run,
rollout status, probes, PDB/HPA checks, NetworkPolicy tests, persistence across
a restart, backup and restore, and an external user-route test (browser
sign-in). Re-run `helm upgrade --install` with the same values and require no
unintended drift.
