"""Tests for the arbora host deployment config generator / validator."""

from __future__ import annotations

import json
import os

import pytest

from arbora.core.settings import ArboraConfig
from arbora.deployment import (
    PROFILES,
    config_doctor,
    config_reference,
    generate_config,
    write_config,
)


# ── generation ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("profile", PROFILES)
def test_generate_config_is_complete(profile):
    cfg = generate_config(profile)
    # The whole settings surface is present.
    assert len(cfg) >= len(ArboraConfig.model_fields)
    assert "GRAPH_" + "BACKEND" not in cfg
    assert "GRAPH_" + "AUTHORITY" not in cfg


def test_generate_config_profile_presets():
    tiny = generate_config("tiny")
    snp = generate_config("single-node-prod")
    ent = generate_config("enterprise")
    assert tiny["DEPLOYMENT_PROFILE"] == "tiny"
    assert snp["DEPLOYMENT_PROFILE"] == "single-node-prod"
    assert ent["DEPLOYMENT_PROFILE"] == "enterprise"
    # genesis.yaml's engine_topology axis (unified-binary-program.md W-E), mirrored
    # as a declared-default passthrough (see _ENGINE_TOPOLOGY_DEFAULTS) — no runtime
    # switch reads this yet (W-A).
    assert tiny["ENGINE_TOPOLOGY"] == "unified-in-process"
    assert snp["ENGINE_TOPOLOGY"] == "unified-in-process"
    assert ent["ENGINE_TOPOLOGY"] == "out-of-process-shared"
    assert not tiny.get("GRAPH_DB_CONNECTION_PROFILE_REF")  # zero-infra
    assert "GRAPH_DB_CONNECTION_PROFILE_REF" in snp
    assert snp["GRAPH_SERVICE_ENDPOINTS"] == "[]"
    assert "STATE_DB_URI" in ent
    assert ent["TASK_QUEUE_BACKEND"] == "kafka"
    assert ent["GRAPH_SERVICE_ENDPOINTS"] == "[]"
    for production in (snp, ent):
        assert "KG_BRAIN_ENFORCE" not in production
        assert "KG_GRAPH_SESSION_REQUIRED" not in production
        assert production["AUTH_JWT_JWKS_URI"] == ""
        assert production["AUTH_JWT_ISSUER"] == ""
        assert production["AUTH_JWT_AUDIENCE"] == ""
        assert production["KG_POLICY_VERSION"] == "baseline-v1"
        assert production["MEDULLA_MAX_RESIDENT_GRAPHS"] == 1024
        assert production["MEDULLA_LAZY_OPEN_PAGE_SIZE"] == 4096
        assert production["MEDULLA_MAX_NODES_PER_GRAPH"] == 250000
        assert production["ENABLE_OTEL"] is True
        assert production["LANGFUSE_MCP_ENABLED"] is True
        assert production["TRACE_EXPORT_ENABLED"] is True
        assert production["KG_LOOP"] is True
        assert production["KG_OPTIMIZATION_ENABLED"] is True
        assert production["KG_FAILURE_EVOLUTION"] is True
        assert production["KG_LOOP_MINE_DISCOVERY"] is True
        assert production["KG_LOOP_BELIEF_REVISION"] is True
        assert production["KG_LOOP_INSIGHT_VALIDATION"] is True
        assert production["KG_LOOP_TRACE_MINING"] is True
        assert production["LANGFUSE_CAPTURE_CONTENT"] is False
        assert production["KG_FAILURE_REGRESSION_DATASET"] is False
        assert production["KG_GOLDEN_AUTO_MERGE"] is False
        assert production["KG_AGENT_AUTO_APPLY"] is False
        assert production["KG_LOOP_AUTO_DEVELOP"] is False
        assert production["KG_LOOP_ALLOW_HOST_VALIDATION"] is False
        assert production["KG_INSIGHT_AUTONOMY"] is False


@pytest.mark.parametrize("profile", PROFILES)
def test_generate_config_roundtrips_through_agent_config(profile):
    from arbora.core.settings import ArboraConfig as AgentConfig

    generated = generate_config(profile)
    parsed = AgentConfig(**generated)
    assert parsed.secrets_backend == generated["SECRETS_BACKEND"]
    assert (
        parsed.model_dump(by_alias=True)["SECRETS_BACKEND"]
        == generated["SECRETS_BACKEND"]
    )


