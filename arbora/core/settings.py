"""Arbora configuration reads and the platform configuration location.

Every Arbora module reads a setting through :func:`arbora.core.environment.read_env`
(the declared environment at call time, typed by the declaration) and locates its configuration files through
:func:`config_dir` / :func:`platform_config_file`. Arbora owns
``~/.config/arbora``: ``ARBORA_CONFIG_DIR`` wins, then
``$XDG_CONFIG_HOME/arbora``. No other location is read.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Mapping
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)
from scion_sdk.config import csv_values

from arbora.core.caller_line import DEFAULT_ANSWER_SECONDS
from arbora.core.environment import (
    read_env,
    read_text,
    unset_env,
    write_env,
)

__all__ = [
    "CONFIG_DIR_SETTING",
    "ArboraConfig",
    "config_dir",
    "config_from_document",
    "csv_values",
    "plaintext_secret_keys",
    "write_private_mapping",
    "is_production_profile",
    "load_config",
    "data_prep_path",
    "fleet_file_is_named",
    "mcp_config_path",
    "platform_config_file",
    "read_config_document",
    "RuntimeConfig",
    "CONFIG_FIELDS",
]

CONFIG_DIR_SETTING = "ARBORA_CONFIG_DIR"
DATA_DIR_SETTING = "ARBORA_DATA_DIR"
#: A fleet file outside the config folder, for example on a read-only mount.
FLEET_FILE_SETTING = "ARBORA_MCP_CONFIG_FILE"
_APP_DIR = "arbora"


def _config_home() -> Path:
    return Path(read_env("XDG_CONFIG_HOME") or Path.home() / ".config")


def _env_dir(name: str) -> Path | None:
    raw = str(read_env(name) or "").strip()
    return Path(raw).expanduser() if raw else None


def config_dir() -> Path:
    """``ARBORA_CONFIG_DIR`` or ``$XDG_CONFIG_HOME/arbora`` (not created)."""
    return _env_dir(CONFIG_DIR_SETTING) or _config_home() / _APP_DIR


def data_dir() -> Path:
    """``ARBORA_DATA_DIR`` or ``$XDG_DATA_HOME/arbora`` (default ``~/.local/share/arbora``)."""
    default = Path(read_env("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return _env_dir(DATA_DIR_SETTING) or default / _APP_DIR


def _named_or(named: Path | None, default: Path) -> Path:
    return named or default


def mcp_config_path() -> Path:
    """The operator's fleet file: ``ARBORA_MCP_CONFIG_FILE``, else in :func:`config_dir`."""
    return _named_or(_env_dir(FLEET_FILE_SETTING), config_dir() / "mcp_config.json")


def fleet_file_is_named() -> bool:
    """Whether the operator named the fleet file, so that it must be there."""
    return _env_dir(FLEET_FILE_SETTING) is not None


def data_prep_path() -> Path:
    """The data-prep declarations file under the active Arbora directory."""
    return config_dir() / "data_prep.yml"


def platform_config_file(name: str) -> Path:
    """Return the path of configuration file ``name`` under :func:`config_dir`.

    The file may not exist yet, for a writer to create.
    """
    return config_dir() / name


_CREDENTIAL_SUFFIXES = (
    "_SECRET",
    "_SECRET_KEY",
    "_PASSWORD",
    "_TOKEN",
    "_API_KEY",
    "_PRIVATE_KEY",
)


def credential_shaped(key: str) -> bool:
    """True for a key named as a credential, bare (``PASSWORD``) or suffixed."""
    name = key.upper()
    return name.endswith(_CREDENTIAL_SUFFIXES) or any(
        name == suffix.lstrip("_") for suffix in _CREDENTIAL_SUFFIXES
    )


_REFERENCE_SCHEMES = ("env://", "openbao://", "vault://", "file://")
_CONFIG_FILE = "config.json"


