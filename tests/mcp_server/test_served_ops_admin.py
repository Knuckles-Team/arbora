"""This host's checks, settings and rules behind their operations (ARBORA-OPS-R024.5)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops.ops import ConfigRefused
from arbora.api.registry import Effect
from arbora.core.settings import ArboraConfig, RuntimeConfig
from arbora.mcp_server import served_ops_admin
from arbora.mcp_server.backing import agent_config_admin as admin
from arbora.mcp_server.served_invocation import _with_ops_admin
from arbora.mcp_server.served_ops_admin import CHANGEABLE, RELOAD, HostOperations

pytestmark = pytest.mark.spec("ARBORA-OPS-R024.5")

SECRET = "a-value-nobody-may-read"  # noqa: S105  # sanitizer:ignore - made up; each answer is searched for it


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HostOperations:
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", SECRET)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY_REF", "env://LANGFUSE_SECRET_KEY")
    monkeypatch.setenv("TOOL_GUARD_MODE", "strict")
    # A saved setting reaches the environment of the process; this takes it away again.
    monkeypatch.setenv("FLEET_PINNED_CAP", "32")
    monkeypatch.delenv("FLEET_PINNED_CAP")
    return HostOperations(RuntimeConfig(), None)


async def test_every_view_answers_and_none_shows_a_secret(host: HostOperations) -> None:
    values = await host.get_config(tenant="t")
    assert values.settings["TOOL_GUARD_MODE"] == "strict"
    answers = [values.model_dump(mode="json")]
    for view in ("schema", "groups", "secret_status", "changed"):
        answer = await host.config_view(tenant="t", view=view)
        assert next(iter(answer.values())), view
        answers.append(answer)
    present = {s["name"]: s["present"] for s in answers[3]["secrets"]}
    assert present["LANGFUSE_SECRET_KEY_REF"] is True
    assert present["EUNOMIA_API_KEY_REF"] is False
    assert SECRET not in json.dumps(answers, default=str)


async def test_a_confirmed_setting_is_saved_and_a_wrong_one_is_refused(
    host: HostOperations, tmp_path: Path
) -> None:
    async def save(key: str, value: object):
        return await host.set_config(
            tenant="t", key=key, value=value, idempotency_key="k"
        )

    change = await save("FLEET_PINNED_CAP", 7)
    assert change.settings == {"FLEET_PINNED_CAP": 7}
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved == {"FLEET_PINNED_CAP": 7}
    for key, value, code in (
        ("NO_SUCH_SETTING", 1, "UNKNOWN_SETTING"),
        ("FLEET_PINNED_CAP", "sometimes", "INVALID_VALUE"),
        ("TOOL_GUARD_MODE", "off", "NOT_CHANGEABLE"),
        ("ARBORA_AUTH_MODE", "none", "NOT_CHANGEABLE"),
        ("AUTH_JWT_ISSUER", "https://issuer.example", "NOT_CHANGEABLE"),
        ("SENSITIVE_TOOL_PATTERNS", [], "NOT_CHANGEABLE"),
        ("MCP_STDIO_PROHIBITED", False, "NOT_CHANGEABLE"),
        ("EXTRA_HEADERS", {"Authorization": SECRET}, "NOT_CHANGEABLE"),
        ("LANGFUSE_SECRET_KEY_REF", SECRET, "NOT_CHANGEABLE"),
    ):
        with pytest.raises(ConfigRefused) as refused:
            await save(key, value)
        assert refused.value.code == code
    assert json.loads((tmp_path / "config.json").read_text()) == saved
    assert (await save(RELOAD, None)).settings == {}


async def test_the_running_process_and_the_next_one_work_with_a_saved_setting(
    host: HostOperations,
) -> None:
    await host.set_config(
        tenant="t", key="FLEET_PINNED_CAP", value=7, idempotency_key="k"
    )
    for reader in (host, HostOperations(RuntimeConfig(), None)):
        assert (await reader.get_config(tenant="t")).settings["FLEET_PINNED_CAP"] == 7


#: Plain text that the operator reads as it is: a name, an issuer, a mode, a list of names.
_PLAIN = {str, str | None, list[str]}


async def test_no_view_shows_what_free_content_holds(
    host: HostOperations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A credential under a key that does not say so stays inside, for every setting."""
    fields = ArboraConfig.model_fields.items()
    filled = {
        name: {"Authorization": SECRET, "entries": [{"any": SECRET}]}
        for name, field in fields
        if field.annotation not in _PLAIN and "Literal" not in str(field.annotation)
    } | {name: SECRET for name, _ in fields if name.endswith(("_ref", "_command"))}
    assert {"extra_headers", "chat_models", "kg_connections"} <= filled.keys()
    config = SimpleNamespace(
        **{name: filled.get(name) for name, _ in fields},
    )
    monkeypatch.setattr(host, "_config", config)
    answers = [(await host.get_config(tenant="t")).settings]
    for view in ("schema", "secret_status", "changed"):
        answers.append(await host.config_view(tenant="t", view=view))
    assert SECRET not in json.dumps(answers, default=str)
    assert answers[0]["EXTRA_HEADERS"] == {"Authorization": "***", "entries": "***"}


async def test_the_schema_says_what_changes_on_the_host_only(
    host: HostOperations,
) -> None:
    schema = (await host.config_view(tenant="t", view="schema"))["settings"]
    assert {s["key"] for s in schema if not s["set_on_host"]} == CHANGEABLE
    assert "ARBORA_AUTH_MODE" in {s["key"] for s in schema if s["set_on_host"]}


def test_a_changeable_setting_is_a_number() -> None:
    kinds = {
        str(field.alias or name).upper(): field.annotation
        for name, field in ArboraConfig.model_fields.items()
    }
    assert {kinds[key] for key in CHANGEABLE} <= {int, float}


async def test_the_checks_run_beside_the_event_loop(
    host: HostOperations, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    def checks(self: HostOperations):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        return "healthy", {"engine": {"ok": True}}

    monkeypatch.setattr(HostOperations, "_checks", checks)
    report = await host.doctor(tenant="t")
    assert (report.status, report.checks) == ("healthy", {"engine": {"ok": True}})


def test_the_start_builds_the_parts_that_the_operations_need() -> None:
    bindings: Any = _with_ops_admin({}, RuntimeConfig())
    assert isinstance(bindings["ops_admin_store"], HostOperations)
    assert isinstance(bindings["policy_reader"], served_ops_admin.HostPolicy)


def test_no_engine_administration_is_offered_without_a_confirmation() -> None:
    from arbora.api.ops.registry_factory import get_registry

    raw = [op for op in get_registry() if op.id.startswith("eg.")]
    assert raw and not [op.id for op in raw if op.effect is Effect.ADMIN]


def test_a_reference_setting_takes_no_literal() -> None:
    with pytest.raises(admin.ConfigAdminError) as refused:
        admin.checked_value("OTEL_EXPORTER_OTLP_HEADERS_REF", SECRET)
    assert refused.value.code == "inline_secret_refused"
