"""The catalogue's questions served as native fastmcp prompts (ARBORA-FLEET-R099).

Each question becomes a native prompt named ``usecase/<question-id>`` in the
ARBORA-FLEET-R044.2 shape: a title, tags, and ``_meta`` under
``team.knuckles/usecase`` carrying the id, class, required connectors, agent
prompts, hop graph and approval steps (ARBORA-FLEET-R099.1). ``prompts/get``
returns the directive that drives the named agent prompts through the hop graph
and stops at each approval step.

Questions with no required connector are listed from the first start of a fresh
install (ARBORA-FLEET-R099.2). A connector question is listed only when every
connector it requires is admitted to the multiplexer; onboarding a connector
adds the questions it completes, removal withdraws the questions that need it,
and each change sends the prompts list-changed notification
(ARBORA-FLEET-R099.3). The controller adds no agent the catalogue does not
name (``contracts/usecase-agent-coverage.md``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from fastmcp.prompts import Prompt

from arbora.usecase.catalogue import (
    ARBORA_OWNER,
    UsecaseCatalogue,
    UsecaseQuestion,
    uncovered_builtin_agents,
)
from arbora.usecase.hop_graph import UsecaseHopGraph, hop_graph_for

logger = logging.getLogger(__name__)

__all__ = [
    "USECASE_META_KEY",
    "USECASE_PROMPT_PREFIX",
    "UsecasePromptChange",
    "UsecasePromptController",
    "build_usecase_prompt",
    "render_usecase_directive",
    "usecase_prompt_name",
]

#: The reverse-DNS ``_meta`` key carrying a use-case prompt's contract
#: (the ARBORA-FLEET-R044.2 pattern, under this prompt family's own key).
USECASE_META_KEY = "team.knuckles/usecase"

#: Every served prompt of this family is named ``usecase/<question-id>``.
USECASE_PROMPT_PREFIX = "usecase/"

_JOIN_READS = MappingProxyType(
    {
        "EXISTS": "connected",
        "INFERRABLE": "inferred",
        "MISSING": "Not connected yet",
    }
)


def usecase_prompt_name(question_id: str) -> str:
    """The prompt name of one question (ARBORA-FLEET-R099.1)."""
    return f"{USECASE_PROMPT_PREFIX}{question_id}"


def _approval_step_text(action: Any) -> str:
    if isinstance(action, str):
        return action
    if isinstance(action, dict):
        parts = []
        for key in ("action", "name", "step", "description", "approval"):
            value = action.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
                break
        gate = action.get("approval")
        if isinstance(gate, str) and gate.strip() and gate.strip() not in parts:
            parts.append(f"approval: {gate.strip()}")
        return " · ".join(parts) if parts else str(action)
    return str(action)


def _directive_opening(question: UsecaseQuestion) -> list[str]:
    lines = [
        question.title or question.id,
        "",
        question.question or f"Run use case {question.id}.",
        "",
    ]
    if question.role:
        lines += [f"Who asks: {question.role}.", ""]
    return lines


def _directive_agents(question: UsecaseQuestion) -> list[str]:
    if not question.agents:
        return []
    return [
        "Run it with these agents (each is a served prompt):",
        *(f"- {agent}" for agent in question.agents),
        "",
        "Ask each agent through its own prompt; an agent this catalogue does",
        "not name is not yours to invent.",
        "",
    ]


def _directive_stages(question: UsecaseQuestion, graph: UsecaseHopGraph) -> list[str]:
    lines = [
        f"Drive the hops in dependency order ({len(graph.stages)} parallel stages,"
        f" critical path {graph.critical_path_length} hops):"
    ]
    for stage_number, stage in enumerate(graph.stages, start=1):
        rendered = ", ".join(
            f"{node} ({question.hops[int(node.removeprefix('hop-')) - 1].node})"
            for node in stage
        )
        lines.append(f"- Stage {stage_number}: {rendered}")
    lines += [
        "A hop starts only after every hop it depends on has finished.",
        "",
    ]
    return lines


def _directive_joins(question: UsecaseQuestion) -> list[str]:
    connected: list[str] = []
    not_connected: list[str] = []
    for position, hop in enumerate(question.hops, start=1):
        read = _JOIN_READS.get(hop.join_state, hop.join_state or "unmarked")
        label = f"hop {position} {hop.node} [{read}]"
        if hop.join_ref:
            label += f" ({hop.join_ref})"
        if hop.join_state == "MISSING":
            not_connected.append(label)
        else:
            connected.append(label)
    lines: list[str] = []
    if connected:
        lines += ["Works today:", *(f"- {item}" for item in connected), ""]
    if not_connected:
        lines += [
            "Not connected yet (each names its proposed row in the catalogue's gap ledger):",
            *(f"- {item}" for item in not_connected),
            "",
        ]
    return lines


def _directive_closing(question: UsecaseQuestion) -> list[str]:
    lines: list[str] = []
    if question.actions:
        lines += [
            "Stop at each approval step and hand it to the operator:",
            *(f"- {_approval_step_text(action)}" for action in question.actions),
            "",
        ]
    if question.competency_question is not None:
        lines += ["Competency query:", str(question.competency_question), ""]
    lines += [
        "Read with `ask`, locate tools with `find`, run admitted connectors with",
        "`act`; the agents run through the run loop. Report what the runs proved,",
        "and report a refusal code instead of working around the door.",
    ]
    return lines


def render_usecase_directive(question: UsecaseQuestion) -> str:
    """The prompt text: drive the agent prompts through the hop graph.

    The text is derived only from the question block — never invents a name —
    and reads the joins the way ORG-CATALOGUE-R010 does: what works today
    first, then what is Not connected yet with its proposed row.
    """
    graph: UsecaseHopGraph = hop_graph_for(question)
    parts = [
        _directive_opening(question),
        _directive_agents(question),
        _directive_stages(question, graph),
        _directive_joins(question),
        _directive_closing(question),
    ]
    return "\n".join(line for part in parts for line in part)


def build_usecase_prompt(question: UsecaseQuestion) -> Prompt:
    """One question as a native prompt (the ARBORA-FLEET-R044.2 shape)."""
    graph = hop_graph_for(question)

    def render() -> str:
        return render_usecase_directive(question)

    tags = {"prompt", "usecase", question.class_}
    meta = {
        USECASE_META_KEY: {
            "id": question.id,
            "class": question.class_,
            "required_connectors": list(question.required_connectors),
            "agents": list(question.agents),
            "hop_graph": graph.as_task_graph(),
            "approval_steps": [
                _approval_step_text(action) for action in question.actions
            ],
        }
    }
    return Prompt.from_function(
        render,
        name=usecase_prompt_name(question.id),
        title=question.title or question.id,
        description=question.question or f"Use case {question.id}.",
        tags=tags,
        meta=meta,
    )


@dataclass(frozen=True, slots=True)
class UsecasePromptChange:
    """What one refresh added and withdrew (ARBORA-FLEET-R099.3)."""

    added: tuple[str, ...] = ()
    withdrawn: tuple[str, ...] = ()

    @property
    def any(self) -> bool:
        return bool(self.added or self.withdrawn)


class UsecasePromptController:
    """Serves the catalogue's questions on one MCP server, gated on admission.

    ``admitted_servers`` is the multiplexer's admitted set — the same set the
    onboarding pass admits connectors against. The controller registers the
    native questions at construction (ARBORA-FLEET-R099.2), registers a
    connector question when its last required connector is admitted and removes
    it when one is withdrawn (ARBORA-FLEET-R099.3), and notifies listening
    clients of every change through the prompts list-changed notification.
    """

    def __init__(
        self,
        mcp: Any,
        catalogue: UsecaseCatalogue,
        admitted_servers: Callable[[], Iterable[str]],
    ) -> None:
        self._mcp = mcp
        self._catalogue = catalogue
        self._admitted = admitted_servers
        self._served: dict[str, Prompt] = {}

    @property
    def served_question_ids(self) -> frozenset[str]:
        return frozenset(self._served)

    def uncovered_agents(self) -> tuple[str, ...]:
        """The built-in agents no listed question names (ARBORA-FLEET-R099.4)."""
        return uncovered_builtin_agents(self._catalogue)

    def refresh(self) -> UsecasePromptChange:
        """Align the served prompts with the admitted set; return the change."""
        admitted = frozenset(self._admitted())
        wanted = {
            question.id
            for question in self._catalogue.questions
            if question.is_native or self._catalogue.unlocks_when(question, admitted)
        }
        added: list[str] = []
        withdrawn: list[str] = []
        for question_id in sorted(wanted - self._served.keys()):
            question = self._catalogue.question(question_id)
            prompt = build_usecase_prompt(question)
            self._mcp.add_prompt(prompt)
            self._served[question_id] = prompt
            added.append(question_id)
        for question_id in sorted(self._served.keys() - wanted):
            self._mcp.local_provider.remove_prompt(usecase_prompt_name(question_id))
            del self._served[question_id]
            withdrawn.append(question_id)
        if added or withdrawn:
            logger.info(
                "use-case prompts: added %s, withdrew %s (%d served)",
                added,
                withdrawn,
                len(self._served),
            )
        return UsecasePromptChange(tuple(added), tuple(withdrawn))

    async def refresh_and_notify(self) -> UsecasePromptChange:
        """Refresh, and send the prompts list-changed notification on a change.

        Delivery follows the two paths the MCP server has: a request in flight
        answers through its context, and a background refresh (the onboarding
        pass runs off the serving loop) publishes through the server's own
        notification, which reaches every listening client.
        """
        change = self.refresh()
        if not change.any:
            return change
        try:
            from fastmcp.server.dependencies import get_context
            from mcp import types as mcp_types

            context = get_context()
            await context.send_notification(mcp_types.PromptListChangedNotification())
        except RuntimeError:
            # No request in flight: the server-level publish below carries it.
            pass
        except Exception as exc:
            logger.warning(
                "use-case prompts list-changed notification failed to send: %s",
                type(exc).__name__,
                exc_info=True,
            )
        try:
            await self._mcp.notify_prompts_changed()
        except Exception as exc:
            logger.warning(
                "use-case prompts changed publish failed: %s",
                type(exc).__name__,
                exc_info=True,
            )
        return change


def serve_builtin_agents(
    mcp: Any, catalogue: UsecaseCatalogue, admitted: Callable[[], Iterable[str]]
) -> UsecasePromptController:
    """Bind the controller and serve the native questions at once.

    The fresh-install first start (ARBORA-FLEET-R099.2): the native questions
    are listed before any connector is onboarded, and the built-in agents
    coverage of ARBORA-FLEET-R099.4 is reported by name when the catalogue
    leaves one of arbora's own prompts without a question.
    """
    controller = UsecasePromptController(mcp, catalogue, admitted)
    controller.refresh()
    uncovered = controller.uncovered_agents()
    if uncovered:
        logger.warning(
            "use-case catalogue leaves built-in agents without a question: %s",
            ", ".join(f"{ARBORA_OWNER}/prompts/{stem}" for stem in uncovered),
        )
    return controller