class ArboraConfig(BaseModel):
    """The typed Arbora settings, read from the environment by alias.

    ``ArboraConfig()`` takes one snapshot of the environment. Use
    :class:`RuntimeConfig` for a live read of one field at call time.
    """

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    task_plan: dict[str, Any] | None = Field(
        default=None,
        alias="ARBORA_TASK_PLAN",
        description="Trusted JSON task-plan configuration. Unset disables dependency planning.",
    )

    @field_validator("task_plan")
    @classmethod
    def _validate_task_plan(cls, value: Any) -> Any:
        if value is not None:
            from arbora.core.task_plan_config import TaskPlanConfig

            try:
                TaskPlanConfig(**value)
            except TypeError as exc:
                raise ValueError("invalid task plan configuration fields") from exc
        return value

    run_bounds: dict[str, Any] = Field(
        default_factory=dict,
        alias="ARBORA_RUN_BOUNDS",
        description="What each run may use, as JSON: ``requests`` (default 50), ``tokens``, ``tool_calls``, ``seconds`` of work (default 600), ``open_seconds`` from its start to its end, ``steps`` of a plan, and ``ready_tries`` (default 20) and ``ready_seconds`` (default 60) for a call to a connector that is not ready yet. ``program`` is an object with what one program of a run may use: ``seconds`` (30), ``memory_mb`` (128), ``calls`` (1000), ``changes`` before a person is asked (20), ``run_reads`` and ``run_changes`` of all programs of the run (1000 each), ``printed_chars`` (4000), ``faults`` one after the other (10), ``wait_seconds`` for the word of a person before the run is put aside (900), ``waiting`` programs of this process that wait so at once (32), ``questions`` of the run that are open or refused (20), and the ``layers`` of its process that must be there. ``null``, or a field that is missing and has no default, means no bound.",
    )

    @field_validator("run_bounds")
    @classmethod
    def _validate_run_bounds(cls, value: Any) -> Any:
        from arbora.core.run_bounds import RunBounds

        RunBounds(**value)
        return value

    tree_budget: dict[str, Any] | None = Field(
        default=None,
        alias="ARBORA_TREE_BUDGET",
        description="The budget of a run together with all agents below it, for each start that names none, as JSON: ``tokens`` of all model requests, ``cost`` in the currency of the ``price`` of the models, and ``seconds`` in which models and tools work. A part that is missing has no limit. Without this setting there is no limit. A person can name another budget and raise it, up to ``ARBORA_TREE_BUDGET_MAX``.",
    )
    tree_budget_max: dict[str, Any] | None = Field(
        default=None,
        alias="ARBORA_TREE_BUDGET_MAX",
        description="The most that a person can give a run together with all agents below it, as JSON like ``ARBORA_TREE_BUDGET``. It also bounds each part that a start does not name. Without it there is no maximum.",
    )

    @field_validator("tree_budget", "tree_budget_max")
    @classmethod
    def _validate_tree_budget(cls, value: Any) -> Any:
        from arbora.core.tree_budget import TreeBudget

        if value is not None:
            TreeBudget(**value)
        return value

    brief_tokens: int = Field(
        default=3000,
        ge=1000,
        le=20_000,
        alias="ARBORA_BRIEF_TOKENS",
        description="The most tokens that the description of the connected systems takes in each agent run. What has no room is counted there.",
    )
    look_tokens: int = Field(
        default=3000,
        ge=500,
        le=20_000,
        alias="ARBORA_LOOK_TOKENS",
        description="The most tokens that the tools and operations found for one request take before the first model request.",
    )
    look_tools: int = Field(
        default=8,
        ge=0,
        le=32,
        alias="ARBORA_LOOK_TOOLS",
        description="How many fitting connector tools a run gets as tools of its own, with their schemas. ``0`` gives none; ``find`` and ``act`` still reach all.",
    )

    run_answer_seconds: float = Field(
        default=DEFAULT_ANSWER_SECONDS,
        gt=0,
        alias="ARBORA_RUN_ANSWER_S",
        description='After this many seconds a call that waits for an agent run is answered with "still running" and the id of the run. The run goes on. Keep it below the limit that your clients have for an answer.',
    )
    run_pause_max_s: float | None = Field(
        default=None,
        gt=0,
        alias="ARBORA_RUN_PAUSE_MAX_S",
        description="How many seconds a person's pause of a running agent may last. After that the run ends with the reason ``PAUSED_TOO_LONG``. Empty (the default) means that a pause has no end of its own.",
    )
    run_pause_notice_s: float = Field(
        default=86_400.0,
        gt=0,
        alias="ARBORA_RUN_PAUSE_NOTICE_S",
        description="After this many seconds arbora reminds the person once that their run is still paused. Default one day.",
    )
    agent_dispatch_claim_ttl_s: float = Field(
        default=120.0,
        ge=1,
        le=300,
        alias="AGENT_DISPATCH_CLAIM_TTL_S",
        description="How many seconds arbora holds an agent run without renewing it. After arbora was killed, nobody takes up its runs before this time has passed; an arbora that ends normally gives them up at once. At most 300, so that a run is taken up within five minutes. Default 120.",
    )
    agent_dispatch_renew_interval_s: float = Field(
        default=30.0,
        alias="AGENT_DISPATCH_RENEW_INTERVAL_S",
        description="Maximum interval between dispatch lease renewals. AgentConfig's bounds make this strictly shorter than every valid dispatch claim TTL. Tests that inject a smaller lease use one third of that injected TTL so the same invariant still holds.",
    )
    agent_policies_path: str | None = Field(
        default=None,
        alias="AGENT_POLICIES_PATH",
        description="Path to agent_policies.json for identity-based governance (CONCEPT:MERISTEM-OS.state.cognitive-scheduler-preemption).",
    )
    presence_snapshot_interval_s: float = Field(
        default=5.0,
        alias="PRESENCE_SNAPSHOT_INTERVAL_S",
        description="City presence snapshot cadence in seconds (ARBORA-OPS-R915). A snapshot whose simulated_at is older than this interval is served flagged fresh: false; a consumer polling faster than the interval receives the same snapshot, not a new computation.",
    )
    bookmarks_max_export_rows: int = Field(
        default=50_000,
        ge=100,
        le=1_000_000,
        alias="BOOKMARKS_MAX_EXPORT_ROWS",
        description="Most rows one bookmark export may carry (ARBORA-OPS-R066.3). A request above it is refused LOAD_CAP_EXCEEDED before any engine read.",
    )
    design_executables: list[str] = Field(
        default_factory=lambda: [],
        alias="DESIGN_EXECUTABLES",
        description="Names of design agent executables the host looks for on its own PATH (ARBORA-OPS-R985). Empty by default, so none is discovered; the browser never probes.",
    )
    incident_source_server: str | None = Field(
        default=None,
        alias="INCIDENT_SOURCE_SERVER",
        description="Connector server whose incident list tool serves incidents.list (ARBORA-OPS-R977). Unset leaves the operation refusing UNAVAILABLE.",
    )
    incident_source_tool: str | None = Field(
        default=None,
        alias="INCIDENT_SOURCE_TOOL",
        description="The incident list tool of incident_source_server (ARBORA-OPS-R977).",
    )
    git_bridge_max_pack_bytes: int = Field(
        default=2_147_483_648,
        ge=1_048_576,
        le=17_179_869_184,
        alias="GIT_BRIDGE_MAX_PACK_BYTES",
        description="Most bytes one git smart-HTTP fetch may stream (ARBORA-OPS-R851). An export whose receipt reports more is refused LOAD_CAP_EXCEEDED before any byte is sent.",
    )
    viewport_max_bytes: int = Field(
        default=1_048_576,
        ge=4_096,
        le=16_777_216,
        alias="VIEWPORT_MAX_BYTES",
        description="Ceiling on the bytes one viewport bins response may carry (ARBORA-OPS-R064.2). A request may lower it, never raise it; a response above it is refused LOAD_CAP_EXCEEDED with no bins.",
    )
    viewport_max_bins: int = Field(
        default=4_096,
        ge=16,
        le=65_536,
        alias="VIEWPORT_MAX_BINS",
        description="Ceiling on the bins one viewport response may carry (ARBORA-OPS-R064.2).",
    )
    resource_grants_max_working_bytes: int = Field(
        default=8_589_934_592,
        ge=1_048_576,
        le=1_099_511_627_776,
        alias="RESOURCE_GRANTS_MAX_WORKING_BYTES",
        description="Per-tenant ceiling on the working bytes of the repository index jobs held at once (ARBORA-OPS-R073). The engine holds the ledger; an index request that would exceed the ceiling is refused LOAD_CAP_EXCEEDED before the job is admitted.",
    )
    runs_graph_max_nodes: int = Field(
        default=500,
        ge=10,
        le=5_000,
        alias="RUNS_GRAPH_MAX_NODES",
        description="Most nodes one execution graph snapshot may carry (ARBORA-OPS-R021.4.8). Past it the snapshot says partial and drops whole child runs; it never claims completeness.",
    )
    runs_graph_max_edges: int = Field(
        default=2_000,
        ge=10,
        le=20_000,
        alias="RUNS_GRAPH_MAX_EDGES",
        description="Most edges one execution graph snapshot may carry (ARBORA-OPS-R021.4.8). Past it the snapshot says partial.",
    )
    runs_graph_max_depth: int = Field(
        default=4,
        ge=1,
        le=8,
        alias="RUNS_GRAPH_MAX_DEPTH",
        description="Deepest chain of producer-declared child runs an execution graph follows (ARBORA-OPS-R021.4.8.2). A run past the bound is reported partial, never followed.",
    )
    graph_changes_max_batch: int = Field(
        default=500,
        ge=1,
        le=5_000,
        alias="GRAPH_CHANGES_MAX_BATCH",
        description="Most graph change events one stream frame may carry (ARBORA-OPS-R062.2).",
    )
    graph_changes_commit_to_visible_p95_ms: int = Field(
        default=2_000,
        ge=100,
        le=60_000,
        alias="GRAPH_CHANGES_COMMIT_TO_VISIBLE_P95_MS",
        description="The commit-to-visible limit of the graph change stream, in milliseconds (ARBORA-OPS-R062.4).",
    )
    source_run_branch: str = Field(
        default="main",
        min_length=1,
        max_length=256,
        alias="SOURCE_RUN_BRANCH",
        description="The repository branch a native run's changesets target (ARBORA-OPS-R894). The engine's path grants name a repository and prefixes, never a branch, so the host names the one working branch; the engine still checks every path against the caller's grants.",
    )
    allowed_hosts: str | None = Field(
        default=None,
        alias="ALLOWED_HOSTS",
        description="Comma-separated Host-header allowlist for ``TrustedHostMiddleware``. Non-loopback listeners must configure this explicitly.",
    )
    allowed_origins: str | None = Field(
        default=None,
        alias="ALLOWED_ORIGINS",
        description="Comma-separated list of allowed CORS origins. Unset disables CORS.",
    )
    app_profile: str = Field(
        default="dev",
        alias="APP_PROFILE",
        description="Deployment posture forwarded to locally autostarted components.",
    )
    auth_jwt_audience: str | None = Field(
        default=None,
        alias="AUTH_JWT_AUDIENCE",
        description="Expected JWT audience claim for validation.",
    )
    auth_idp_id: str = Field(
        default="primary-oidc",
        alias="AUTH_IDP_ID",
        description="Registry id of the deployment's OIDC identity provider in the engine; never the issuer. Sent to the engine's external login to resolve a caller's principal.",
    )
    auth_jwt_issuer: str | None = Field(
        default=None,
        alias="AUTH_JWT_ISSUER",
        description="Expected JWT issuer claim for validation.",
    )
    auth_jwt_jwks_uri: str | None = Field(
        default=None,
        alias="AUTH_JWT_JWKS_URI",
        description="JWKS URI for JWT Bearer token verification (e.g. Azure AD, Okta).",
    )
    cert_artifacts_dir: str | None = Field(
        default=None, alias="CERT_ARTIFACTS_DIR", description=""
    )
    cert_evidence_signer_command: list[str] = Field(
        default_factory=lambda: [], alias="CERT_EVIDENCE_SIGNER_COMMAND", description=""
    )
    cert_evidence_verifier_command: list[str] = Field(
        default_factory=lambda: [],
        alias="CERT_EVIDENCE_VERIFIER_COMMAND",
        description="",
    )
    cert_fault_action_commands: Any = Field(
        default_factory=lambda: {}, alias="CERT_FAULT_ACTION_COMMANDS", description=""
    )
    cert_fault_probe_commands: Any = Field(
        default_factory=lambda: {}, alias="CERT_FAULT_PROBE_COMMANDS", description=""
    )
    cert_hardware_class: str | None = Field(
        default=None, alias="CERT_HARDWARE_CLASS", description=""
    )
    cert_hook_commands: Any = Field(
        default_factory=lambda: {}, alias="CERT_HOOK_COMMANDS", description=""
    )
    cert_load_command: list[str] = Field(
        default_factory=lambda: [], alias="CERT_LOAD_COMMAND", description=""
    )
    cert_metrics_command: list[str] = Field(
        default_factory=lambda: [], alias="CERT_METRICS_COMMAND", description=""
    )
    cert_prometheus_bearer_token_ref: str | None = Field(
        default=None, alias="CERT_PROMETHEUS_BEARER_TOKEN_REF", description=""
    )
    cert_prometheus_tls_profile: str | None = Field(
        default=None, alias="CERT_PROMETHEUS_TLS_PROFILE", description=""
    )
    cert_prometheus_tls_profile_ref: str | None = Field(
        default=None, alias="CERT_PROMETHEUS_TLS_PROFILE_REF", description=""
    )
    cert_prometheus_url: str | None = Field(
        default=None, alias="CERT_PROMETHEUS_URL", description=""
    )
    cert_release_manifest: str | None = Field(
        default=None, alias="CERT_RELEASE_MANIFEST", description=""
    )
    certification_mode: Literal["disabled", "production"] = Field(
        default="disabled", alias="CERTIFICATION_MODE", description=""
    )
    arbora_auth_mode: Literal["external", "none"] = Field(
        default="external",
        alias="ARBORA_AUTH_MODE",
        description="Explicit tokenless local mode; external retains credential authentication.",
    )
    chat_models: Any = Field(
        default_factory=lambda: [], alias="CHAT_MODELS", description=""
    )
    comfyui_url: str | None = Field(default=None, alias="COMFYUI_URL", description="")
    cors_allow_credentials: bool = Field(
        default=False,
        alias="CORS_ALLOW_CREDENTIALS",
        description="Allow browser credentials for explicitly enumerated CORS origins. Wildcard origins are rejected when this option is enabled.",
    )
    data_prep_runtime: Any = Field(
        default=None,
        alias="DATA_PREP_RUNTIME",
        description="Declarative owner configuration for the governed data-prep runtime. The startup loader accepts only model field/type declarations, policy facts and the fixed native ICV/shape profile. It rejects import, executable, storage and authority controls; tool callers never supply it.",
    )
    debug: bool = Field(default=False, alias="DEBUG", description="")
    delegated_scopes: str = Field(
        default="api",
        alias="DELEGATED_SCOPES",
        description="Space-separated scopes requested during token delegation.",
    )
    delegation_audience: str | None = Field(
        default=None,
        alias="AUDIENCE",
        description="Target audience for delegated tokens (e.g. the downstream API base URL).",
    )
    deployment_profile: Literal["tiny", "single-node-prod", "enterprise"] = Field(
        default="tiny",
        alias="DEPLOYMENT_PROFILE",
        description="Explicit Meristem deployment shape; independent of APP_PROFILE.",
    )
    embedding_models: Any = Field(
        default_factory=lambda: [], alias="EMBEDDING_MODELS", description=""
    )
    embedding_tls_profile: str | None = Field(
        default=None, alias="EMBEDDING_TLS_PROFILE", description=""
    )
    embedding_tls_profile_ref: str | None = Field(
        default=None, alias="EMBEDDING_TLS_PROFILE_REF", description=""
    )
    enable_delegation: bool = Field(
        default=False,
        alias="ENABLE_DELEGATION",
        description="Enable OIDC token delegation (RFC 8693 Token Exchange) for downstream API calls.",
    )
    enable_otel: bool = Field(default=False, alias="ENABLE_OTEL", description="")
    enable_web_ui: bool = Field(default=False, alias="ENABLE_WEB_UI", description="")
    webui_auth_mode: Literal["required", "none", "eg", "oidc"] = Field(
        default="required",
        alias="WEBUI_AUTH_MODE",
        description="How people sign in to the web interface: at the identity provider, or not at all with none. The value eg is refused at the start in this version.",
    )
    auth_approval_clients: list[str] = Field(
        default_factory=lambda: [],
        alias="AUTH_APPROVAL_CLIENTS",
        description="Clients of the identity provider through which a person decides about approvals and changes servers (ARBORA-OPS-R918.27), as a JSON list. Empty by default: then every decision needs a session with a fresh second factor. A client of arbora itself stops the start.",
    )
    auth_person_clients: list[str] = Field(
        default_factory=lambda: [],
        alias="AUTH_PERSON_CLIENTS",
        description="Further clients of the identity provider in which a person writes the message, as a JSON list, for example a terminal program or an editor (ARBORA-OPS-R867.11). A person starts an agent there without a preview. The web client WEBUI_OIDC_CLIENT_ID always counts. Never name a client of a coding tool or an automation, and allow the named clients only the authorization-code flow at the provider.",
    )
    identity_broker_client_id: str | None = Field(
        default=None,
        alias="IDENTITY_BROKER_CLIENT_ID",
        description="Client of the one identity broker: a service identity other than the process principal that holds exactly identity:authenticate. Every external login uses it, the web UI and A2A alike.",
    )
    identity_broker_client_secret_ref: str | None = Field(
        default=None,
        alias="IDENTITY_BROKER_CLIENT_SECRET_REF",
        description="Secret reference (env:// or openbao://) for the identity broker's client secret. Arbora fetches the token and renews it. Never secret material.",
    )
    identity_broker_token_url: str | None = Field(
        default=None,
        alias="IDENTITY_BROKER_TOKEN_URL",
        description="Token endpoint of the identity broker. Unset, it is the endpoint of the process identity, or the one that the configured issuer names.",
    )
    webui_origin: str | None = Field(
        default=None,
        alias="WEBUI_ORIGIN",
        description="Exact HTTPS origin for EG browser login and session admission.",
    )
    engine_tls_profile: str | None = Field(
        default=None, alias="ENGINE_TLS_PROFILE", description=""
    )
    engine_tls_profile_ref: str | None = Field(
        default=None, alias="ENGINE_TLS_PROFILE_REF", description=""
    )
    eunomia_allowed_private_hosts: list[str] = Field(
        default_factory=lambda: [],
        alias="EUNOMIA_ALLOWED_PRIVATE_HOSTS",
        description="",
    )
    eunomia_api_key_ref: str | None = Field(
        default=None, alias="EUNOMIA_API_KEY_REF", description=""
    )
    eunomia_bulk_check_max: int = Field(
        default=100, alias="EUNOMIA_BULK_CHECK_MAX", description=""
    )
    eunomia_max_response_bytes: int = Field(
        default=1048576, alias="EUNOMIA_MAX_RESPONSE_BYTES", description=""
    )
    eunomia_policy_file: str | None = Field(
        default=None, alias="EUNOMIA_POLICY_FILE", description=""
    )
    eunomia_remote_url: str | None = Field(
        default=None, alias="EUNOMIA_REMOTE_URL", description=""
    )
    eunomia_timeout_seconds: float = Field(
        default=10.0, alias="EUNOMIA_TIMEOUT_SECONDS", description=""
    )
    eunomia_tls_profile: str | None = Field(
        default=None, alias="EUNOMIA_TLS_PROFILE", description=""
    )
    eunomia_tls_profile_ref: str | None = Field(
        default=None, alias="EUNOMIA_TLS_PROFILE_REF", description=""
    )
    eunomia_type: Literal["none", "embedded", "remote"] = Field(
        default="none", alias="EUNOMIA_TYPE", description=""
    )
    evolution_staging_root: str | None = Field(
        default=None,
        alias="EVOLUTION_STAGING_ROOT",
        description="Runtime-only root for reviewable evolution artifacts. The value is never emitted by doctor, logs, graph metadata, traces, or public API responses.",
    )
    external_graph_connectors: Any = Field(
        default_factory=lambda: [], alias="EXTERNAL_GRAPH_CONNECTORS", description=""
    )
    extra_headers: dict[str, str] | None = Field(
        default=None, alias="EXTRA_HEADERS", description=""
    )
    faster_whisper_url: str | None = Field(
        default=None, alias="FASTER_WHISPER_URL", description=""
    )
    fleet_events_token_ref: str | None = Field(
        default=None,
        alias="FLEET_EVENTS_TOKEN_REF",
        description="Secret-provider reference for the fleet-events webhook credential.",
    )
    fleet_mcp_url_template: str | None = Field(
        default=None,
        alias="FLEET_MCP_URL_TEMPLATE",
        description="Optional runtime-only MCP URL template containing ``{server}``. It supports both per-host and path-routed fleets without assuming a domain; endpoint identities are never included in durable reports or traces.",
    )
    flux_url: str | None = Field(default=None, alias="FLUX_URL", description="")
    frontend_contribution_trusted_signers: list[str] = Field(
        default_factory=lambda: [],
        alias="FRONTEND_CONTRIBUTION_TRUSTED_SIGNERS",
        description="Bounded signer-key-id allowlist for installed frontend contributions. Empty fails every contribution closed. REST and MCP both consume this one process-wide authority.",
    )
    gateway_metrics: bool = Field(
        default=True,
        alias="GATEWAY_METRICS",
        description="Expose Python-tier Prometheus metrics on the gateway: a pure-ASGI middleware recording ``arbora_gateway_*`` series (request totals, duration histogram, in-flight gauge, rate-limit/breaker counters) plus a ``GET /metrics`` endpoint (exempt from auth — scrapers cannot mint JWTs). Requires...",
    )
    gateway_rate_burst: float = Field(
        default=0.0,
        alias="GATEWAY_RATE_BURST",
        description="Token-bucket burst capacity (max requests served instantly from a full bucket). ``0`` (default) derives 2× ``GATEWAY_RATE_LIMIT``.",
    )
    gateway_rate_limit: float = Field(
        default=0.0,
        alias="GATEWAY_RATE_LIMIT",
        description="Per-tenant sustained request rate (requests/second) enforced by the gateway token-bucket middleware. ``0`` (default) disables rate limiting. Bucket key: ActorContext tenant → authenticated actor id → client IP. Buckets are in-memory and PER-PROCESS: with N workers/replicas the effective limit is...",
    )
    google_workspace_oauth_broker_url: str | None = Field(
        default=None, alias="GOOGLE_WORKSPACE_OAUTH_BROKER_URL", description=""
    )
    google_workspace_oauth_client_id: str | None = Field(
        default=None, alias="GOOGLE_WORKSPACE_OAUTH_CLIENT_ID", description=""
    )
    engine_loop_connections: int = Field(
        default=16,
        ge=1,
        alias="ARBORA_ENGINE_LOOP_CONNECTIONS",
        description="How many requests of waiting code, such as the steps of agent runs, arbora sends to the engine at the same time. Each has a connection of its own, which stays open for the next request. More requests wait for a free one.",
    )
    graph_service_endpoints: list[str] | None = Field(
        default=None,
        alias="GRAPH_SERVICE_ENDPOINTS",
        description="Explicit engine coordinator contacts (comma-separated or JSON list). Any configured value is a connect-only topology: clients never start a local stand-in, even when an endpoint uses loopback or a Unix socket. Unset selects the packaged local engine lifecycle. Multiple entries are...",
    )
    host: str = Field(default="127.0.0.1", alias="HOST", description="")
    hunyuan_url: str | None = Field(default=None, alias="HUNYUAN_URL", description="")
    identity_group_capability_map: Any = Field(
        default=None,
        alias="IDENTITY_GROUP_CAPABILITY_MAP",
        description='Optional IdP group/role → capability mapping for provider-agnostic role inheritance (CONCEPT:MERISTEM-OS.identity.idp-agnostic-role-inheritance). A JSON object, e.g. ``{"okta-group-id-0oa...": ["kg-admin"], "engineering": ["kg-write"]}``. Lets an opaque Okta group id (or a differently-named...',
    )
    infra_inventory_path: str | None = Field(
        default=None, alias="INFRA_INVENTORY_PATH", description=""
    )
    kafka_bootstrap_servers: str = Field(
        default="",
        alias="KAFKA_BOOTSTRAP_SERVERS",
        description="Runtime-injected Kafka broker list (service DNS + raw TCP port). Every Kafka-consuming code path resolves through this field (``kafka_queue_backend.py``, ``bus_log.KafkaBusLog``, ``agent_dispatch.py``, ``ingest_worker.py``) rather than a hardcoded deployment hostname. HTTP ingress cannot proxy...",
    )
    kg_auth_token_ref: str | None = Field(
        default=None,
        alias="KG_AUTH_TOKEN_REF",
        description="Runtime secret reference resolving to the graph process JWT. It scopes engine bootstrap and stdio tool calls and is mutually exclusive with ``KG_IDENTITY_OAUTH2``. Raw tokens are never valid AgentConfig material.",
    )
    kg_connections: Any = Field(
        default=None,
        alias="KG_CONNECTIONS",
        description='Declarative named graph connections (CONCEPT:MERISTEM-KG.backend.multi-connection-registry). A JSON list of backend specs, each ``{"name": <str>, "backend": <type>, ...}``. Any endpoint, database, identity, credential, TLS, or local-path field must be a runtime secret reference. These are...',
    )
    kg_engine_tool_pool_size: int = Field(
        default=16,
        alias="KG_ENGINE_TOOL_POOL_SIZE",
        description="Max warm raw ``SyncMedullaClient`` wire connections kept resident by the low-level ``engine_<domain>`` MCP tools (MERISTEM-P0-6, ``mcp/tools/engine_tools.py``). Distinct from :attr:`kg_engine_pool_size` (which bounds the resident *compute-engine* pool, a different resource): this one bounds the...",
    )
    kg_failure_evolution: bool = Field(
        default=False, alias="KG_FAILURE_EVOLUTION", description=""
    )
    kg_fuseki_endpoint: str = Field(
        default="",
        alias="KG_FUSEKI_ENDPOINT",
        description="THE canonical Fuseki endpoint (CONCEPT:MERISTEM-KG.ontology.authoritative-tbox) — the single field every Fuseki reader resolves through: the ontology-publish tick (``engine_tasks._tick_fuseki_publish``) and ``publish_ontology_to_fuseki``'s endpoint fallback. (The ``jena_fuseki`` query backend and its...",
    )
    kg_identity_oauth2: Any = Field(
        default=None,
        alias="KG_IDENTITY_OAUTH2",
        description="OAuth2 client-credentials block used to acquire a short-lived graph process JWT. Client secrets must be runtime secret references.",
    )
    kg_loop_allow_host_validation: bool = Field(
        default=False, alias="KG_LOOP_ALLOW_HOST_VALIDATION", description=""
    )
    kg_loop_mine_discovery: bool = Field(
        default=True, alias="KG_LOOP_MINE_DISCOVERY", description=""
    )
    content_screen_rules: str = Field(
        default="default_screen_rules",
        alias="CONTENT_SCREEN_RULES",
        description="Name of the registered rule set that screens open-web content (ARBORA-OPS-R042.2).",
    )
    content_screen_redactor: str = Field(
        default="default_output_redactor",
        alias="CONTENT_SCREEN_REDACTOR",
        description="Name of the registered redactor that masks secrets in every served result (ARBORA-OPS-R042.2).",
    )
    content_screen_max_scan_bytes: int = Field(
        default=1_048_576,
        ge=4_096,
        le=16_777_216,
        alias="CONTENT_SCREEN_MAX_SCAN_BYTES",
        description="Largest open-web result the screen scans; larger content is quarantined (ARBORA-OPS-R042.2).",
    )
    kg_policy_version: str | None = Field(
        default=None,
        alias="KG_POLICY_VERSION",
        description="Required immutable authorization-policy revision stamped into every server-minted graph session.",
    )
    lakehouse_s3_endpoint: str = Field(
        default="",
        alias="LAKEHOUSE_S3_ENDPOINT",
        description="SeaweedFS S3-compatible gateway backing the Iceberg lakehouse's warehouse files (``services/lakehouse-seaweedfs``). No S3 STS: per-warehouse credential vending stays disabled (``sts-enabled: false``); S3 identity/credentials are vended from OpenBao ``apps/lakehouse-seaweedfs``...",
    )
    lakekeeper_catalog_uri: str = Field(
        default="",
        alias="LAKEKEEPER_CATALOG_URI",
        description="Lakekeeper Iceberg REST catalog base URI (``services/lakekeeper``). Known gotcha: the deployed catalog is mounted at ``/catalog`` (i.e. requests land on ``/catalog/v1/...``), NOT bare ``/v1`` -- a URI missing the ``/catalog`` path segment 404s every catalog call.",
    )
    lakekeeper_db_uri_ref: str | None = Field(
        default=None,
        alias="LAKEKEEPER_DB_URI_REF",
        description="Runtime secret reference for the dedicated Lakekeeper Postgres DSN (``services/lakekeeper-db``); resolved only at the runtime boundary, never here.",
    )
    lakekeeper_oauth2_scope: str = Field(
        default="lakekeeper",
        alias="LAKEKEEPER_OAUTH2_SCOPE",
        description="OAuth2 scope requested from Keycloak (realm ``homelab``, ``https://<idp-host>/realms/<realm>``) when authenticating to the Lakekeeper catalog. Known gotcha: the Iceberg REST client's own default (``catalog``) is NOT granted to the deployed ``lakekeeper-service`` machine client -- only...",
    )
    lakekeeper_warehouse: str = Field(
        default="lakehouse",
        alias="LAKEKEEPER_WAREHOUSE",
        description="Iceberg warehouse name registered with the Lakekeeper catalog.",
    )
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com", alias="LANGFUSE_HOST", description=""
    )
    langfuse_kg_auto_ingest: bool = Field(
        default=False,
        alias="LANGFUSE_KG_AUTO_INGEST",
        description="Opt in to privacy-sanitized trace content; all sinks are metadata-only by default.",
    )
    langfuse_mcp_enabled: bool = Field(
        default=False,
        alias="LANGFUSE_MCP_ENABLED",
        description="Expose the Langfuse MCP integration when its runtime credentials are injected.",
    )
    langfuse_persistence_hmac_key_ref: str | None = Field(
        default=None, alias="LANGFUSE_PERSISTENCE_HMAC_KEY_REF", description=""
    )
    langfuse_public_key_ref: str | None = Field(
        default=None, alias="LANGFUSE_PUBLIC_KEY_REF", description=""
    )
    langfuse_secret_key_ref: str | None = Field(
        default=None, alias="LANGFUSE_SECRET_KEY_REF", description=""
    )
    langfuse_tls_profile: str | None = Field(
        default=None, alias="LANGFUSE_TLS_PROFILE", description=""
    )
    langfuse_tls_profile_ref: str | None = Field(
        default=None, alias="LANGFUSE_TLS_PROFILE_REF", description=""
    )
    max_upload_size: int = Field(
        default=10485760, alias="MAX_UPLOAD_SIZE", description=""
    )
    a2a_max_file_part_bytes: int = Field(
        default=5_242_880,
        ge=1_024,
        le=33_554_432,
        alias="A2A_MAX_FILE_PART_BYTES",
        description="Largest decoded A2A file part, in bytes.",
    )
    a2a_max_request_media_bytes: int = Field(
        default=20_971_520,
        ge=1_024,
        le=134_217_728,
        alias="A2A_MAX_REQUEST_MEDIA_BYTES",
        description="Most decoded image bytes one A2A message may carry.",
    )
    a2a_max_image_parts: int = Field(
        default=4,
        ge=1,
        le=8,
        alias="A2A_MAX_IMAGE_PARTS",
        description="Most image parts one A2A message may carry.",
    )
    open_plans_per_person: int = Field(
        default=256,
        ge=16,
        le=4_096,
        alias="OPEN_PLANS_PER_PERSON",
        description="Plans of held calls that arbora keeps ready for one person at a time.",
    )
    a2a_runs_per_person_per_day: int = Field(
        default=1_000,
        ge=1,
        le=100_000,
        alias="A2A_RUNS_PER_PERSON_PER_DAY",
        description="New agent runs one signed-in person may start over A2A per day.",
    )
    a2a_runs_per_service_per_day: int = Field(
        default=1_000,
        ge=1,
        le=100_000,
        alias="A2A_RUNS_PER_SERVICE_PER_DAY",
        description="New agent runs one service identity may start over A2A per day.",
    )
    a2a_stream_buffer_events: int = Field(
        default=256,
        ge=8,
        le=4_096,
        alias="A2A_STREAM_BUFFER_EVENTS",
        description=(
            "Most events a caught-up A2A stream consumer may fall behind the "
            "log before it is cut with a final error frame."
        ),
    )
    contract_resource_max_bytes: int = Field(
        default=8_388_608,
        ge=1_024,
        le=67_108_864,
        alias="ARBORA_CONTRACT_RESOURCE_MAX_BYTES",
        description="Largest connector contract resource (manifest, ontology or seed) onboarding accepts, in bytes; a larger one refuses CONTRACT_RESOURCE_TOO_LARGE before any engine call.",
    )
    a2a_inline_media_max_bytes: int = Field(
        default=1_048_576,
        ge=1_024,
        le=33_554_432,
        alias="A2A_INLINE_MEDIA_MAX_BYTES",
        description="Largest decoded image an A2A part may carry inline; a larger one must be an upload reference.",
    )
    a2a_media_ref_ttl_seconds: int = Field(
        default=3_600,
        ge=60,
        le=604_800,
        alias="A2A_MEDIA_REF_TTL_SECONDS",
        description="How long an uploaded media reference stays valid, in seconds.",
    )
    fleet_pinned_cap: int = Field(
        default=32,
        alias="FLEET_PINNED_CAP",
        description="Maximum items one principal may keep pinned in a multiplexer session (ARBORA-FLEET-R059.1). The pinned cap is separate from the session cap of 64; pinned items count toward both. Validated 1..128 by the session state machine.",
    )
    mcp_basic_auth_password_ref: str | None = Field(
        default=None,
        alias="MCP_BASIC_AUTH_PASSWORD_REF",
        description="Runtime secret reference for outbound MCP HTTP Basic authentication.",
    )
    mcp_basic_auth_username: str | None = Field(
        default=None,
        alias="MCP_BASIC_AUTH_USERNAME",
        description="Runtime username for outbound MCP HTTP Basic authentication.",
    )
    mcp_bearer_token_file: str | None = Field(
        default=None,
        alias="MCP_BEARER_TOKEN_FILE",
        description="Local path to a mode-0600 file holding a bearer token an out-of-process daemon rotates (BUG-051, ``MCP_CLIENT_AUTH=rotating-file-bearer``). Read fresh on every outbound request; never cached across the file's lifetime.",
    )
    mcp_catalog_probe_ttl: float = Field(
        default=300.0,
        alias="MCP_CATALOG_PROBE_TTL",
        description="CONCEPT:MERISTEM-ECO.multiplexer.catalog-probe-ttl-staleness — fleet catalog-probe cache TTL. How long a cached fleet-probe result (``Multiplexer._probe_cache``) is served as fresh before it is reported ``stale`` and re-queued for a background re-probe. There is no correct universal default here — a...",
    )
    mcp_child_breaker_cooldown: float = Field(
        default=15.0,
        alias="MCP_CHILD_BREAKER_COOLDOWN",
        description="Seconds an open per-child circuit breaker waits before allowing a single half-open probe call; the probe's outcome closes or re-opens the circuit. Per-server override: ``breaker_cooldown``.",
    )
    mcp_child_breaker_threshold: int = Field(
        default=5,
        alias="MCP_CHILD_BREAKER_THRESHOLD",
        description="Consecutive transport failures/timeouts on one multiplexer child before its circuit breaker opens (fast, typed ``MCPChildCircuitOpenError`` instead of hammering a dead child). ``0`` disables the breaker. Per-server override: ``breaker_threshold``.",
    )
    mcp_child_max_concurrency: int = Field(
        default=8,
        alias="MCP_CHILD_MAX_CONCURRENCY",
        description="Maximum in-flight tool calls per multiplexer child server. Excess calls queue (bounded by ``MCP_CHILD_QUEUE_TIMEOUT``) instead of piling onto the child unbounded. Per-server override: the ``max_concurrency`` key on the server's ``mcp_config.json`` entry. The limit cannot be disabled.",
    )
    mcp_child_max_restarts: int = Field(
        default=5,
        alias="MCP_CHILD_MAX_RESTARTS",
        description="How many automatic restarts a crashed multiplexer child may consume within ``MCP_CHILD_RESTART_WINDOW`` before it is marked ``failed`` (calls then fail fast with the typed ``MCPChildUnavailableError`` instead of retry-looping forever). ``0`` disables auto-restart entirely.",
    )
    mcp_child_pool_size: int = Field(
        default=1,
        alias="MCP_CHILD_POOL_SIZE",
        description="Session-pool size for remote (streamable-http/SSE) multiplexer children: N independent connections per child, round-robin dispatched, enabling parallel in-flight calls. Default 1 preserves the historical one-connection resource profile. Stdio children are single-pipe and always keep exactly one...",
    )
    mcp_child_queue_timeout: float = Field(
        default=30.0,
        alias="MCP_CHILD_QUEUE_TIMEOUT",
        description="Seconds a tool call may wait for a free per-child concurrency slot before failing with the typed ``MCPChildBusyError`` (no silent hangs). Per-server override: the ``queue_timeout`` key on the server entry.",
    )
    mcp_child_restart_window: float = Field(
        default=300.0,
        alias="MCP_CHILD_RESTART_WINDOW",
        description="Sliding window (seconds) over which ``MCP_CHILD_MAX_RESTARTS`` is counted. Restarts older than the window are forgiven, so a child that crashes rarely keeps restarting indefinitely while a crash-looping child is parked as ``failed``.",
    )
    mcp_client_auth: Literal[
        "none", "oidc-client-credentials", "basic", "rotating-file-bearer"
    ] = Field(
        default="none",
        alias="MCP_CLIENT_AUTH",
        description="Outbound MCP child-auth mode. Enabled modes fail closed when incomplete. ``rotating-file-bearer`` (BUG-051) re-reads ``MCP_BEARER_TOKEN_FILE`` fresh on every outbound request instead of caching a bearer at connect time — for a token an out-of-process refresh daemon rotates on its own schedule.",
    )
    mcp_config: str | None = Field(default=None, alias="MCP_CONFIG", description="")
    arbora_engine_ready_timeout: float = Field(
        default=1500.0,
        alias="ARBORA_ENGINE_READY_TIMEOUT",
        description="Seconds serving start waits for the engine ``Health`` answer before it gives up (ARBORA-FLEET-R062). A slow engine delays readiness instead of exiting the process; keep it inside the deployment startup-probe budget.",
    )
    mcp_dynamic_discovery_timeout: float = Field(
        default=5.0,
        alias="MCP_DYNAMIC_DISCOVERY_TIMEOUT",
        description="Wall-clock budget for an interactive fleet capability lookup. The fleet can contain hundreds of independently deployed MCP servers. A first-use discovery must return partial, explicitly-unavailable results rather than make an interactive Arbora request wait for every endpoint's per-server probe...",
    )
    mcp_dynamic_top_k: int = Field(
        default=8,
        alias="MCP_DYNAMIC_TOP_K",
        description="Default number of ranked tool candidates ``find_tools`` returns when the caller does not specify ``top_k``. Kept small so the discovery result is itself cheap to read; callers can request more explicitly.",
    )
    mcp_fleet_secret_refs: dict[str, str] = Field(
        default_factory=lambda: {},
        alias="MCP_FLEET_SECRET_REFS",
        description="Neutral MCP fleet alias to runtime secret-reference mapping. Persistent child catalogs retain ``env://ALIAS`` values. At the child boundary, a directly projected alias wins; this mapping is consulted only when that alias is unavailable. Values must be ``env://``, ``vault://``, or ``secret://``...",
    )
    fleet_always_ask: dict[str, Literal["all", "changes"]] = Field(
        default_factory=lambda: {},
        alias="FLEET_ALWAYS_ASK",
        description='Servers that administer access, secrets or hosts, by registered name (ARBORA-OPS-R918.28), for example ``{"<server>": "all"}``. ``all``: a person approves each call, reads too. ``changes``: each call that the tool does not declare as a read. A stored approval rule decides who approves and never lifts the question.',
    )
    fleet_payment_servers: list[str] = Field(
        default_factory=lambda: [],
        alias="FLEET_PAYMENT_SERVERS",
        description="Servers that move money, by registered name (ARBORA-OPS-R918.72). arbora knows most of them by what they declare; name one here that declares nothing. Each call to it that is no read counts as a payment: a signed-in person approves it with a second factor, and without sign-in it is refused.",
    )
    capability_providers: dict[str, str] = Field(
        default_factory=lambda: {},
        alias="CAPABILITY_PROVIDERS",
        description='The operator\'s chosen provider server per sensitive capability (ARBORA-FLEET-R126), for example ``{"secrets.set": "<server>"}``. A capability that writes, moves money or carries a credential never binds by a connector\'s own priority: one admitted provider binds; several answer AMBIGUOUS_PROVIDER until a choice is set here. A choice naming a connector that is removed or not admitted is ignored.',
    )
    mcp_http_allowed_private_hosts: list[str] = Field(
        default_factory=lambda: [],
        alias="MCP_HTTP_ALLOWED_PRIVATE_HOSTS",
        description="Exact private hostnames permitted for DNS-pinned remote MCP children.",
    )
    mcp_jwt_audience: str | None = Field(
        default=None, alias="FASTMCP_SERVER_AUTH_JWT_AUDIENCE", description=""
    )
    mcp_jwt_issuer: str | None = Field(
        default=None, alias="FASTMCP_SERVER_AUTH_JWT_ISSUER", description=""
    )
    mcp_stdio_prohibited: bool | None = Field(
        default=None,
        alias="MCP_STDIO_PROHIBITED",
        description="Prohibit spawning stdio-transport MCP children in THIS process. Unset, a process that serves a network transport with sign-in starts only the commands of installed connectors from the operator's fleet file, and every other process starts approved commands; ``false`` allows approved commands there too, ``true`` starts none. A stdio child is a subprocess spawned inside the calling process itself (not a network peer) -- a deployment that fans out across the whole MCP catalog (e.g....",
    )
    mcp_url: str | None = Field(default=None, alias="MCP_URL", description="")
    memento_raw_encryption_key_ref: str | None = Field(
        default=None,
        alias="MEMENTO_RAW_ENCRYPTION_KEY_REF",
        description="Secrets-backend reference for the Memento raw-retention encryption key.",
    )
    memento_raw_retention_enabled: bool = Field(
        default=False,
        alias="MEMENTO_RAW_RETENTION_ENABLED",
        description="Opt in to encrypted raw Memento retention; disabled by default.",
    )
    memento_raw_retention_policy: str = Field(
        default="",
        alias="MEMENTO_RAW_RETENTION_POLICY",
        description="Must equal the supported versioned approval token before raw retention is allowed.",
    )
    messaging_alert_intake_allow_remote: bool = Field(
        default=False, alias="MESSAGING_ALERT_INTAKE_ALLOW_REMOTE", description=""
    )
    messaging_alert_intake_host: str = Field(
        default="127.0.0.1", alias="MESSAGING_ALERT_INTAKE_HOST", description=""
    )
    messaging_alert_intake_port: int | None = Field(
        default=None, alias="MESSAGING_ALERT_INTAKE_PORT", description=""
    )
    messaging_alert_intake_token_ref: str | None = Field(
        default=None, alias="MESSAGING_ALERT_INTAKE_TOKEN_REF", description=""
    )
    messaging_intake_enabled: Any = Field(
        default=False,
        alias="MESSAGING_INTAKE_ENABLED",
        description="Explicit deployment intent for embedded inbound messaging intake. Credentials alone never grant polling ownership. Only the designated deployment request container may set this to ``true``; all other clients remain outbound-capable with the fail-closed default. Environment values are...",
    )
    model_http_allowed_private_hosts: list[str] = Field(
        default_factory=lambda: [],
        alias="MODEL_HTTP_ALLOWED_PRIVATE_HOSTS",
        description="Exact runtime-configured private/loopback hosts that model clients may reach through the DNS-pinned transport. Empty denies private model egress; public HTTPS providers remain available. Values are never emitted by doctor, logs, traces, graph records, or public APIs.",
    )
    model_registry_path: str | None = Field(
        default=None,
        alias="MODEL_REGISTRY_PATH",
        description="Path to a YAML or JSON file defining the model registry.",
    )
    model_tls_profile: str | None = Field(
        default=None, alias="MODEL_TLS_PROFILE", description=""
    )
    model_tls_profile_ref: str | None = Field(
        default=None, alias="MODEL_TLS_PROFILE_REF", description=""
    )
    oauth2_token_tls_profile: str | None = Field(
        default=None, alias="OAUTH2_TOKEN_TLS_PROFILE", description=""
    )
    oauth2_token_tls_profile_ref: str | None = Field(
        default=None, alias="OAUTH2_TOKEN_TLS_PROFILE_REF", description=""
    )
    oidc_audience: str | None = Field(
        default=None,
        alias="OIDC_AUDIENCE",
        description="Exact audience requested for outbound MCP child credentials.",
    )
    oidc_client_id: str | None = Field(
        default=None,
        alias="OIDC_CLIENT_ID",
        description="OAuth 2.0 client ID registered with the Identity Provider.",
    )
    oidc_client_secret_ref: str | None = Field(
        default=None,
        alias="OIDC_CLIENT_SECRET_REF",
        description="Runtime secret reference for the OAuth 2.0 client secret.",
    )
    oidc_config_url: str | None = Field(
        default=None,
        alias="OIDC_CONFIG_URL",
        description="OIDC discovery URL (e.g. https://idp.example.com/.well-known/openid-configuration). Works with any OIDC-compliant Identity Provider.",
    )
    oidc_issuer: str | None = Field(
        default=None,
        alias="OIDC_ISSUER",
        description="Explicit issuer used for provider-neutral token-endpoint discovery.",
    )
    oidc_token_url: str | None = Field(
        default=None,
        alias="OIDC_TOKEN_URL",
        description="Explicit token endpoint; when absent, discovery uses ``OIDC_ISSUER``.",
    )
    openai_tts_url: str | None = Field(
        default=None, alias="OPENAI_TTS_URL", description=""
    )
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_ENDPOINT", description=""
    )
    otel_exporter_otlp_headers_ref: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_HEADERS_REF", description=""
    )
    otel_exporter_otlp_public_key_ref: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_PUBLIC_KEY_REF", description=""
    )
    otel_exporter_otlp_secret_key_ref: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_SECRET_KEY_REF", description=""
    )
    otel_tls_profile: str | None = Field(
        default=None, alias="OTEL_TLS_PROFILE", description=""
    )
    otel_tls_profile_ref: str | None = Field(
        default=None, alias="OTEL_TLS_PROFILE_REF", description=""
    )
    permissions_signing_key_ref: str | None = Field(
        default=None,
        alias="PERMISSIONS_SIGNING_KEY_REF",
        description="Runtime secret reference for stable agent-identity HMAC authority (CONCEPT:MERISTEM-OS.state.cognitive-scheduler-preemption). Optional: when unset, governed execution self-provisions a durable, deployment- shared signing key into the engine's durable secret store (idempotent, atomic create-if-absent)....",
    )
    port: int = Field(default=9000, alias="PORT", description="")
    provider_configs: Any = Field(
        default_factory=lambda: {},
        alias="PROVIDER_CONFIGS",
        description="Deployment-owned, reference-only external provider profiles. Provider packages select a neutral profile and resolve it at their runtime boundary. The durable document never contains endpoint values, credentials, certificate material, personalized paths, or customized provider schemas.",
    )
    reactions: str = Field(default="1", alias="REACTIONS", description="")
    role_routing: Any = Field(
        default_factory=lambda: {},
        alias="MODEL_ROLE_ROUTING",
        description="CONCEPT:MERISTEM-ORCH.routing.optional-role-override — optional role→{tier,tags} overrides for planner/generator/ learner/judge model selection. Empty roles fall back to the built-in default map in `models/model_registry.py`. Merged into the active registry when no registry-level override is present.",
    )
    sd35_url: str | None = Field(default=None, alias="SD35_URL", description="")
    secrets_backend: Literal["engine", "vault"] = Field(
        default="engine",
        alias="SECRETS_BACKEND",
        description="Secrets storage backend: encrypted engine storage (default) or Vault.",
    )
    seed: int | None = Field(default=None, alias="SEED", description="")
    sensitive_tool_patterns: list[str] = Field(
        default_factory=lambda: [
            ".*delete.*",
            ".*remove.*",
            ".*rm_.*",
            ".*rmdir.*",
            ".*drop.*",
            ".*truncate.*",
            ".*prune.*",
            ".*kill.*",
            ".*terminate.*",
            ".*reboot.*",
            ".*shutdown.*",
            ".*install.*",
            ".*uninstall.*",
            ".*redeploy.*",
            ".*bump.*",
            ".*create.*",
            ".*add.*",
            ".*post.*",
            ".*put.*",
            ".*insert.*",
            ".*upload.*",
            ".*ingest.*",
            ".*write.*",
            ".*update.*",
            ".*patch.*",
            ".*set.*",
            ".*reset.*",
            ".*clear.*",
            ".*revert.*",
            ".*replace.*",
            ".*rename.*",
            ".*move.*",
            ".*rotate.*",
            ".*start.*",
            ".*stop.*",
            ".*restart.*",
            ".*pause.*",
            ".*unpause.*",
            ".*execute.*",
            ".*shell.*",
            ".*run_shell.*",
            ".*run_command.*",
            ".*run_script.*",
            ".*run_code.*",
            ".*git_.*",
            ".*clone.*",
            ".*pull.*",
            ".*maintain.*",
            ".*setup.*",
            ".*build.*",
            ".*validate.*",
            ".*sync.*",
            ".*enable.*",
            ".*disable.*",
            ".*activate.*",
            ".*approve.*",
            ".*graphql.*",
            ".*mutation.*",
            ".*http.*",
            ".*eval.*",
            ".*exec.*",
            ".*compile.*",
            ".*socket.*",
            ".*connect.*",
            ".*os\\..*",
            ".*subprocess\\..*",
            ".*shutil\\..*",
        ],
        alias="SENSITIVE_TOOL_PATTERNS",
        description="",
    )
    skill_cert_arbora_command: list[str] = Field(
        default_factory=lambda: [], alias="SKILL_CERT_ARBORA_COMMAND", description=""
    )
    skill_cert_arbora_endpoint: str | None = Field(
        default=None, alias="SKILL_CERT_ARBORA_ENDPOINT", description=""
    )
    skill_cert_identity_authority_mode: Literal["ephemeral-https-loopback"] = Field(
        default="ephemeral-https-loopback",
        alias="SKILL_CERT_IDENTITY_AUTHORITY_MODE",
        description="Current exact certification owns one verified HTTPS loopback authority.",
    )
    skill_cert_promotion_evidence: str | None = Field(
        default=None, alias="SKILL_CERT_PROMOTION_EVIDENCE", description=""
    )
    skill_cert_release_spec: str | None = Field(
        default=None, alias="SKILL_CERT_RELEASE_SPEC", description=""
    )
    skill_cert_runtime_configuration: str | None = Field(
        default=None, alias="SKILL_CERT_RUNTIME_CONFIGURATION", description=""
    )
    skill_cert_runtime_profile: str | None = Field(
        default=None, alias="SKILL_CERT_RUNTIME_PROFILE", description=""
    )
    skill_validation_evidence_signer_command: list[str] = Field(
        default_factory=lambda: [],
        alias="SKILL_VALIDATION_EVIDENCE_SIGNER_COMMAND",
        description="",
    )
    skill_validation_evidence_verifier_command: list[str] = Field(
        default_factory=lambda: [],
        alias="SKILL_VALIDATION_EVIDENCE_VERIFIER_COMMAND",
        description="",
    )
    source_http_allow_browser_fetch: bool = Field(
        default=False, alias="SOURCE_HTTP_ALLOW_BROWSER_FETCH", description=""
    )
    source_http_allowed_private_hosts: list[str] = Field(
        default_factory=lambda: [],
        alias="SOURCE_HTTP_ALLOWED_PRIVATE_HOSTS",
        description="",
    )
    source_http_allowed_redirect_hosts: list[str] = Field(
        default_factory=lambda: [],
        alias="SOURCE_HTTP_ALLOWED_REDIRECT_HOSTS",
        description="",
    )
    source_http_max_redirects: int = Field(
        default=3, alias="SOURCE_HTTP_MAX_REDIRECTS", description=""
    )
    source_http_max_response_bytes: int = Field(
        default=10485760, alias="SOURCE_HTTP_MAX_RESPONSE_BYTES", description=""
    )
    sparql_max_result_bytes: int = Field(
        default=67108864,
        ge=65536,
        le=1073741824,
        alias="SPARQL_MAX_RESULT_BYTES",
        description="Largest serialized answer of the SPARQL 1.1 Protocol endpoint (ARBORA-OPS-R857.1); a larger answer is refused, never truncated.",
    )
    spark_runner_endpoint: str = Field(
        default="",
        alias="SPARK_RUNNER_ENDPOINT",
        description="Spark driver pod's Spark UI endpoint (``services/spark``, Deployment name ``spark-runner``) -- an exec-driven job runner (``kubectl exec ... spark-sql.sh``), not a standalone Spark cluster with a submission API. The UI listener is disabled between jobs (``spark.ui.enabled=false``), so an...",
    )
    svd_url: str | None = Field(default=None, alias="SVD_URL", description="")
    timeout: float = Field(default=3600.0, alias="TIMEOUT", description="")
    tls_ca_bundle_ref: str | None = Field(
        default=None, alias="TLS_CA_BUNDLE_REF", description=""
    )
    tls_client_cert_ref: str | None = Field(
        default=None, alias="TLS_CLIENT_CERT_REF", description=""
    )
    tls_client_key_password_ref: str | None = Field(
        default=None, alias="TLS_CLIENT_KEY_PASSWORD_REF", description=""
    )
    tls_client_key_ref: str | None = Field(
        default=None, alias="TLS_CLIENT_KEY_REF", description=""
    )
    tls_profile: str | None = Field(default=None, alias="TLS_PROFILE", description="")
    tls_profile_ref: str | None = Field(
        default=None, alias="TLS_PROFILE_REF", description=""
    )
    tls_profiles_ref: str | None = Field(
        default=None, alias="TLS_PROFILES_REF", description=""
    )
    tls_proxy_url_ref: str | None = Field(
        default=None, alias="TLS_PROXY_URL_REF", description=""
    )
    tool_guard_mode: Literal["on", "strict"] = Field(
        default="strict", alias="TOOL_GUARD_MODE", description=""
    )
    trace_export_enabled: bool = Field(
        default=False,
        alias="TRACE_EXPORT_ENABLED",
        description="Enable trace export; the exporter endpoint/credentials remain runtime config.",
    )
    trino_endpoint: str = Field(
        default="",
        alias="TRINO_ENDPOINT",
        description="TLS Trino coordinator endpoint (``services/trino``) with the Iceberg REST connector pointed at Lakekeeper. Authenticated query composition rejects an explicit cleartext HTTP endpoint rather than downgrading transport security.",
    )
    whisper_url: str | None = Field(default=None, alias="WHISPER_URL", description="")
    xtts_url: str | None = Field(default=None, alias="XTTS_URL", description="")

    @field_validator("*", mode="before")
    @classmethod
    def _parse_structured(cls, value: Any, info: Any) -> Any:
        field = cls.model_fields.get(info.field_name)
        if field is None or not isinstance(value, str):
            return value
        return _structured_text(field.annotation, value)

    @model_validator(mode="after")
    def _resolve_embedding_role_refs(self) -> ArboraConfig:
        """Replace ``inventory://<kind>/<role>`` base URLs with the serving endpoint (ARBORA-DEPLOY-R604.5)."""
        from arbora.core.service_endpoints import resolve_model_role_refs

        if isinstance(self.embedding_models, list):
            self.embedding_models = resolve_model_role_refs(
                self.embedding_models, self.infra_inventory_path
            )
        return self

    def __init__(self, **values: Any) -> None:
        if not values:
            values = _environment_values()
        # Empty text is an unset setting, as in the environment.
        super().__init__(**{key: value for key, value in values.items() if value != ""})