def test_generate_config_redacts_populated_secrets():
    from arbora.core.secret_names import is_secret_name

    cfg = generate_config("enterprise")
    # No populated credential survives (None/"" are acceptable placeholders).
    for key, val in cfg.items():
        if is_secret_name(key):
            assert val in (None, ""), f"{key} not redacted: {val!r}"
    # Non-credential config keys with 'SECRET' in the name are NOT clobbered.
    assert cfg["SECRETS_BACKEND"] == "vault"
    assert cfg["SECRETS_VAULT_URL"]  # preset URL preserved


def test_generate_config_ignores_live_settings_and_sanitizes_nested_material(
    monkeypatch,
):
    private_material = "private-nested-material"
    private_endpoint = "https://private-host.invalid/v1"
    monkeypatch.setenv(
        "CHAT_MODELS",
        json.dumps(
            [
                {
                    "id": "ambient-model",
                    "provider": "openai",
                    "base_url": private_endpoint,
                    "api_key": private_material,
                    "headers": {"Authorization": private_material},
                }
            ]
        ),
    )
    from arbora.deployment.config_generator import (
        _sanitize_generated_value,
    )

    generated = generate_config("tiny")
    sanitized = _sanitize_generated_value(
        {
            "models": [
                {
                    "api_key": "env://RAW_MODEL_API_KEY",
                    "api_key_ref": "env://MODEL_API_KEY",
                    "oauth2": {"client_secret": "env://MODEL_CLIENT_SECRET"},
                    "headers": {"Authorization": private_material},
                    "headers_ref": "env://MODEL_HEADERS",
                }
            ]
        }
    )
    rendered = json.dumps({"generated": generated, "sanitized": sanitized})

    assert private_material not in rendered
    assert private_endpoint not in rendered
    assert sanitized["models"][0]["api_key"] == ""
    assert sanitized["models"][0]["api_key_ref"] == "env://MODEL_API_KEY"
    assert sanitized["models"][0]["headers"] == {}
    assert sanitized["models"][0]["headers_ref"] == "env://MODEL_HEADERS"
    assert (
        sanitized["models"][0]["oauth2"]["client_secret"] == "env://MODEL_CLIENT_SECRET"
    )


def test_generate_config_unknown_profile():
    with pytest.raises(ValueError):
        generate_config("bogus")


def test_write_config_roundtrips(tmp_path):
    out = tmp_path / "config.json"
    res = write_config("single-node-prod", out)
    assert res["status"] == "success"
    assert res["destination"] == "explicit"
    assert "path" not in res
    assert str(tmp_path) not in json.dumps(res)
    assert res["keys"] >= len(ArboraConfig.model_fields)
    loaded = json.loads(out.read_text())
    assert (
        loaded["GRAPH_DB_CONNECTION_PROFILE_REF"]
        == generate_config("single-node-prod")["GRAPH_DB_CONNECTION_PROFILE_REF"]
    )


def test_write_config_default_uses_active_config_root_without_returning_path(
    tmp_path,
    monkeypatch,
):
    root = tmp_path / "active-root"
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(root))

    result = write_config("tiny")

    assert (root / "config.json").is_file()
    assert result["destination"] == "xdg"
    assert str(root) not in json.dumps(result)


# ── reference ──────────────────────────────────────────────────────────────
def test_config_reference_groups_all_fields():
    ref = config_reference()
    total = sum(len(s["fields"]) for s in ref)
    assert total == len(ArboraConfig.model_fields)  # every field appears exactly once
    # A known field is grouped and carries env + type.
    flat = {f["env"]: f for s in ref for f in s["fields"]}
    assert "AUTH_JWT_AUDIENCE" in flat
    assert flat["AUTH_JWT_AUDIENCE"]["type"]
    assert "GRAPH_" + "BACKEND" not in flat
    assert "GRAPH_" + "AUTHORITY" not in flat


def test_config_reference_includes_memento_privacy_policy():
    flat = {f["env"]: f for s in config_reference() for f in s["fields"]}
    assert flat["MEMENTO_RAW_RETENTION_ENABLED"]["default"] is False
    assert "MEMENTO_RAW_RETENTION_POLICY" in flat
    assert "MEMENTO_RAW_ENCRYPTION_KEY_REF" in flat


