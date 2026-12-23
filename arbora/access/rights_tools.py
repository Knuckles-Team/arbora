"""The connector tools that change credentials or rights (ARBORA-OPS-R918.28).

Released connectors call these tools a plain write, so they would run without a question.
Each is known by its name, on every server, because a server can state another connector
than it is. A tool that signs in or out, checks a password or reads a person's own token
is not listed.

The table is a bridge. A name leaves it when each supported version of its connector marks
the tool as destructive; ``scripts/check_tool_marks.py`` names those tools.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from arbora.core.tool_names import row_of

__all__ = ["LISTED", "Changes", "changes_of", "names_whom"]


class Changes(StrEnum):
    """What a listed tool changes."""

    #: A credential, a role, an account or a ban.
    RIGHTS = "rights"
    #: Who else can reach one file, list, project or team.
    SHARING = "sharing"


LISTED: Mapping[str, Changes] = MappingProxyType(
    dict.fromkeys(
        (
            "ansible_tower_create_credential",
            "ansible_tower_create_user",
            "ansible_tower_update_credential",
            "ansible_tower_update_user",
            "audiobookshelf_change_my_password",
            "audiobookshelf_create_api_key",
            "audiobookshelf_create_user",
            "audiobookshelf_update_api_key",
            "audiobookshelf_update_auth_settings",
            "audiobookshelf_update_user",
            "bazarr_post_plex_api_key",
            "camunda7_create_authorization",
            "camunda7_create_group_member",
            "camunda7_create_group_membership",
            "camunda7_create_user",
            "camunda7_create_user_membership",
            "camunda7_unlock_user",
            "camunda7_update_authorization",
            "camunda7_update_credentials",
            "ciso_assistant_api_accounts_saml_generate_keys_create",
            "ciso_assistant_api_iam_auth_tokens_create",
            "ciso_assistant_api_iam_change_password_create",
            "ciso_assistant_api_iam_password_reset_confirm_create",
            "ciso_assistant_api_iam_password_reset_create",
            "ciso_assistant_api_iam_set_password_create",
            "ciso_assistant_api_role_assignments_batch_action_create",
            "ciso_assistant_api_role_assignments_create",
            "ciso_assistant_api_role_assignments_partial_update",
            "ciso_assistant_api_role_assignments_update",
            "ciso_assistant_api_settings_sso_partial_update",
            "ciso_assistant_api_settings_sso_update",
            "ciso_assistant_api_user_groups_batch_action_create",
            "ciso_assistant_api_user_groups_create",
            "ciso_assistant_api_user_groups_partial_update",
            "ciso_assistant_api_user_groups_update",
            "ciso_assistant_api_users_batch_action_create",
            "ciso_assistant_api_users_create",
            "ciso_assistant_api_users_partial_update",
            "ciso_assistant_api_users_update",
            "craft_suite_change_password_handler",
            "craft_suite_create_account_handler",
            "craft_suite_create_api_key_handler",
            "craft_suite_moderation_ban_user_handler",
            "craft_suite_moderator_change_user_email_handler",
            "craft_suite_moderator_edit_user_feature_flags_handler",
            "craft_suite_moderator_user_session_impersonation_request_handler",
            "craft_suite_update_api_key_handler",
            "docker_secret_create",
            "dockerhub_add_group_member",
            "dockerhub_bulk_invite",
            "dockerhub_create_access_token",
            "dockerhub_create_org_access_token",
            "dockerhub_create_scim_user",
            "dockerhub_replace_scim_user",
            "dockerhub_update_access_token",
            "dockerhub_update_org_access_token",
            "dockerhub_update_org_member",
            "documentdb_create_user",
            "documentdb_update_user",
            "fan_manager_ipmi_user_enable",
            "fan_manager_ipmi_user_set_password",
            "frigate_post_users",
            "frigate_put_users_username_password",
            "frigate_put_users_username_role",
            "github_add_collaborator",
            "github_create_or_update_repo_secret",
            "github_set_organization_membership",
            "gitlab_create_group_deploy_token",
            "gitlab_create_project_deploy_token",
            "gitlab_create_user",
            "gitlab_reset_gitlab_runner_token",
            "gitlab_reset_group_runner_token",
            "gitlab_reset_project_runner_token",
            "gitlab_reset_token",
            "gitlab_update_user",
            "gramps_post_change_password",
            "gramps_post_reset_password",
            "gramps_post_token_create_owner",
            "gramps_post_trigger_reset_password",
            "gramps_post_user",
            "gramps_post_user_create_owner",
            "gramps_post_users",
            "gramps_put_user",
            "jellyfin_authorize_quick_connect",
            "jellyfin_create_key",
            "jellyfin_create_user_by_name",
            "jellyfin_forgot_password",
            "jellyfin_forgot_password_pin",
            "jellyfin_set_remote_access",
            "jellyfin_update_user_password",
            "jellyfin_update_user_policy",
            "k8s_create_aggregated_cluster_role",
            "k8s_create_role",
            "k8s_create_secret",
            "k8s_create_service_account_token",
            "k8s_create_serviceaccount",
            "k8s_force_sync_external_secret",
            "k8s_map_secret_to_service_account",
            "k8s_unmap_secret_from_service_account",
            "k8s_update_aggregated_cluster_role",
            "kafka_create_acl",
            "keycloak_agent_authentication_create_authentication_flows",
            "keycloak_agent_roles_create_roles",
            "keycloak_create_user",
            "keycloak_regenerate_client_secret",
            "keycloak_regenerate_client_secret_by_client_id",
            "keycloak_reset_password",
            "langfuse_organizations_update_organization_membership",
            "langfuse_organizations_update_project_membership",
            "langfuse_projects_create_api_key",
            "langfuse_scim_create_user",
            "mealie_forgot_password",
            "mealie_generate_token",
            "mealie_post_admin_groups",
            "mealie_post_admin_households",
            "mealie_post_admin_users",
            "mealie_put_admin_groups_item_id",
            "mealie_put_admin_households_item_id",
            "mealie_put_admin_users_item_id",
            "mealie_register_new_user",
            "mealie_reset_password",
            "mealie_set_member_permissions",
            "mealie_unlock_users",
            "mealie_update_password",
            "mealie_update_user",
            "nextcloud_add_user_to_group",
            "nextcloud_create_user",
            "nextcloud_enable_user",
            "nextcloud_update_user",
            "openbao_auth_token_create",
            "openbao_ssh_credential",
            "openbao_ssh_sign_key",
            "openbao_sys_unseal",
            "openbao_write_secret",
            "owncast_ban_ipaddress",
            "owncast_set_admin_password",
            "owncast_set_chat_require_authentication",
            "owncast_set_stream_keys",
            "owncast_unban_ipaddress",
            "owncast_update_user_enabled_admin",
            "owncast_update_user_moderator",
            "portainer_change_user_password",
            "portainer_create_team_membership",
            "portainer_create_user",
            "portainer_create_user_git_credential",
            "portainer_create_user_token",
            "portainer_init_admin",
            "portainer_update_team_membership",
            "portainer_update_user",
            "portainer_update_user_git_credential",
            "qbittorrent_app_rotate_api_key",
            "romm_add_user",
            "romm_create_invite_link",
            "romm_create_token",
            "romm_forgot_password",
            "romm_register_user_from_invite",
            "romm_reset_password",
            "romm_update_user",
            "seerr_post_auth_reset_password",
            "seerr_post_auth_reset_password_guid",
            "seerr_post_user",
            "seerr_post_user_id_settings_password",
            "seerr_post_user_id_settings_permissions",
            "seerr_post_user_import_from_jellyfin",
            "seerr_post_user_import_from_plex",
            "seerr_put_user",
            "seerr_put_user_id",
            "tm_inventory_configure_key_auth",
            "tm_remote_setup_passwordless",
            "uptime_kuma_add_api_key",
            "uptime_kuma_change_password",
            "uptime_kuma_disable_2fa",
            "uptime_kuma_disable_api_key",
            "uptime_kuma_enable_api_key",
            "uptime_kuma_prepare_2fa",
            "uptime_kuma_save_2fa",
        ),
        Changes.RIGHTS,
    )
    | dict.fromkeys(
        (
            "dockerhub_resend_invite",
            "gitlab_share_project",
            "mealie_create_invite_token",
            "mealie_email_invitation",
            "nextcloud_create_share",
            "nextcloud_update_share",
        ),
        Changes.SHARING,
    )
)


#: The arguments of these tools that say who gets what, on which thing. They were read in
#: the connectors' own signatures; none of them holds a credential.
#: ``invite_id`` is the number of an invitation in the listed tools. Where it is itself the
#: way in, a tool that takes it is only listed after the name is taken out here.
_WHOM = frozenset(
    {
        *("user", "user_id", "username", "user_name", "email", "id", "item_id"),
        *("member", "membership_id", "invitees", "principal", "sa_name", "share_with"),
        *("role", "roles", "permission", "permissions", "scopes", "access_level"),
        *("group", "groups", "group_id", "group_name", "team", "team_id", "org"),
        *("group_access", "is_superuser", "is_system_auditor", "is_moderator", "admin"),
        *("enabled", "active", "is_active", "owner", "repo", "realm", "namespace"),
        *("project", "project_id", "host", "database_name", "organization_id"),
        *("path", "share_type", "share_id", "expire_date", "expires_at", "mount"),
        *("resource_type", "resource_name", "pattern_type", "operation"),
        *("secret_name", "client_id", "client_uuid", "token_id", "credential_id"),
        *("user_ids", "ids", "jellyfin_user_ids", "plex_ids", "user_groups"),
        *("is_administrator", "resource_id"),
        *("credential_type_id", "invite_id", "household", "folder", "is_admin"),
    }
)
_LONGEST = 140


def _place(path: str) -> str:
    """The last name of ``path`` in small letters: ``Policy.UserIds[0]`` is ``user_ids``."""
    name = re.sub(r"\[\d+\]", "", path).rpartition(".")[2]
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def names_whom(tool: str, path: str, value: object) -> bool:
    """Whether an approver of ``tool`` reads the value at ``path`` without a declaration.

    Only for a listed tool, and only a number, a yes or no, or one short printable line.
    """
    if changes_of(tool) is None or _place(path) not in _WHOM:
        return False
    if isinstance(value, str):
        return len(value) <= _LONGEST and value.isprintable()
    return isinstance(value, int)


def changes_of(tool: str) -> Changes | None:
    """What ``tool`` changes of credentials or rights, or ``None``."""
    return row_of(tool, LISTED)