def _environment_values() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for info in ArboraConfig.model_fields.values():
        alias = str(info.alias)
        raw = read_text(alias)
        if raw is not None and raw != "":
            out[alias] = raw
    return out


@cache
def _adapter(name: str) -> TypeAdapter[Any]:
    return TypeAdapter(ArboraConfig.model_fields[name].annotation or Any)


def _structured_origins(annotation: Any) -> set[Any]:
    """The container origins (``list``/``dict``/``Any``) a field annotation admits."""
    from typing import get_args, get_origin

    if annotation is Any:
        return {Any}
    origins = {get_origin(annotation)} | {
        get_origin(arg) for arg in get_args(annotation)
    }
    if annotation in (list, dict):
        origins.add(annotation)
    return origins & {list, dict}


def _structured_text(annotation: Any, raw: str) -> Any:
    """Decode one environment or ``config.json`` string for a structured field.

    The configuration document holds flat scalars only, so list and mapping
    settings (and ``Any`` fields) arrive as JSON text. JSON text is decoded; a
    list setting also accepts comma-separated text. Scalar fields and text that
    is not JSON are returned unchanged for the field's own validation.
    """
    origins = _structured_origins(annotation)
    if not origins:
        return raw
    if raw.strip()[:1] in "[{":
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    if list in origins and Any not in origins:
        # A list setting is documented as a JSON list or comma-separated text;
        # plain text used to fail validation and silently read as unset.
        return csv_values(raw)
    return raw