def test_config_reference_exposes_dispatch_lease_recovery_controls():
    flat = {f["env"]: f for s in config_reference() for f in s["fields"]}
    assert flat["AGENT_DISPATCH_CLAIM_TTL_S"]["default"] == 120.0
    assert flat["AGENT_DISPATCH_RENEW_INTERVAL_S"]["default"] == 30.0


# ── doctor ─────────────────────────────────────────────────────────────────
def test_doctor_tiny_healthy(tmp_path):
    out = tmp_path / "c.json"
    write_config("tiny", out)
    rep = config_doctor("tiny", out)
    assert rep["status"] == "success"
    assert rep["healthy"] is True
    lease = next(c for c in rep["checks"] if c["check"] == "dispatch_lease_recovery")
    assert lease["ok"] is True
    assert lease["renew_interval_seconds"] < lease["claim_ttl_seconds"] <= 300.0


@pytest.mark.parametrize(
    ("profile", "expected_topology"),
    [
        ("tiny", "unified-in-process"),
        ("single-node-prod", "unified-in-process"),
        ("enterprise", "out-of-process-shared"),
    ],
)
def test_doctor_reports_declared_engine_topology(tmp_path, profile, expected_topology):
    # Informational only — genesis.yaml's engine_topology axis has no runtime
    # switch yet (unified-binary-program.md W-A), so this check always passes; it
    # exists so a generated config.json and genesis.yaml can never silently
    # disagree on the declared per-profile default.
    out = tmp_path / "c.json"
    write_config(profile, out)
    rep = config_doctor(profile, out)
    topology = next(c for c in rep["checks"] if c["check"] == "engine_topology")
    assert topology == {
        "check": "engine_topology",
        "ok": True,
        "declared_default": expected_topology,
        "wired": False,
    }


def test_secret_reference_inventory_covers_nested_and_secret_scheme(monkeypatch):
    from arbora.deployment.config_generator import _unresolved_secret_refs

    class _Secrets:
        def resolve_ref(self, reference):
            return "resolved" if reference.endswith("RESOLVED") else None

    monkeypatch.setattr(
        "arbora.security.secrets.create_secrets_client",
        lambda: _Secrets(),
    )
    monkeypatch.setenv("TEST_RESOLVED", "runtime-material")
    unresolved = _unresolved_secret_refs(
        {
            "top": "env://TEST_RESOLVED",
            "models": [
                {"oauth2": {"client_secret": "env://TEST_NESTED_MISSING"}},
                {"profile": "secret://runtime/profile"},
            ],
        }
    )

    assert unresolved == ["unresolved", "unresolved"]
    assert all(marker == "unresolved" for marker in unresolved)


def test_env_only_secret_inventory_never_constructs_durable_backend(monkeypatch):
    from arbora.deployment.config_generator import _unresolved_secret_refs

    calls = 0

    def forbidden_backend():
        nonlocal calls
        calls += 1
        raise AssertionError("env-only inventory must not construct a backend")

    monkeypatch.setattr(
        "arbora.security.secrets.create_secrets_client",
        forbidden_backend,
    )
    monkeypatch.setenv("TEST_ENV_ONLY_RESOLVED", "runtime-material")

    unresolved = _unresolved_secret_refs(
        {
            "resolved": "env://TEST_ENV_ONLY_RESOLVED",
            "missing": "env://TEST_ENV_ONLY_MISSING",
        }
    )

    assert unresolved == ["unresolved"]
    assert calls == 0


# ── secret_reference_scheme_counts (SECRETS_BACKEND scheme/backend gate) ────


def test_secret_reference_scheme_counts_buckets_by_scheme():
    from arbora.deployment.config_generator import (
        secret_reference_scheme_counts,
    )

    counts = secret_reference_scheme_counts(
        {
            "top": "vault://apps/gitlab/token",
            "nested": [
                {"oauth2": {"client_secret": "secret://identity/client-secret"}},
                {"other": "env://SOME_TOKEN"},
            ],
            "duplicate": "vault://apps/gitlab/token",
            "not_a_ref": "just a plain string",
            "number": 42,
        }
    )

    assert counts == {"env": 1, "vault": 1, "secret": 1}


def test_secret_reference_scheme_counts_empty_when_no_references():
    from arbora.deployment.config_generator import (
        secret_reference_scheme_counts,
    )

    assert secret_reference_scheme_counts({"a": "b", "c": [1, 2, {"d": "e"}]}) == {
        "env": 0,
        "vault": 0,
        "secret": 0,
    }


