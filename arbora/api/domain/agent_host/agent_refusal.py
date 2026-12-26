"""Why an agent may not start, as one closed list for every door (ARBORA-OPS-R872)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.refusal_shapes import SENTENCE

__all__ = [
    "AgentStartRefused",
    "refusal_sentence",
    "refuse_named_workflow",
    "template_refusal",
]

_TEXT: Mapping[str, str] = MappingProxyType(
    {
        "agent_check_unavailable": "The agent could not be checked, so it was not started. Try again later.",
        "arbora_may_not_ask": "Arbora is not allowed to ask {what}. This is a fault in arbora, please report it. Nothing was started.",
        "agents_stopped": "All agents are stopped, by you or by an administrator, so none can start. agents.autonomy.state says by whom. Whoever stopped them can allow them again with agents.autonomy.lift.",
        "agent_not_found": "There is no agent with this name.",
        "agent_not_set_up": "This built-in agent is not set up in this workspace, so it can not run.",
        "agent_being_set_up": "Arbora is still setting up this built-in agent. Try again in a moment.",
        "agent_set_up_fails": "Arbora can not set up this built-in agent at the moment and keeps trying. An operator finds the cause under `publications` in /health/ready and in the log of arbora.",
        "agent_removed": "This agent was removed, so it can not run.",
        "agent_changed": "This name belongs to a built-in agent, which runs only as arbora ships it. Save your version under a new name.",
        "agent_name_not_exact": "This is not the exact name of a built-in agent. Use the name as it is listed.",
        "agent_routed_elsewhere": "The request was routed to another agent than the one it names, so it was not started.",
        "agent_without_skill": "This agent names no skill, so it can not run.",
        "agent_skill_not_allowed": "This agent uses a skill that is neither shipped with arbora nor approved, so it can not run.",
        "agent_tool_not_offered": "This agent names a tool that a run can not offer.",
        "agent_part_removed": "A tool, skill or other part of this agent was removed, so it can not run.",
        "agent_runtime_not_applied": "This agent sets limits, model settings or contracts in `runtime`, which a run does not apply yet. Save it without them.",
        "agent_model_not_applied": "This agent names a model in `model_profile` or `model_identity` that a run does not use yet. Save it with the model profile that arbora ships.",
        "agent_ontology_not_applied": "This agent names an entry in `ontologies` that a run does not use yet. Save it with the ontology that arbora ships.",
        "agent_without_instructions": "The instructions of this agent are missing or do not match their record, so it can not run.",
        "agent_not_published_here": "A part of this built-in agent was not published by this arbora, so it can not run. An operator must remove that part; arbora then publishes it again at its next start.",
        "agent_moved": "The agent was changed after this run was accepted. Start a new run.",
        "person_without_access": "You have no access to start agents in this workspace. Ask an administrator to give you access.",
        "person_runs_not_available": "Agents can not run under your account with this version of the engine. Nothing was started. Ask an operator to update the engine.",
        "workflow_not_here": "This request can not name a workflow. Start the workflow with agents.run and its workflow_id.",
        "agent_start_needs_a_person": "Only a person can start this agent. A schedule, a program or another agent can not.",
        "budget_only_by_a_person": "An agent works from the budget of the run that started it and can not name one. Nothing was started.",
        "run_had_files": "Arbora does not keep the files of a run, so it can not go on with this one. Start a new run with the files.",
        "run_sent_calls": "An agent of this run sent an approved call and has no result, so arbora does not begin it again by itself. Look at what was done and start a new run for the rest.",
        "agent_template_not_found": "There is no agent template with this name.",
        "agent_connector_not_proven": "Arbora has not proven the connector of this agent, so the agent was not started.",
        "agent_needs_arguments": "The prompt of this agent has arguments, and arbora can not ask for them yet. Nothing was started.",
        "agent_without_tools": "This agent names no tool that its connector offers, so it can not run.",
        "agent_not_startable": "The description of this agent holds something that arbora does not know, so it can not run.",
        "agent_limits_tightened": "The template of this agent became stricter after the agent was made, so it takes no new work. Make it of its template again.",
        "plan_not_found": "You were not shown a plan with this reference, or it is gone. Nothing was started. Ask agents.plan again and start the new plan.",
        "plan_expired": "This plan is too old to start. Nothing was started. Ask agents.plan again and start the new plan.",
        "plan_agent_changed": "This agent was changed after the plan was shown. Nothing was started. Ask agents.plan again and start the new plan.",
        "plan_agent_gone": "This agent of the plan can not start any more. Nothing was started. Ask agents.plan again and start the new plan.",
        "agent_definition_missing": "This run does not say which version of the agent it was accepted with. Start a new run.",
    }
)


_SENTENCES: Mapping[str, str] = MappingProxyType(
    {reason: text.replace("{what}", "this") for reason, text in _TEXT.items()}
)

#: The refusals that are no decision about the agent. The first two can succeed a little
#: later; the last is a fault of arbora, and another try never helps.
_OTHER_CODES: Mapping[str, tuple[str, Mapping[str, Any]]] = MappingProxyType(
    {
        "agent_being_set_up": ("UNAVAILABLE", {"retry_after_s": 1}),
        "agent_set_up_fails": ("UNAVAILABLE", {"retry_after_s": 300}),
        "agent_check_unavailable": ("UNAVAILABLE", {"retry_after_s": 5}),
        "arbora_may_not_ask": ("UNAVAILABLE", {}),
    }
)


#: Why the engine says that no agent can be made of a template.
_BLOCKED: Mapping[str, str] = MappingProxyType(
    {
        "prompt_arguments": "agent_needs_arguments",
        "no_tool": "agent_without_tools",
        "no_skill": "agent_without_skill",
    }
)


def _next_step(agent: str, text: str) -> str:
    """``text`` as every door passes it on; a template is named as one of its connector."""
    connector, slash, prompt = agent.partition("/")
    named = f"{prompt} of {connector}: {text}" if slash else f"{agent}: {text}"
    return named if agent and SENTENCE.fullmatch(named) else text


class AgentStartRefused(OperationRefused):
    """An agent that may not start; ``reason`` is a closed code with a plain text."""

    def __init__(self, reason: str, what: str = "this", *, agent: str = "") -> None:
        """``agent`` names the one that is refused, where a start needs several."""
        self.reason = reason
        text = _TEXT[reason].replace("{what}", what)
        self.agent, self.text = agent, f"{agent}: " * bool(agent) + text
        next_step = _next_step(agent, text)
        details = {"reason": reason, "message": self.text, "next_step": next_step}
        code, again = _OTHER_CODES.get(reason, ("POLICY_DENIED", {}))
        super().__init__(code, {**details, **again})


def refusal_sentence(reason: str) -> str | None:
    """The plain text of a closed start refusal, ``None`` for any other code."""
    return _SENTENCES.get(reason)


def template_refusal(entry: Mapping[str, Any]) -> str | None:
    """Why no run starts from this template, as far as the entry itself says it."""
    if entry.get("lifecycle") != "published":
        return "agent_removed"
    if entry.get("blocked"):
        return _BLOCKED.get(str(entry["blocked"]), "agent_not_startable")
    origin = entry.get("origin")
    if not (isinstance(origin, Mapping) and origin.get("connector")):
        # A template that somebody wrote by hand names no pack that arbora could prove.
        return "agent_connector_not_proven"
    return None


def refuse_named_workflow(metadata: Mapping[str, Any], *keys: str) -> None:
    """Refuse a workflow that this door would neither resolve nor run."""
    if any(key in metadata for key in keys):
        raise AgentStartRefused("workflow_not_here")
