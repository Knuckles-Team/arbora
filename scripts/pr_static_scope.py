#!/usr/bin/env python3
"""Print the static architecture and import-scan tests every pull request runs.

The pull-request fast subset narrows the suite to the tests a diff maps to, so
a change that breaks a repository-wide rule from a file the rule's own test does
not map to would pass the pull request and fail on main. These tests read source
and manifests only (about a minute together), so the release workflow runs them
on every pull request whatever the diff touches.

One path per line, relative to the repository root. ``tests/architecture`` is
included whole; the rest are listed in ``STATIC_SCAN_TESTS``.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ARCHITECTURE_DIR = "tests/architecture"

STATIC_SCAN_TESTS: tuple[str, ...] = (
    "tests/a2a/test_first_party_facade.py",
    "tests/access/test_approval_leases.py",
    "tests/access/test_service_imports.py",
    "tests/api/test_connector_door.py",
    "tests/api/test_decide_wire_shape.py",
    "tests/api/test_engine_methods_exist.py",
    "tests/api/test_error_code_closure.py",
    "tests/api/test_inner_calls.py",
    "tests/api/test_lease_and_job_wire.py",
    "tests/api/test_owned_namespaces.py",
    "tests/api/test_recommendation_order_outlet.py",
    "tests/api/test_sql_read_only.py",
    "tests/control_plane/test_boundary.py",
    "tests/core/test_own_python.py",
    "tests/core/test_providers.py",
    "tests/deployment/test_deploy_cli.py",
    "tests/deployment/test_host_config.py",
    "tests/deployment/test_real_boot_fixture.py",
    "tests/deployment/test_release_workflow_sources.py",
    "tests/docs/test_identity_runbook.py",
    "tests/fleet/test_harvest_inventory.py",
    "tests/fleet/test_mcp_resource_receipt_source.py",
    "tests/fleet/test_multiplexer_boundary.py",
    "tests/fleet/test_multiplexer_collaborators.py",
    "tests/fleet/test_no_duplicate_skill_prompt_harvest.py",
    "tests/fleet/test_no_harvest_remains.py",
    "tests/fleet/test_service_addresses.py",
    "tests/gateway/test_dashboard_api.py",
    "tests/harness_plugins/test_credential_machine.py",
    "tests/harness_plugins/test_install_state_machine.py",
    "tests/identity/test_client_registrar.py",
    "tests/identity/test_first_approver.py",
    "tests/identity/test_identity_ports_boundary.py",
    "tests/identity/test_port_only_dependents.py",
    "tests/identity/test_tenant_resolution.py",
    "tests/inventory/test_lifecycle_evidence.py",
    "tests/mcp_server/test_browser_composition.py",
    "tests/mcp_server/test_catalog_warmup.py",
    "tests/mcp_server/test_engine_wiring_gate.py",
    "tests/mcp_server/test_harness_ports.py",
    "tests/mcp_server/test_late_gateway_parity.py",
    "tests/mcp_server/test_shared_modules.py",
    "tests/mcp_server/test_task_plan_receipts.py",
    "tests/mcp_server/test_using_arbora_matches_served_contract.py",
    "tests/messaging/test_import_boundary.py",
    "tests/pin_lag/test_question_kind_wire.py",
    "tests/security/test_credential_lease_machine.py",
    "tests/security/test_local_access.py",
    "tests/security/test_named_secrets.py",
    "tests/security/test_own_credential_at_the_door.py",
    "tests/security/test_who_uses_a_session.py",
    "tests/test_bound_client.py",
    "tests/test_component_registry_boundary_seeds.py",
    "tests/test_connector_pack_typed_publisher.py",
    "tests/test_dependency_floors.py",
    "tests/test_engine_words_real_engine.py",
    "tests/test_environment_reads.py",
    "tests/test_package_layout.py",
    "tests/test_run_records.py",
)

#: Directories the fast subset runs whole. Their tests that boot a real engine or
#: stack carry the ``real_boot`` marker, which the pull-request run deselects
#: (``-m "not real_boot"``); the full suite on main and nightly still runs them.
FAST_SUBSET_DIRS: tuple[str, ...] = ("tests/deployment",)

# A test file that parses or walks repository source is a static scan.
SCAN_MARKERS = re.compile(
    r"ast\.(?:parse|walk)\(|rglob\(.\*\.py|\.glob\(.\*\*/\*\.py|import_scan"
)


def static_scan_tests(root: Path = ROOT) -> list[str]:
    """Every static-scan test file, as sorted repository-relative paths."""
    architecture = {
        path.relative_to(root).as_posix()
        for path in (root / ARCHITECTURE_DIR).rglob("test_*.py")
    }
    return sorted(architecture | set(STATIC_SCAN_TESTS) | set(FAST_SUBSET_DIRS))


def main() -> int:
    missing = [path for path in static_scan_tests() if not (ROOT / path).exists()]
    if missing:
        print(f"pr_static_scope: listed tests do not exist: {missing}", file=sys.stderr)
        return 1
    print("\n".join(static_scan_tests()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