def test_secret_reference_scheme_counts_counts_repeated_scheme():
    from arbora.deployment.config_generator import (
        secret_reference_scheme_counts,
    )

    counts = secret_reference_scheme_counts(
        {
            "a": "vault://apps/one/A",
            "b": "vault://apps/two/B",
            "c": "vault://apps/three/C",
        }
    )

    assert counts == {"env": 0, "vault": 3, "secret": 0}


def test_candidate_doctor_never_uses_ambient_secret_backend(
    tmp_path,
    monkeypatch,
):
    private_detail = "backend-private-detail"
    calls = 0

    def forbidden_backend():
        nonlocal calls
        calls += 1
        raise RuntimeError(private_detail)

    monkeypatch.setattr(
        "arbora.security.secrets.create_secrets_client",
        forbidden_backend,
    )
    out = tmp_path / "c.json"
    candidate = generate_config("tiny")
    candidate["LANGFUSE_SECRET_KEY_REF"] = "secret://runtime/profile"
    out.write_text(json.dumps(candidate), encoding="utf-8")

    report = config_doctor("tiny", out)
    check = next(item for item in report["checks"] if item["check"] == "secret_refs")
    rendered = json.dumps(report, sort_keys=True)

    assert report["healthy"] is False
    assert check["ok"] is False
    assert check["redacted"] is True
    assert check["unresolved_count"] == 1
    assert "evaluation_error" not in check
    assert calls == 0
    assert private_detail not in rendered


def test_candidate_doctor_does_not_resolve_env_refs_from_ambient_process(
    tmp_path,
    monkeypatch,
):
    candidate = generate_config("tiny")
    candidate["LANGFUSE_SECRET_KEY_REF"] = "env://CANDIDATE_ONLY_SECRET"
    out = tmp_path / "c.json"
    out.write_text(json.dumps(candidate), encoding="utf-8")
    monkeypatch.setenv("CANDIDATE_ONLY_SECRET", "ambient-private-material")

    report = config_doctor("tiny", out)
    check = next(item for item in report["checks"] if item["check"] == "secret_refs")
    rendered = json.dumps(report, sort_keys=True)

    assert check["ok"] is False
    assert check["unresolved_count"] == 1
    assert "ambient-private-material" not in rendered
    assert "CANDIDATE_ONLY_SECRET" not in rendered


def test_doctor_consumes_explicit_deployment_identity(tmp_path):
    cfg = generate_config("single-node-prod")
    cfg["GRAPH_DB_CONNECTION_PROFILE_REF"] = "env://SYNTHETIC_GRAPH_PROFILE"
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor(config_path=out)

    assert rep["profile"] == "single-node-prod"
    identity = next(c for c in rep["checks"] if c["check"] == "deployment_profile")
    assert identity == {
        "check": "deployment_profile",
        "profile": "single-node-prod",
        "source": "configuration",
        "ok": True,
    }


def test_doctor_does_not_guess_enterprise_from_production_posture(tmp_path):
    cfg = generate_config("single-node-prod")
    cfg.pop("DEPLOYMENT_PROFILE")
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor(config_path=out)

    assert rep["status"] == "error"
    assert rep["healthy"] is False
    assert rep["error"] == "deployment_profile_required"
    assert "profile" not in rep


def test_doctor_enterprise_flags_missing(tmp_path):
    # An enterprise config with the required DSN/auth blanked must be unhealthy.
    cfg = generate_config("enterprise")
    cfg["GRAPH_DB_CONNECTION_PROFILE_REF"] = ""
    cfg["STATE_DB_URI"] = ""
    cfg["AUTH_JWT_JWKS_URI"] = ""
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)
    rep = config_doctor("enterprise", out)
    assert rep["healthy"] is False
    req = next(c for c in rep["checks"] if c["check"] == "required_keys")
    assert "GRAPH_DB_CONNECTION_PROFILE_REF" in req["missing"]


