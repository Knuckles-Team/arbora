"""Which arguments of arbora's own operations an approver reads (ARBORA-OPS-R918.18).

A closed list: an operation shows the arguments named here and nothing else, so a new
argument stays hidden until somebody decides that an approver may read it. Even a shown
value passes the mask for credentials first. Left out on purpose are free configuration
beyond the parts in ``SHOWN_INSIDE``, e-mail addresses, signatures and proofs.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = ["SHOWN_INSIDE", "SHOWN_NAMES"]


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


_DEFINED = MappingProxyType(
    {
        # How far a program goes on with its changes.
        "agents.tasks.more_changes": "run_id tool sent up_to",
        # Who may do what.
        "access.elevation.approve": "elevation_id request_digest",
        "access.elevation.revoke": "elevation_id",
        "approvals.receipt.issue": "approval_id operation proposal_digest",
        "approvals.rules.remove": "action_kind",
        "approvals.rules.set": "action_kind required_role quorum gate_class expiry_ms",
        "identity.api_keys.revoke": "key_id",
        "identity.groups.set_members": "group_id add remove",
        "identity.groups.upsert": "group_id name roles mfa_required",
        "identity.mode.transition_step": "to expected_epoch issuer_kid ack local_fallback",
        "identity.mode_transition": "to expected_epoch",
        "identity.policy.set": "expected_epoch password_min_chars registration_policy local_fallback",
        "identity.providers.delete": "provider_id",
        "identity.providers.upsert": "provider_id kind display_name enabled email_domains jit_policy order rules",
        "identity.roles.assign": "user_id role_id",
        "identity.roles.remove": "user_id role_id",
        "identity.roles.upsert": "role scopes description",
        "identity.service_accounts.create": "username display_name roles",
        "identity.service_accounts.deprovision": "service_account_id",
        "identity.service_accounts.disable": "service_account_id",
        "identity.sessions.revoke": "session_id reason",
        "identity.users.create": "username display_name roles groups",
        "identity.users.deprovision": "user_id",
        "identity.users.disable": "user_id",
        "identity.users.enable": "user_id directory_too",
        "identity.users.force_logout": "user_id",
        "identity.users.unlock": "user_id",
        "messaging.links.remove": "link_id",
        "messaging.links.revoke": "link_id",
        "messaging.send": "platform channel_id text",
        "policy.action_rules.remove": "rule_id effect",
        "policy.bundle.bind": "name",
        "wire_access.grant": "identity principal_ref",
        "wire_access.revoke": "identity",
        # Connectors and other servers.
        "a2a.peer.delete": "name",
        "apps.admit": "app_name source_id source_version prior_connector tenant_scope approve dry_run",
        "apps.retire_connector": "run_id approve",
        "fleet.deploy_watch.dispatch": "service",
        "fleet.reconcile.run": "intent dry_run",
        "fleet.server.admit": "name definitions_digest",  # and the tools by group
        "fleet.server.disable": "name",
        "fleet.server.enable": "name",
        "fleet.server.release_hold": "name",
        "fleet.server.remove": "name",
        "fleet.server.set_readers": "name readers replaces writers replaces_writers",
        "fleet.server.approve_endpoint": "name endpoint endpoint_digest",
        "fleet.server.set_system": "name system replaces",
        "fleet.servers.register": "name",
        "fleet.servers.remove": "name",
        "fleet.servers.update": "name",
        "ingest.sources.connections.delete": "connection_id",
        "ingest.sources.mapping.approve": "connection_id mapping_digest",
        "specialists.install": "provider package",
        # Deletes and other steps back.
        "agents.library.delete": "id kind expected_revision",
        "capacity.lease.revoke": "lease_id reason",
        "chats.delete": "chat_id",
        "dashboard.delete": "id expected_revision",
        "entity.approve_link": "left right",
        "memories.correct": "memory_id text",
        "memories.delete": "memory_id",
        "memories.keep": "text",
        "memories.switch": "enabled",
        "memory.delete": "namespace scope key",
        "ontology.object_sets.delete": "name",
        "query.workspace.delete": "name reason",
        "roles.instances.retire": "instance_id",
        "schedules.delete": "name",
        "semantic.bindings.unbind": "binding_id expected_generation",
        "workspace.files.delete": "path",
        # Money.
        "finance.delegation.grant": "grant expires_in_s",
        "finance.delegation.revoke": "grant",
        "market.order.confirm": "proposal_id candidate_revision snapshot_digest required_gate_manifest_digest manifest_gate_ids gate_receipts expected_promoted_revision",
        "order.proposal.confirm": "proposal_id admission_digest approver_set_digest",
        "orders.change": "order_id action account_id quantity limit_price",
        "orders.paper_submit": "account_id symbol side qty order_type limit_price mode",
        "positions.change": "position_id account_id target_quantity",
        "wallet.operate": "intent confirmation",
        # The host and what runs on it.
        "bundle.import": "bundle_ref target_graph_prefix on_conflict",
        "capacity.throttle.set_mode": "child operation_class mode",
        "deploy.manifest.apply": "name target plan_digest approval_elevation_id",
        "deploy.placement.apply": "target components reuse_components plan_digest",
        "deploy.promotions.apply": "artifact source_env target_env target components plan_digest",
        "inventory.endpoints.transition": "host service event inventory_digest",
        "ops.backup": "label",
        "approvals.bypass.on": "session minutes",
        "ops.config.set": "key",
        "ops.hooks.install": "agents",
        "ops.hooks.uninstall": "agents",
        "ops.maintenance.run": "ids delete evict_threshold half_life_ms",
        "ops.process.terminate": "run_id process_id evidence_digest",
        "project.mode.set": "repository mode reason",
        "roles.settings.set": "record value expected_version",
        "secrets.sync": "service env_keys",
        # Released work.
        "evolution.proposals.decide": "proposal_id decision proposal_digest reason",
        "policy.retire": "receipt_digest",
        "policy.review.approve": "repository path commit blob_digest author approved",
        "source.commit": "repository branch message paths base_head",
        "source.edit_symbol": "repo branch base_rev message",
        "source.land": "repository branch changeset",
        "source.revert": "repository branch changeset",
        "write_back.proposal.approve": "queue_id proposal_id",
    }
)

SHOWN_NAMES: Mapping[str, frozenset[str]] = MappingProxyType(
    {op_id: _names(text) for op_id, text in _DEFINED.items()}
)

#: Where a server is reached and what it starts.
_SERVER = MappingProxyType(
    {"config": _names("url transport command args allowed_private_hosts")}
)
#: The same for an operation whose arguments are the configuration themselves.
_SERVER_ITSELF = MappingProxyType(
    {
        "": _names("name kind url transport command args allowed_private_hosts"),
        "auth": _names("kind header secret_ref"),
    }
)

#: The parts an approver reads of an argument that holds free configuration. The empty name
#: stands for the arguments as a whole.
SHOWN_INSIDE: Mapping[str, Mapping[str, frozenset[str]]] = MappingProxyType(
    {
        "fleet.server.register": _SERVER_ITSELF,
        "fleet.server.update": _SERVER_ITSELF,
        "fleet.servers.register": _SERVER,
        "fleet.servers.update": _SERVER,
        "identity.providers.upsert": {
            "config_json": _names("issuer client_id provisioner")
        },
    }
)
