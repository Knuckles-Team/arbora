"""What the person says in a use case, and the calls that the steered model then makes."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from functools import cache
from itertools import chain
from pathlib import Path
from typing import Any

from arbora.api.ops.registry_factory import get_registry
from arbora.usecase.catalogue import CaseStep, UsecaseCase
from tests.scenarios import _use_case_sources as sources
from tests.scenarios._use_case_fleet import pack_index, server_of
from tests.scenarios._use_case_parts import parts
from tests.scenarios._use_case_systems import Systems, changes

RUNS = ("early", "later")
__all__ = [
    "catalogue",
    "changes_something",
    "declared_reads",
    "ordered",
    "orders",
    "words",
]

#: What the person adds to the question, because the case leaves it to them.
SAID: Mapping[str, str] = {
    "compare-with-other-tools": "The other tool is called Lanternflow. My repository is "
    "studio/workshop. Search the web, read its page, and then create one issue for the gap.",
    "newsletter-draft-and-send": "Subject: Spring at the workshop. Sender: "
    "hello@workshop.test. Body: Our new oak tables are here. Name: Spring update. "
    "I agree to the draft; create it, show it to me, and then schedule it.",
    "silence-the-noisy-alert": "Create the silence for two hours. My name is Ada.",
    "find-and-file-a-document": "Set the tag that is missing, please.",
    "outage-or-flapping": "The monitor is called checkout.",
    "plan-the-next-cycle": "The project is Workshop app.",
    "recurring-incidents-one-problem": "It is the incident {incident} of label-printer-2.",
    "compliance-gaps-to-act-on": "There is one assessment.",
    "which-answers-got-worse": "There is one test set with two runs.",
    "duplicate-vault-items": "Look for near-copies as well. Move only exact copies.",
    "channel-digest": "The team is platform. The channels are operations and managers.",
    "hand-a-task-to-agents": "The repository is studio/billing with the branch main. "
    "I approve what is clean and passes; merge it.",
    "paper-trade-recommendation": "As of now, in USD. Use the paper account.",
    "host-health-and-fix": "Restart the service that has failed.",
    "small-business-month-end": "Draft the payment of the oldest supplier invoice and "
    "submit it.",
    "offboard-a-person": "The realm is main and the GitHub organisation is studio. "
    "I agree to both removals.",
}


@cache
def _verbs() -> dict[str, str]:
    """The intent tool of each operation of arbora."""
    return {operation.id: operation.verb.value for operation in get_registry()}


def words(case_id: str, systems: Systems) -> str:
    """The words that the person adds to the question of the case."""
    return SAID.get(case_id, "").replace("{incident}", systems.incidents[0])


def ordered(cases: list[UsecaseCase], systems: Systems, packs: Path) -> dict[str, Any]:
    """The calls that the steered model makes for each part and for each step of a case.

    A run goes by the one or by the other, so each call stands here twice.
    """
    return {**ordered_parts(cases, systems, packs), **_ordered_steps(cases, systems)}


def ordered_parts(
    cases: list[UsecaseCase], systems: Systems, packs: Path
) -> dict[str, Any]:
    """The calls for each part of each case: together each call of the case once."""
    return {
        f"{case.id}/{number}": [
            *chain.from_iterable(orders(step, systems) for step in part.tools)
        ]
        for case in cases
        for number, part in enumerate(parts(case, packs))
    }


def _ordered_steps(cases: list[UsecaseCase], systems: Systems) -> dict[str, Any]:
    """The same for each step that has an agent of its own."""
    steps = ((case, step) for case in cases for step in case.steps if step.tool)
    return {
        f"{case.id}/step/{step.label}": orders(step, systems) for case, step in steps
    }


def orders(step: CaseStep, systems: Systems) -> list[dict[str, Any]]:
    """The calls of the steered model for one step."""
    if not step.connector:
        verb = _verbs()[step.tool]
        asked = sources.QUERIES if step.id == "ask" else ({},)
        return [{"verb": verb, "op": step.tool, "params": params} for params in asked]
    usual = _arguments(step.id, step.tool, systems)
    server = server_of(step.connector)
    return [
        {"server": server, "tool": step.tool, "arguments": {**usual, **more}}
        for more in _each(step.tool, systems)
    ]


def _each(tool: str, s: Systems) -> list[dict[str, Any]]:
    """What differs between the calls of one step, when it needs more than one."""
    runs = [{"dataset_name": s.dataset, "run_name": f"run-{n}"} for n in RUNS]
    several = {
        "langfuse_datasets_get_run": runs,
        "emerald_exchange_get_quote": [{"symbol": "HRBR"}, {"symbol": "OAKW"}],
    }
    return several.get(tool, [{}])


def _arguments(step: str, tool: str, s: Systems) -> dict[str, Any]:
    account = {"realm": "main", "user_id": s.person}
    repository = {"owner": "studio", "repo": "billing"}
    campaign = {
        "name": "Spring update",
        "subject": "Spring at the workshop",
        "from_email": "hello@workshop.test",
        "body": "Our new oak tables are here.",
        "lists": [s.list_id],
    }
    payment = {
        "party": "Oak Mill",
        "paid_amount": s.debts[0],
        "references": [{"reference_name": s.owed[0]}],
    }
    kept: dict[str, dict[str, Any]] = {
        "listmonk_get_list": {"list_id": s.list_id},
        "listmonk_get_campaign": {"campaign_id": s.campaign_id},
        "listmonk_start_campaign": {"campaign_id": s.campaign_id},
        "listmonk_create_campaign": {"data": campaign},
        "lgtm_create_silence": {
            "matchers": [{"name": "alertname", "value": s.alert, "isRegex": False}],
            "starts_at": s.moment(0),
            "ends_at": s.moment(120),
            "comment": "The repeats of one problem",
            "created_by": "Ada",
        },
        "paperless_ngx_global_search": {"query": "electricity march"},
        "paperless_ngx_get_document": {"document_id": s.document},
        "paperless_ngx_bulk_edit_documents": {
            "documents": [s.document],
            "method": "add_tag",
            "parameters": {"tag": s.tag},
        },
        "plane_list_cycles": {"project_id": s.project},
        "plane_list_work_items": {"project_id": s.project},
        "plane_list_cycle_work_items": {"project_id": s.project, "cycle_id": s.cycle},
        "nextcloud_list_events": {"calendar_url": "https://cloud.test/calendars/work/"},
        "vaultwarden_maintenance_plan_deduplication": {"loose": step == "near"},
        "mattermost_get_channel_by_name_for_team_name": {
            "team_name": "platform",
            "channel_name": "operations" if step == "src" else "managers",
        },
        "mattermost_get_posts_for_channel": {"channel_id": "ch-operations"},
        "mattermost_create_post": {
            "channel_id": "ch-managers",
            "message": f"Tonight: {s.ticket}",
        },
        "github_get_pull_requests": repository,
        "github_list_check_runs_for_ref": {**repository, "ref": "main"},
        "github_merge_pull_request": {**repository, "number": s.issue},
        "github_create_issue": {
            "owner": "studio",
            "repo": "workshop",
            "title": f"Add {s.feature}",
        },
        "github_get_org_members": {"org": "studio"},
        "github_remove_organization_member": {"org": "studio", "username": "jdoe-dsgn"},
        "emerald_exchange_get_stock_news": {
            "symbol": "HRBR",
            "start": s.day(-3),
            "end": s.day(0),
            "license_tag": "personal",
            "mode": "latest",
        },
        "sm_service_restart_service": {"service_name": "media-indexer"},
        "erpnext_create_document": {"doctype": "Payment Entry", "data": payment},
        "erpnext_submit_document": {"doctype": "Payment Entry", "name": "ACC-PAY-1"},
        "servicenow_get_incident": {"incident_id": s.incidents[0]},
        "langfuse_datasets_get_runs": {"dataset_name": s.dataset},
        "keycloak_list_users": {"realm": "main", "search": "jdoe-design"},
        "keycloak_get_user": account,
        "keycloak_delete_user": account,
        "web_search": {"query": "Lanternflow"},
        "web_fetch": {"request": {"url": "https://lanternflow.test/features"}},
    }
    if tool == "erpnext_list_documents":
        kinds = {
            "invoices": "Sales Invoice",
            "stock": "Bin",
            "owed": "Purchase Invoice",
        }
        return {"doctype": kinds[step]}
    return kept.get(tool, {})


def declared_reads(packs: Path) -> frozenset[str]:
    """The tools that every release which serves them declares as a read."""
    reads: dict[str, bool] = {}
    for pack in sorted(packs.glob("*.gz")):
        for (kind, name), entry in pack_index(pack).items():
            if kind == "tool":
                read = entry["annotations"].get("read_only_hint") is True
                reads[name] = read and reads.get(name, True)
    return frozenset(name for name, read in reads.items() if read)


@cache
def _reads() -> frozenset[str]:
    """What the packs declare as reads, and the proven reads that ask all the same.

    ``USE_CASE_READS`` names a file with one such tool on each line. A name alone is
    never a reason to take a tool for a read.
    """
    packs = os.environ.get("USE_CASE_PACKS")
    return _proven() | (declared_reads(Path(packs)) if packs else frozenset())


def _proven() -> frozenset[str]:
    path = os.environ.get("USE_CASE_READS")
    return frozenset(Path(path).read_text().split() if path else ())


def is_read(tool: str) -> bool:
    """Whether a statement says that ``tool`` only reads."""
    return tool in _reads()


def _changes(tool: str) -> bool:
    return changes(tool) and tool not in _reads()


def changes_something(tool: str) -> bool:
    """Whether an operation of arbora or a tool of a connector changes something.

    A tool that nobody knows changes something, unless its release declares it a read.
    """
    verb = _verbs().get(tool)
    return _changes(tool) if verb is None else verb not in {"find", "ask", "why"}


def catalogue() -> list[UsecaseCase]:
    """The cases of ``USE_CASE_CATALOGUE`` that work today."""
    path = os.environ.get("USE_CASE_CATALOGUE")
    held = json.loads(Path(path).read_text())["use_cases"] if path else []
    cases = [UsecaseCase.model_validate(sources.with_steps(case)) for case in held]
    return [case for case in cases if case.availability == "works_today"]