def test_doctor_accepts_single_node_local_engine_topology(tmp_path):
    cfg = generate_config("single-node-prod")
    cfg["GRAPH_DB_CONNECTION_PROFILE_REF"] = "env://SYNTHETIC_GRAPH_PROFILE"
    cfg["AUTH_JWT_JWKS_URI"] = "https://identity.example.test/jwks"
    cfg["AUTH_JWT_ISSUER"] = "https://identity.example.test"
    cfg["AUTH_JWT_AUDIENCE"] = "graph-api"
    assert cfg["GRAPH_SERVICE_ENDPOINTS"] == "[]"
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor("single-node-prod", out)
    required = next(c for c in rep["checks"] if c["check"] == "required_keys")

    assert required["ok"] is True
    assert "GRAPH_SERVICE_ENDPOINTS" not in required["missing"]


def test_doctor_reports_missing_outbound_oidc_audience_without_values(tmp_path):
    cfg = generate_config("tiny")
    cfg.update(
        {
            "MCP_CLIENT_AUTH": "oidc-client-credentials",
            "OIDC_CLIENT_ID": "fleet-client",
            "OIDC_CLIENT_SECRET_REF": "env://TEST_FLEET_CLIENT_SECRET",
            "OIDC_TOKEN_URL": "https://identity.example.test/token",
            "OIDC_AUDIENCE": "",
        }
    )
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))

    rep = config_doctor("tiny", out)
    check = next(c for c in rep["checks"] if c["check"] == "outbound_mcp_auth")

    assert check == {
        "check": "outbound_mcp_auth",
        "ok": False,
        "mode": "oidc-client-credentials",
        "missing": ["OIDC_AUDIENCE"],
        "redacted": True,
    }


def test_doctor_reports_redacted_propose_only_observability_readiness(tmp_path):
    cfg = generate_config("enterprise")
    cfg["KG_OPTIMIZATION_ENABLED"] = False
    cfg["LANGFUSE_CAPTURE_CONTENT"] = True
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor("enterprise", out)
    check = next(c for c in rep["checks"] if c["check"] == "propose_only_observability")
    assert check["ok"] is False
    assert check["redacted"] is True
    assert set(check["mismatched"]) == {
        "KG_OPTIMIZATION_ENABLED",
        "LANGFUSE_CAPTURE_CONTENT",
    }
    assert "actual" not in check and "expected" not in check


def test_doctor_unreadable_config(tmp_path):
    rep = config_doctor("tiny", tmp_path / "does-not-exist.json")
    assert rep["status"] == "error"
    assert rep["healthy"] is False
    assert rep["error"] == "configuration_source_unreadable"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission contract")
def test_candidate_doctor_rejects_nonprivate_production_source(
    tmp_path,
):
    cfg = generate_config("single-node-prod")
    out = tmp_path / "private-candidate.json"
    out.write_text(json.dumps(cfg), encoding="utf-8")
    out.chmod(0o640)

    report = config_doctor("single-node-prod", out)
    rendered = json.dumps(report, sort_keys=True)

    assert report["status"] == "error"
    assert report["healthy"] is False
    assert report["error"] == "configuration_source_unreadable"
    assert report["error_class"] == "ConfigurationSourceError"
    assert str(tmp_path) not in rendered


def test_doctor_returns_structured_schema_error(tmp_path):
    cfg = generate_config("single-node-prod")
    cfg["SECRETS_BACKEND"] = "retired-backend"
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor("single-node-prod", out)

    assert rep == {
        "status": "error",
        "healthy": False,
        "error": "configuration_schema_invalid",
        "error_class": "ValidationError",
        "checks": [{"check": "schema", "ok": False}],
    }


def test_doctor_rejects_partial_memento_raw_retention_config(tmp_path):
    cfg = generate_config("tiny")
    cfg["MEMENTO_RAW_RETENTION_ENABLED"] = True
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))

    rep = config_doctor("tiny", out)
    check = next(c for c in rep["checks"] if c["check"] == "memento_raw_retention")
    assert check["ok"] is False
    assert set(check["issues"]) == {
        "approved_policy_required",
        "encryption_key_reference_required",
    }


@pytest.mark.parametrize("profile", PROFILES)
def test_generated_config_is_accepted_by_the_runtime_loader(
    profile, tmp_path, monkeypatch
):
    """setup-config generate writes only what load_config projects."""
    from unittest import mock

    import scion_sdk.config as sdk_config

    out = tmp_path / "config.json"
    write_config(profile, out)
    document = json.loads(out.read_text())
    nested = [
        key
        for key, value in document.items()
        if not isinstance(value, str | int | float | bool)
    ]
    assert nested == []
    # load_config projects every key into os.environ; restore the whole
    # environment and the loader's memo so nothing leaks into later tests.
    monkeypatch.setattr(sdk_config, "_loaded_from", None)
    with mock.patch.dict(os.environ):
        for key in document:
            os.environ.pop(key, None)
        assert sdk_config.load_config(out, reload=True) == out
        ArboraConfig()  # the runtime build from the projected environment


