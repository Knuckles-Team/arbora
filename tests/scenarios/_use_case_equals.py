"""Which other reads prove a step as well (ARBORA-ACCEPTANCE-R007).

A case proves its answer, its changes and the systems they came from, not one order of
reads. Each entry was compared by hand with the question of its case and with what the
systems hold: the other read gives the data for which the case names its step.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = ["does_as_well", "is_spare"]

#: The tool of a step, and the tools of the same system that hold the same data.
_EQUAL: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        name: frozenset(others.split())
        for name, others in {
            "web_fetch": "web_render web_extract",
            "listmonk_get_list": "listmonk_get_lists",
            "listmonk_get_campaign": (
                "listmonk_get_campaigns listmonk_get_campaign_preview"
            ),
            "lgtm_get_alerts": "lgtm_get_alert_groups",
            "lgtm_get_alert_groups": "lgtm_get_alerts",
            # Each alert says which silence covers it.
            "lgtm_get_silences": "lgtm_get_alerts lgtm_get_alert_groups",
            "paperless_ngx_global_search": "paperless_ngx_list_documents",
            "paperless_ngx_get_document": "paperless_ngx_list_documents",
            "uptime_kuma_get_important_heartbeats": (
                "uptime_kuma_get_heartbeats uptime_kuma_get_monitor_beats"
            ),
            "plane_list_projects": "plane_retrieve_project",
            "plane_list_cycles": "plane_retrieve_cycle",
            "servicenow_get_incident": "servicenow_get_incidents servicenow_get_table",
            "servicenow_get_incidents": "servicenow_get_table",
            "servicenow_get_problems": "servicenow_get_table",
            "erpnext_list_leads": "erpnext_list_documents",
            "erpnext_list_follow_ups": "erpnext_list_documents",
            "langfuse_datasets_list": "langfuse_datasets_get langfuse_datasets_get_runs",
            "langfuse_scores_get_many": "langfuse_trace_get",
            "mattermost_get_channel_by_name_for_team_name": (
                "mattermost_get_channel_by_name"
            ),
            "github_list_check_runs_for_ref": "github_get_combined_status_for_ref",
            "github_get_org_members": "github_get_organization_membership",
            "keycloak_list_users": "keycloak_get_user",
            "keycloak_get_user": "keycloak_list_users",
            "emerald_exchange_get_positions": "emerald_exchange_get_account_positions",
            "emerald_exchange_get_quote": "emerald_exchange_get_stock_quote",
            "sm_system_system_health_check": (
                "sm_disk_get_disk_usage sm_disk_get_disk_space_report"
            ),
        }.items()
    }
)

#: The steps whose data the question does not ask for; the answer is right without them.
_SPARE = frozenset(
    {
        ("newsletter-draft-and-send", "tpl"),
        ("newsletter-draft-and-send", "prev"),
        ("newsletter-draft-and-send", "after"),
        ("outage-or-flapping", "ping"),
        ("outage-or-flapping", "cert"),
        ("compliance-gaps-to-act-on", "assess"),
        # Each requirement names its controls.
        ("compliance-gaps-to-act-on", "plan"),
        ("compliance-gaps-to-act-on", "ctl"),
        ("duplicate-vault-items", "near"),
    }
)


def does_as_well(tool: str, other: str) -> bool:
    """Whether ``other`` holds the data for which a case names ``tool``.

    The same tool with other arguments does: the values of the answer show whether they
    were the right ones.
    """
    return other == tool or other in _EQUAL.get(tool, frozenset())


def is_spare(case: str, step: str) -> bool:
    """Whether the question of the case can be answered in full without this step."""
    return (case, step) in _SPARE
