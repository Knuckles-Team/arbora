{{- define "arbora.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "arbora.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name (include "arbora.name" .) | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "arbora.labels" -}}
app.kubernetes.io/name: {{ include "arbora.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | quote }}
{{- end }}

{{- define "arbora.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "arbora.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- required "serviceAccount.name is required when serviceAccount.create=false" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{- define "arbora.image" -}}
{{- $image := . -}}
{{- if $image.digest -}}
{{- printf "%s@%s" $image.repository $image.digest -}}
{{- else -}}
{{- printf "%s:%s" $image.repository (required "image.tag or image.digest is required" $image.tag) -}}
{{- end -}}
{{- end }}

{{/* The engine image: its own value, or the arbora (unified) image. */}}
{{- define "arbora.engineImage" -}}
{{- if .Values.engine.image.repository -}}
{{- include "arbora.image" .Values.engine.image -}}
{{- else -}}
{{- include "arbora.image" .Values.arbora.image -}}
{{- end -}}
{{- end }}

{{- define "arbora.unified" -}}
{{- if eq .Values.topology "unified-in-process" }}true{{ end -}}
{{- end }}

{{- define "arbora.sidecar" -}}
{{- if and (include "arbora.unified" .) (eq .Values.engine.placement "sidecar") }}true{{ end -}}
{{- end }}

{{- define "arbora.engineTcp" -}}
{{- if or (not (include "arbora.unified" .)) .Values.engine.tcp.enabled }}true{{ end -}}
{{- end }}

{{/* Eunomia default per identity mode: none -> none, external -> embedded. */}}
{{- define "arbora.eunomiaType" -}}
{{- if .Values.policy.eunomia.type -}}
{{- .Values.policy.eunomia.type -}}
{{- else if eq .Values.identity.mode "none" -}}
none
{{- else -}}
embedded
{{- end -}}
{{- end }}

{{/* Arbora does not start in external mode without these; one sentence names them all. */}}
{{- define "arbora.validateSignIn" -}}
{{- if eq .Values.identity.mode "external" -}}
{{- $config := .Values.arbora.config -}}
{{- $missing := list -}}
{{- range list "AUTH_JWT_ISSUER" "AUTH_JWT_JWKS_URI" "AUTH_JWT_AUDIENCE" -}}
{{- if not (get $config .) -}}{{- $missing = append $missing (printf "arbora.config.%s" .) -}}{{- end -}}
{{- end -}}
{{- if not (or (get $config "KG_IDENTITY_OAUTH2") (get $config "KG_AUTH_TOKEN_REF")) -}}
{{- $missing = append $missing "arbora.config.KG_IDENTITY_OAUTH2 (or KG_AUTH_TOKEN_REF)" -}}
{{- end -}}
{{- range list "clientId" "clientSecretRef" -}}
{{- if not (get $.Values.identityBroker .) -}}{{- $missing = append $missing (printf "identityBroker.%s" .) -}}{{- end -}}
{{- end -}}
{{- if $missing -}}
{{- fail (printf "identity.mode=external signs people in with your identity provider, so set %s (see docs/identity.md)" (join ", " $missing)) -}}
{{- end -}}
{{- range list "AUTH_JWT_ISSUER" "AUTH_JWT_JWKS_URI" -}}
{{- if not (hasPrefix "https://" (get $config .)) -}}
{{- fail (printf "arbora.config.%s must be an https:// address of your identity provider" .) -}}
{{- end -}}
{{- end -}}
{{- include "arbora.validateOwnIdentity" $config -}}
{{- end -}}
{{- end }}

{{/* arbora's own identity: a rendered manifest holds a reference to the secret, never the
     secret. The message does not repeat the refused value. */}}
{{- define "arbora.validateOwnIdentity" -}}
{{- $reference := "^(env|openbao|vault|file)://.+" -}}
{{- with get . "KG_AUTH_TOKEN_REF" -}}
{{- if not (regexMatch $reference (toString .)) -}}
{{- fail "arbora.config.KG_AUTH_TOKEN_REF must be a reference, for example env://ARBORA_TOKEN" -}}
{{- end -}}
{{- end -}}
{{- with get . "KG_IDENTITY_OAUTH2" -}}
{{- $oauth2 := . -}}
{{- if kindIs "string" . -}}{{- $oauth2 = fromJson . -}}{{- end -}}
{{- $given := values (pick $oauth2 "client_secret" "client_secret_ref") | compact -}}
{{- $clear := false -}}
{{- range $given -}}{{- if not (regexMatch $reference (toString .)) -}}{{- $clear = true -}}{{- end -}}{{- end -}}
{{- if or $clear (not $given) -}}
{{- fail "arbora.config.KG_IDENTITY_OAUTH2 must be a JSON object whose client_secret is a reference, for example env://ARBORA_CLIENT_SECRET" -}}
{{- end -}}
{{- /* This address receives the secret. */ -}}
{{- if not (regexMatch "^(https://.+|http://(localhost|127\\.0\\.0\\.1|\\[::1\\])(:[0-9]+)?(/.*)?)$" (toString (get $oauth2 "token_url"))) -}}
{{- fail "arbora.config.KG_IDENTITY_OAUTH2 must have an https token_url; http is taken for this host only" -}}
{{- end -}}
{{- end -}}
{{- end }}

{{/* Render-time guard rails. Each failure names the value to change. */}}
{{- define "arbora.validate" -}}
{{- $ack := "I-UNDERSTAND-ANYONE-WHO-CAN-REACH-THIS-PORT-IS-ADMIN" -}}
{{- if and (eq .Values.identity.mode "none") (ne .Values.identity.noneExposeAck $ack) -}}
{{- fail (printf "identity.mode=none on Kubernetes needs identity.noneExposeAck=%s: a pod never binds loopback only, so anyone who reaches it is an administrator. Use external instead." $ack) -}}
{{- end -}}
{{- if and (eq .Values.identity.mode "none") (not .Values.identity.noneHosts) -}}
{{- fail "identity.mode=none needs identity.noneHosts: the Host names with port that reach this pod, comma separated (ARBORA_AUTH_NONE_HOSTS)" -}}
{{- end -}}
{{- include "arbora.validateSignIn" . -}}
{{- if and (not .Values.engine.dataKey.secretName) (not .Values.engine.dataKey.existingStoreWithoutKey) -}}
{{- fail "engine.dataKey.secretName is required: name a Secret that holds the data key MEDULLA_ENCRYPTION_KEY before the first start (media can not be stored without it, and a store can not get one later)" -}}
{{- end -}}
{{- if and .Values.engine.dataKey.secretName .Values.engine.dataKey.existingStoreWithoutKey -}}
{{- fail "engine.dataKey has both secretName and existingStoreWithoutKey: a new store takes the key, a store filled without one takes none; set only one" -}}
{{- end -}}
{{- if and (gt (int (include "arbora.replicas" .)) 1) (not .Values.arbora.planSeal.secretName) -}}
{{- fail "arbora.planSeal.secretName is required with more than one arbora replica: name a Secret that holds ARBORA_PLAN_SEAL_KEY_HEX (64 hexadecimal digits), the same for every replica" -}}
{{- end -}}
{{- if and (include "arbora.engineTcp" .) (not .Values.engine.tls.secretName) -}}
{{- fail "engine.tls.secretName is required: the engine refuses a non-loopback TCP listener without TLS (out-of-process-shared, or engine.tcp.enabled)" -}}
{{- end -}}
{{- if and (eq (include "arbora.eunomiaType" .) "remote") (not .Values.policy.eunomia.remoteUrl) -}}
{{- fail "policy.eunomia.remoteUrl is required when the Eunomia type is remote" -}}
{{- end -}}
{{- if and (eq .Values.secrets.backend "vault") (not .Values.secrets.vaultUrl) -}}
{{- fail "secrets.vaultUrl is required when secrets.backend=vault (or set secrets.backend=engine)" -}}
{{- end -}}
{{- end }}

{{/* The tries of a 5-second startup probe that cover the start limit of the engine. */}}
{{- define "arbora.engineStartTries" -}}
{{- div (add .Values.engine.startLimitSeconds 4) 5 -}}
{{- end }}

{{/* Pod-spec header shared by the engine StatefulSet and the arbora
     Deployment: service account, service-link opt-out,
     security context and optional image pull secrets. Call with
     `| nindent 6` directly under each template's `spec:`. */}}
{{- define "arbora.podSpecHeader" -}}
serviceAccountName: {{ include "arbora.serviceAccountName" . }}
automountServiceAccountToken: false
enableServiceLinks: {{ .Values.enableServiceLinks }}
securityContext:
  {{- toYaml .Values.podSecurityContext | nindent 2 }}
{{- with .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end }}

{{/* The data key of the store, by reference; the engine gets it from its environment. */}}
{{- define "arbora.dataKeyVar" -}}
- name: MEDULLA_ENCRYPTION_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.engine.dataKey.secretName }}
      key: {{ .Values.engine.dataKey.secretKey }}
{{- end }}

{{/* The most arbora processes that may run at once. The unified pod is one. */}}
{{- define "arbora.replicas" -}}
{{- if include "arbora.unified" . -}}1
{{- else if .Values.autoscaling.enabled -}}{{ .Values.autoscaling.maxReplicas }}
{{- else -}}{{ .Values.arbora.replicas }}
{{- end -}}
{{- end }}

{{/* The engine container's envFrom: the shared ConfigMap plus the optional
     runtime secret. Identical whether the engine runs as its own
     StatefulSet or as the unified pod's sidecar/child container. */}}
{{- define "arbora.engineEnvFrom" -}}
envFrom:
  - configMapRef:
      name: {{ include "arbora.fullname" . }}-engine
  - secretRef:
      name: {{ .Values.runtimeSecret.name }}
      optional: {{ .Values.runtimeSecret.optional }}
{{- if .Values.engine.dataKey.secretName }}
env:
  {{- include "arbora.dataKeyVar" . | nindent 2 }}
{{- end }}
{{- end }}

{{/* The three volume mounts both the unified pod's engine (sidecar/child)
     and arbora containers share: ephemeral tmp, the engine's local
     socket, and the unified data volume. */}}
{{- define "arbora.sharedVolumeMounts" -}}
- {name: tmp, mountPath: /tmp}
- {name: engine-socket, mountPath: /run/medulla}
- {name: arbora-data, mountPath: /var/lib/arbora}
{{- end }}

{{/* Engine argv shared by the sidecar and the shared StatefulSet. */}}
{{- define "arbora.engineArgs" -}}
{{- /* The engine writes a backup only into a private folder that exists. */}}
- /bin/sh
- -c
- 'mkdir -p "$MEDULLA_BACKUP_ROOT"; chmod 700 "$MEDULLA_BACKUP_ROOT"; exec "$@"'
- engine
- medulla-server
- --persist-dir
- {{ if include "arbora.unified" . }}/var/lib/arbora/engine{{ else }}/var/lib/medulla/data{{ end }}
{{- if include "arbora.unified" . }}
- --socket-path
- /run/medulla/medulla.sock
{{- end }}
{{- if include "arbora.engineTcp" . }}
- --tcp-addr
- {{ printf "0.0.0.0:%v" .Values.engine.port }}
- --tcp-tls-cert
- /etc/arbora/engine-tls/tls.crt
- --tcp-tls-key
- /etc/arbora/engine-tls/tls.key
{{- end }}
{{- /* The engine refuses non-loopback auxiliary listeners; arbora merges
       this exposition into its own /metrics in the unified topology. */}}
- --metrics-addr
- 127.0.0.1:9101
{{- with .Values.engine.extraArgs }}
{{ toYaml . }}
{{- end }}
{{- end }}

{{/* The service account of one connector that has an identity (ARBORA-FLEET-R103.3). */}}
{{- define "arbora.connectorAccountName" -}}
{{- printf "%s-%s" (include "arbora.fullname" .root) .item.name -}}
{{- end -}}

{{/* The connector identities arbora accepts at the redemption of an approval. */}}
{{- define "arbora.connectorIdentities" -}}
{{- $root := . -}}
{{- $approvals := .Values.connectorApprovals -}}
{{- $entries := list -}}
{{- range $item := .Values.connectors -}}
{{- if $item.package -}}
{{- $account := include "arbora.connectorAccountName" (dict "root" $root "item" $item) -}}
{{- $address := printf "http://%s:%v/mcp" $account $item.port -}}
{{- $entries = append $entries (dict "issuer" $approvals.issuer "subject" (printf "system:serviceaccount:%s:%s" $root.Release.Namespace $account) "tenant" $approvals.tenant "connector" $item.name "package" $item.package "url" (default $address $item.url)) -}}
{{- end -}}
{{- end -}}
{{- $issuer := dict "issuer" $approvals.issuer "jwks_uri" $approvals.jwksUri "audience" $approvals.audience "jwks_token_file" "/var/run/arbora-issuer/token" "ca_file" "/var/run/arbora-issuer/ca.crt" -}}
{{- dict "issuers" (list $issuer) "connectors" $entries | toPrettyJson -}}
{{- end -}}