def test_generated_structured_settings_are_json_text(tmp_path):
    from arbora.core.settings import config_from_document, read_config_document

    out = tmp_path / "config.json"
    write_config("tiny", out)
    raw = json.loads(out.read_text())
    cfg = config_from_document(read_config_document(out))
    assert json.loads(raw["MCP_ALWAYS_LOAD"]) == cfg.mcp_always_load
    assert json.loads(raw["MCP_FLEET_SECRET_REFS"]) == cfg.mcp_fleet_secret_refs


def test_doctor_refuses_what_the_runtime_loader_refuses(tmp_path):
    """A nested value fails load_config, so the doctor must not pass it."""
    cfg = generate_config("tiny")
    cfg["MCP_ALWAYS_LOAD"] = ["graph"]
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor("tiny", out)

    assert rep["status"] == "error"
    assert rep["error"] == "configuration_source_unreadable"
    assert rep["error_class"] == "ConfigurationError"


def test_doctor_accepts_json_text_lists_like_the_runtime(tmp_path):
    cfg = generate_config("tiny")
    cfg["MCP_ALWAYS_LOAD"] = json.dumps(["graph", "fleet"])
    cfg["SOURCE_HTTP_ALLOWED_PRIVATE_HOSTS"] = "a.example.test,b.example.test"
    out = tmp_path / "c.json"
    out.write_text(json.dumps(cfg))
    out.chmod(0o600)

    rep = config_doctor("tiny", out)

    assert rep["status"] == "success", rep


@pytest.mark.spec("ARBORA-IDENTITY-R004.3")
def test_only_the_tiny_profile_selects_the_login_free_mode():
    assert generate_config("tiny")["ARBORA_AUTH_MODE"] == "none"
    for production in ("single-node-prod", "enterprise"):
        assert generate_config(production)["ARBORA_AUTH_MODE"] == "external"


@pytest.mark.spec("ARBORA-IDENTITY-R004.3")
def test_generation_never_replaces_a_configuration(tmp_path):
    target = tmp_path / "config.json"
    target.write_text("{}")

    with pytest.raises(ValueError, match="not overwritten"):
        write_config("tiny", target)

    assert target.read_text() == "{}"


@pytest.mark.spec("ARBORA-IDENTITY-R004.3")
def test_generation_leaves_a_dangling_link_alone(tmp_path):
    target = tmp_path / "config.json"
    target.symlink_to(tmp_path / "elsewhere.json")

    with pytest.raises(ValueError, match="not overwritten"):
        write_config("tiny", target)

    assert target.is_symlink()
    assert not list(tmp_path.glob("*.new"))
    assert not (tmp_path / "elsewhere.json").exists()


@pytest.mark.spec("ARBORA-IDENTITY-R004.3")
def test_the_served_action_returns_the_document_and_writes_nothing(
    tmp_path, monkeypatch
):
    from arbora.mcp_server.backing.tools.analysis_tools import (
        _configure_action_generate_config,
    )

    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))

    answer = _configure_action_generate_config("generate_config", "tiny", "")

    assert json.loads(answer)["ARBORA_AUTH_MODE"] == "none"
    assert not (tmp_path / "config.json").exists()


@pytest.mark.spec("ARBORA-HOST-R047.5")
def test_the_command_line_writes_explains_and_checks_a_configuration(tmp_path, capsys):
    """The command covers what the retired configuration tools did."""
    from arbora.deployment.cli import main

    out = tmp_path / "config.json"
    assert main(["generate", "--profile", "tiny", "--out", str(out)]) == 0
    written = json.loads(out.read_text())
    assert written
    capsys.readouterr()
    assert main(["reference"]) == 0
    described = capsys.readouterr().out
    json.loads(described)
    # ENGINE_TOPOLOGY only records the plan of the profile; it is no setting.
    assert {name for name in written if name not in described} <= {"ENGINE_TOPOLOGY"}
    main(["doctor", "--profile", "tiny", "--config", str(out)])
    assert capsys.readouterr().out.strip()
