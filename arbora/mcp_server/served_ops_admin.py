"""This host's checks, settings and rules behind their operations (ARBORA-OPS-R024.5).

Both answer from what the process runs with. A secret value never leaves here: a
sensitive setting reads ``"***"`` unless it holds a reference, and a setting that takes
any content shows its names only. The checks may block, so
they run beside the event loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from arbora.api.ops.ops import (
    ConfigChange,
    ConfigRefused,
    DoctorReport,
    OperationalConfig,
)
from arbora.api.ops.policy import PolicyState
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.backing import agent_config_admin as admin
from arbora.observability.state import HealthState

#: The settings that ``ops.config.set`` may change: sizes, times and counts of ordinary
#: work. What decides about sign-in, approvals, guards, limits per caller, commands,
#: starting processes, origins, providers or the export of data changes on the host only.
CHANGEABLE = frozenset(
    {
        "ARBORA_CONTRACT_RESOURCE_MAX_BYTES",
        "ARBORA_ENGINE_READY_TIMEOUT",
        "BOOKMARKS_MAX_EXPORT_ROWS",
        "FLEET_PINNED_CAP",
        "GIT_BRIDGE_MAX_PACK_BYTES",
        "GRAPH_CHANGES_MAX_BATCH",
        "KG_ENGINE_TOOL_POOL_SIZE",
        "MCP_CATALOG_PROBE_TTL",
        "MCP_CHILD_BREAKER_COOLDOWN",
        "MCP_CHILD_BREAKER_THRESHOLD",
        "MCP_CHILD_MAX_CONCURRENCY",
        "MCP_CHILD_POOL_SIZE",
        "MCP_CHILD_QUEUE_TIMEOUT",
        "MCP_DYNAMIC_DISCOVERY_TIMEOUT",
        "MCP_DYNAMIC_TOP_K",
        "PRESENCE_SNAPSHOT_INTERVAL_S",
        "RUNS_GRAPH_MAX_DEPTH",
        "RUNS_GRAPH_MAX_EDGES",
        "RUNS_GRAPH_MAX_NODES",
        "SPARQL_MAX_RESULT_BYTES",
        "TIMEOUT",
        "VIEWPORT_MAX_BINS",
        "VIEWPORT_MAX_BYTES",
    }
)

#: A change with this key reads the configuration file again and changes nothing.
RELOAD = "reload"


def _with_its_place(field: dict[str, Any]) -> dict[str, Any]:
    """The setting, and whether it changes on the host only."""
    return {**field, "set_on_host": field["key"] not in CHANGEABLE}


class HostOperations:
    """This host's checks and settings, behind the operational port."""

    def __init__(self, config: RuntimeConfig, health: HealthState | None) -> None:
        self._config = config
        self._health = health

    def _checks(self) -> tuple[str, dict[str, Any]]:
        from arbora.deployment import run_doctor
        from arbora.observability.runtime_health import collect_health

        report = run_doctor(config=self._config)
        checks: dict[str, Any] = {
            str(check["name"]): {k: v for k, v in check.items() if k != "name"}
            for check in report["checks"]
        }
        if self._health is not None:
            checks["runtime"] = dict(collect_health(self._health))
        return str(report["status"]), checks

    async def doctor(self, *, tenant: str) -> DoctorReport:
        """Every deployment check, and the health of the running process."""
        status, checks = await asyncio.to_thread(self._checks)
        return DoctorReport(tenant=tenant, status=status, checks=checks)

    def _fields(self) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = admin.describe(self._config)["fields"]
        return fields

    async def get_config(self, *, tenant: str) -> OperationalConfig:
        fields = await asyncio.to_thread(self._fields)
        settings = {str(field["key"]): field["current"] for field in fields}
        return OperationalConfig(tenant=tenant, settings=settings)

    def _schema(self) -> dict[str, Any]:
        return {"settings": list(map(_with_its_place, self._fields()))}

    def _groups(self) -> dict[str, Any]:
        from arbora.deployment import config_reference

        return {
            "groups": {
                str(section["section"]): [str(f["env"]) for f in section["fields"]]
                for section in config_reference()
            }
        }

    def _secret_status(self) -> dict[str, Any]:
        return {
            "secrets": [
                {"name": str(field["key"]), "present": field["current"] is not None}
                for field in self._fields()
                if field["secret"]
            ]
        }

    def _changed(self) -> dict[str, Any]:
        return {"changed": admin.diff(self._config)["changed"]}

    async def config_view(self, *, tenant: str, view: str) -> dict[str, Any]:
        """The settings by section, described, by presence, or unlike their default."""
        views: dict[str, Callable[[], dict[str, Any]]] = {
            "schema": self._schema,
            "groups": self._groups,
            "secret_status": self._secret_status,
            "changed": self._changed,
        }
        return await asyncio.to_thread(views[view])

    def _apply(self, key: str, value: Any) -> tuple[dict[str, Any], bool]:
        from arbora.deployment import is_restart_required

        if key == RELOAD:
            return {}, bool(admin.reload()["restart_required_fields"])
        _refuse_host_only(admin.resolve_key(key)[0])
        env_key, _field, checked = admin.checked_value(key, value)
        self._config.save_item(env_key, checked)
        return {env_key: admin.redact(env_key, checked)[0]}, is_restart_required(
            env_key
        )

    async def set_config(
        self, *, tenant: str, key: str, value: Any, idempotency_key: str
    ) -> ConfigChange:
        """Save one setting that a person confirmed; a wrong key or value is refused."""
        try:
            settings, restart = await asyncio.to_thread(self._apply, key, value)
        except admin.ConfigAdminError as refused:
            unknown = refused.code in {"key_required", "unknown_key"}
            raise ConfigRefused(
                "UNKNOWN_SETTING" if unknown else "INVALID_VALUE"
            ) from refused
        return ConfigChange(tenant=tenant, settings=settings, restart_required=restart)


def _refuse_host_only(env_key: str) -> None:
    """Refuse a setting that changes only on the host."""
    if env_key not in CHANGEABLE:
        raise ConfigRefused("NOT_CHANGEABLE")


class HostPolicy:
    """The rules this host applies to every tool call, for ``policy.read``."""

    def __init__(self, config: RuntimeConfig) -> None:
        self._config = config

    async def read(self, *, tenant: str) -> PolicyState:
        rules = {
            "tool_guard_mode": str(self._config.tool_guard_mode),
            "sensitive_tool_patterns": str(len(self._config.sensitive_tool_patterns)),
            "default_verdict": "deny",
            "merge": "the most restrictive rule wins",
        }
        return PolicyState(tenant=tenant, rules=rules)


__all__ = ["CHANGEABLE", "RELOAD", "HostOperations", "HostPolicy"]