def read_field(name: str) -> Any:
    """Read one :class:`ArboraConfig` field from the environment now."""
    info = ArboraConfig.model_fields[name]
    raw = read_text(str(info.alias))
    if raw is None or raw == "":
        return info.get_default(call_default_factory=True)
    value = _structured_text(info.annotation, raw)
    if name in {"task_plan", "run_bounds", "tree_budget", "tree_budget_max"}:
        # Explicit invalid authority configuration must never silently disable itself.
        return getattr(ArboraConfig(**{name: value}), name)
    try:
        return _adapter(name).validate_python(value)
    except ValueError:
        return info.get_default(call_default_factory=True)


def read_field_text(alias: str, text: str) -> Any:
    """Validate one setting's text by its environment name; raises ``ValueError``."""
    name = next(n for n, i in ArboraConfig.model_fields.items() if i.alias == alias)
    info = ArboraConfig.model_fields[name]
    return _adapter(name).validate_python(_structured_text(info.annotation, text))


class RuntimeConfig:
    """Attribute view over :class:`ArboraConfig` that reads at call time (ARBORA-HOST-R039.11).

    The ``config`` field of the host context. An attribute set on the view (a test
    override) wins until it is deleted; each view owns its overrides and its lock.
    """

    def __init__(self) -> None:
        object.__setattr__(self, "_overrides", {})
        object.__setattr__(self, "_lock", threading.Lock())
        object.__setattr__(self, "_write_lock", threading.Lock())
        object.__setattr__(self, "_owned", {})
        object.__setattr__(self, "_owned_lock", threading.RLock())

    def __getattr__(self, name: str) -> Any:
        overrides = object.__getattribute__(self, "_overrides")
        with object.__getattribute__(self, "_lock"):
            if name in overrides:
                return overrides[name]
        if name in ArboraConfig.model_fields:
            return read_field(name)
        raise AttributeError(name)

    def __setattr__(self, name: str, value: Any) -> None:
        with self._lock:
            self._overrides[name] = value

    def __delattr__(self, name: str) -> None:
        with self._lock:
            self._overrides.pop(name, None)

    def owned(self, name: str, build: Callable[[], Any]) -> Any:
        """The object this view owns under ``name``, built once by ``build``.

        A build that raises stores nothing, so the next call builds again.
        """
        with self._owned_lock:
            if name not in self._owned:
                self._owned[name] = build()
            return self._owned[name]

    def declared_value(self, key: str) -> Any:
        """One setting by its environment name: an override, else the declared field.

        A key that is no declared field reads the environment as text.
        """
        name = key.lower()
        with self._lock:
            if name in self._overrides:
                return self._overrides[name]
        for field_name, info in ArboraConfig.model_fields.items():
            if info.alias == key:
                return getattr(self, field_name)
        return read_env(key)

    def save_item(self, key: str, value: Any) -> str:
        """Persist one setting to ``config.json`` and the live environment.

        Returns the environment key. A credential-shaped key must hold a secret
        reference. The file is written atomically with mode ``0600``.
        """
        env_key = key.upper()
        _check_secret_policy(env_key, value)
        target = _config_file()
        with self._write_lock:
            target.parent.mkdir(parents=True, exist_ok=True)
            document: dict[str, Any] = {}
            if target.is_file():
                loaded = json.loads(target.read_text(encoding="utf-8") or "{}")
                if not isinstance(loaded, dict):
                    raise ValueError(f"{target} must hold a JSON object")
                document = loaded
            if value is None:
                document.pop(env_key, None)
                unset_env(env_key)
            else:
                # config.json holds flat scalars; a list or mapping is JSON text.
                stored = (
                    json.dumps(value, sort_keys=True, separators=(",", ":"))
                    if isinstance(value, list | tuple | dict)
                    else value
                )
                document[env_key] = stored
                write_env(
                    env_key, stored if isinstance(stored, str) else json.dumps(stored)
                )
            write_private_mapping(target, document)
        return env_key


