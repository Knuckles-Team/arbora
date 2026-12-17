"""Config Manager — YAML service configuration with XDG auto-discovery.

CONCEPT:MERISTEM-OS.config.gateway-service-dashboard — Gateway Service Dashboard

Loads dashboard layout from ``~/.config/arbora/services.yaml``
and auto-discovers available services from ``mcp_config.json``.

Uses Arbora's configuration owner for host configuration paths.
"""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from arbora.core.environment import read_env
from arbora.core.settings import config_dir, data_dir, mcp_config_path
from arbora.fleet.mcp_catalog import parse_mcp_servers
from arbora.gateway.models import (
    DashboardLayout,
    ServiceCategory,
    ServiceConfig,
    ServiceGroup,
)

logger = logging.getLogger(__name__)

_MAX_CONFIG_BYTES = 4 * 1024 * 1024
_INLINE_CREDENTIAL_FIELDS = frozenset(
    {
        "api_key",
        "password",
        "public_key",
        "secret_key",
        "token",
        "username",
    }
)

#: The key of a connector's declaration that carries its dashboard card
#: (``widget_type``, ``name``, ``category``, ``icon``, ``env_prefix``). The card is the
#: connector's own data, read through the fleet's declarations (ARBORA-FLEET-R122); no
#: server name is held here, and a connector with no card has no widget.
DASHBOARD_KEY = "dashboard"
_CARD_FIELDS = ("widget_type", "name", "category")


def _card_of(declarations: Any, server_name: str) -> dict[str, Any] | None:
    """The admitted connector's well-formed dashboard card, or ``None``."""
    if declarations is None or declarations.deployed_pack(server_name) is None:
        return None
    held = declarations.declaration_of(server_name)
    card = held.get(DASHBOARD_KEY) if isinstance(held, Mapping) else None
    if not isinstance(card, Mapping) or not all(
        isinstance(card.get(field), str) and card[field] for field in _CARD_FIELDS
    ):
        return None
    try:
        category = ServiceCategory(card["category"])
    except ValueError:
        return None
    return {**card, "category": category}


def declared_env_prefixes(declarations: Any) -> frozenset[str]:
    """The environment prefixes the admitted connectors' dashboard cards name."""
    names = declarations.connectors() if declarations is not None else ()
    cards = (_card_of(declarations, name) for name in names)
    return frozenset(c["env_prefix"] for c in cards if c and c.get("env_prefix"))


def services_config_path() -> Path:
    """Return the XDG-managed services configuration path."""
    return config_dir() / "services.yaml"


def dashboard_layout_path() -> Path:
    """Return the XDG-managed persisted dashboard layout path."""
    return data_dir() / "layout.yaml"


def _resolve_discovered_url(env_vars: object, env_prefix: str) -> str:
    """Resolve a concrete service URL without persisting runtime references."""
    if not isinstance(env_vars, dict) or len(env_vars) > 256:
        env_vars = {}
    if not env_prefix:
        return ""

    candidate = env_vars.get(f"{env_prefix}_URL", "")
    if isinstance(candidate, str) and not candidate.startswith(
        ("${", "env://", "secret://", "vault://")
    ):
        url = candidate[:8192]
        if url:
            return url
    return read_env(f"{env_prefix}_URL", "")


def _service_for_server(
    server_name: object, server_config: object, declarations: Any = None
) -> ServiceConfig | None:
    """Build a widget config for one supported MCP server entry."""
    if not isinstance(server_name, str) or len(server_name) > 128:
        return None
    if not isinstance(server_config, dict):
        return None
    mapping = _card_of(declarations, server_name)
    if not mapping:
        return None

    env_prefix = mapping.get("env_prefix", "")
    url = _resolve_discovered_url(server_config.get("env", {}), env_prefix)
    return ServiceConfig(
        id=server_name,
        name=mapping["name"],
        widget_type=mapping["widget_type"],
        url=url,
        icon=mapping.get("icon", ""),
        category=mapping["category"],
        env_prefix=env_prefix,
        href=url,
    )


def _build_discovered_groups(
    servers: dict[Any, Any], declarations: Any = None
) -> list[ServiceGroup]:
    """Group supported server entries in the stable dashboard order."""
    category_groups: dict[ServiceCategory, list[ServiceConfig]] = {}
    for server_name, server_config in servers.items():
        service = _service_for_server(server_name, server_config, declarations)
        if service is not None:
            category_groups.setdefault(service.category, []).append(service)

    return [
        ServiceGroup(
            name=category.value,
            services=services,
            order=idx,
            icon=services[0].icon if services else "",
        )
        for idx, (category, services) in enumerate(
            sorted(category_groups.items(), key=lambda item: item[0].value)
        )
    ]


class ConfigManager:
    """Manages service dashboard configuration.

    Loads from YAML and can auto-discover services from mcp_config.json.
    Uses Arbora's configuration owner for host configuration paths.
    """

    def __init__(self, config_path: Path | str | None = None, declarations: Any = None):
        self._config_path = Path(config_path) if config_path else services_config_path()
        #: The fleet's captured declarations; discovery reads each card from them.
        self._declarations = declarations
        self._layout: DashboardLayout | None = None

    def load(self) -> DashboardLayout:
        """Load dashboard layout from YAML config.

        If no YAML config exists, auto-discovers from mcp_config.json.
        """
        if self._config_path.exists():
            return self._load_yaml()
        return self._auto_discover()

    def save(self, layout: DashboardLayout) -> None:
        """Atomically save layout metadata; credential material is never serialized."""
        self._config_path.parent.mkdir(parents=True, exist_ok=True)

        data: dict[str, Any] = {
            "settings": {
                "columns": layout.columns,
                "theme": layout.theme,
                "card_size": layout.card_size,
                "show_search": layout.show_search,
                "show_status_indicators": layout.show_status_indicators,
                "auto_refresh": layout.auto_refresh,
                "refresh_interval": layout.refresh_interval,
            },
            "groups": [],
        }

        for group in layout.groups:
            group_data: dict[str, Any] = {
                "name": group.name,
                "order": group.order,
                "collapsed": group.collapsed,
                "icon": group.icon,
                "services": [],
            }
            for svc in group.services:
                svc_data = svc.model_dump(
                    mode="json",
                    exclude_defaults=True,
                    exclude=set(_INLINE_CREDENTIAL_FIELDS),
                )
                group_data["services"].append(svc_data)
            data["groups"].append(group_data)

        rendered = yaml.safe_dump(data, default_flow_style=False, sort_keys=False)
        if len(rendered.encode("utf-8")) > _MAX_CONFIG_BYTES:
            raise ValueError("dashboard configuration exceeds its size boundary")
        fd, temporary_name = tempfile.mkstemp(
            dir=self._config_path.parent,
            prefix=".services-",
            suffix=".tmp",
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(rendered)
                handle.flush()
                os.fsync(handle.fileno())
            with contextlib.suppress(OSError):
                os.chmod(temporary_name, 0o600)
            os.replace(temporary_name, self._config_path)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(temporary_name)

        logger.info("Dashboard config saved")

    @staticmethod
    def _load_service(data: object) -> ServiceConfig:
        """Validate one persisted service entry and build its model."""
        if not isinstance(data, dict):
            raise ValueError("dashboard service entries must be objects")
        if _INLINE_CREDENTIAL_FIELDS.intersection(data):
            raise ValueError(
                "persistent inline credentials are forbidden; use credential_refs"
            )
        return ServiceConfig(**data)

    @classmethod
    def _load_group(cls, data: object) -> ServiceGroup:
        """Validate one persisted group and build its service models."""
        if not isinstance(data, dict):
            raise ValueError("dashboard group entries must be objects")
        raw_services = data.get("services", [])
        if not isinstance(raw_services, list):
            raise ValueError("dashboard services must be a list")
        services = [cls._load_service(service) for service in raw_services]
        return ServiceGroup(
            name=data.get("name", ""),
            services=services,
            order=data.get("order", 0),
            collapsed=data.get("collapsed", False),
            icon=data.get("icon", ""),
        )

    def _load_yaml(self) -> DashboardLayout:
        """Load layout from existing YAML file."""
        raw = self._config_path.read_bytes()
        if len(raw) > _MAX_CONFIG_BYTES:
            raise ValueError("dashboard configuration exceeds its size boundary")
        data = yaml.safe_load(raw.decode("utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError("dashboard configuration must be an object")

        settings = data.get("settings", {})
        groups_data = data.get("groups", [])
        if not isinstance(settings, dict) or not isinstance(groups_data, list):
            raise ValueError("dashboard configuration has an invalid shape")

        groups = [self._load_group(group) for group in groups_data]

        layout = DashboardLayout(
            groups=groups,
            **{k: v for k, v in settings.items() if k in DashboardLayout.model_fields},
        )
        self._layout = layout
        return layout

    def _auto_discover(self) -> DashboardLayout:
        """Auto-discover services from mcp_config.json.

        Reads the MCP config to find configured servers and maps
        them to dashboard widgets.
        """
        mcp_path = mcp_config_path()
        if not mcp_path.exists():
            logger.info("No MCP catalog configured for dashboard discovery")
            return DashboardLayout()

        servers = parse_mcp_servers(mcp_path.read_bytes())
        groups = _build_discovered_groups(servers, self._declarations)

        layout = DashboardLayout(groups=groups)
        logger.info(
            "Auto-discovered %d services from mcp_config.json",
            sum(len(g.services) for g in groups),
        )
        return layout

    def get_all_services(self) -> list[ServiceConfig]:
        """Flatten all services from the current layout.

        Always re-loads from disk (CONCEPT:MERISTEM-OS.observability.no-op-without-metrics):
        the YAML file is the
        shared source of truth, so a ``save()`` from another gateway
        worker/replica is picked up on the next fetch instead of serving a
        stale in-memory copy forever.
        """
        return [svc for group in self.load().groups for svc in group.services]