#: The typed, declared settings (alias to field), read by the environment manifest.
CONFIG_FIELDS = MappingProxyType(ArboraConfig.model_fields)


def _config_file() -> Path:
    return config_dir() / _CONFIG_FILE


def load_config(*, reload: bool = False) -> Path | None:
    """Project ``config.json`` into the process environment (set values win)."""
    from scion_sdk.config import load_config as _sdk_load

    target = platform_config_file(_CONFIG_FILE)
    return _sdk_load(target, reload=reload) if target.is_file() else None


def read_config_document(path: Path) -> dict[str, str]:
    """Read ``config.json`` exactly as :func:`load_config` projects it.

    Returns the key/value text the runtime would place in the environment.
    Raises the loader's ``ConfigurationError`` for a document it refuses (not
    a flat JSON object of scalars, or a credential value instead of a
    reference).
    """
    # The SDK's one document reader; load_config applies the same function.
    from scion_sdk.config import read_document

    return read_document(Path(path))


def config_from_document(document: Mapping[str, str]) -> ArboraConfig:
    """The :class:`ArboraConfig` the runtime builds from a loaded document."""
    return ArboraConfig(**document)


def _check_secret_policy(env_key: str, value: Any) -> None:
    if env_key.endswith(_CREDENTIAL_SUFFIXES) and not (
        isinstance(value, str) and value.startswith(_REFERENCE_SCHEMES)
    ):
        raise ValueError(
            f"configuration key {env_key} must hold a secret reference, not a value"
        )


def write_private_mapping(path: Path, document: dict[str, Any]) -> None:
    """Write ``document`` as JSON to ``path`` atomically with mode ``0600``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
    os.replace(temp, path)


def plaintext_secret_keys(document: dict[str, Any]) -> list[str]:
    """Names of credential-shaped keys in ``document`` that hold a value, not a reference."""
    return sorted(
        str(key)
        for key, value in document.items()
        if credential_shaped(str(key))
        and value not in (None, "")
        and not (isinstance(value, str) and value.startswith(_REFERENCE_SCHEMES))
    )


_PRODUCTION_PROFILES = frozenset({"prod", "production"})


def is_production_profile(profile: str | None = None) -> bool:
    """True when ``profile`` (default ``APP_PROFILE``) names production."""
    value = read_env("APP_PROFILE", "") if profile is None else profile
    return str(value or "").strip().lower() in _PRODUCTION_PROFILES
