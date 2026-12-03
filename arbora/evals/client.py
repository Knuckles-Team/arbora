"""The client loop: one task through the six intent tools (ARBORA-FLEET-R094.1).

The loop has no retry beyond the call budget. It exposes only the six intent tools
to the model. The door and the model are ports; the concrete MCP door and the
chat-completions model are the ones the harness binds.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from arbora.api.mcp.descriptions import VERB_DESCRIPTIONS
from arbora.api.mcp.verbs import PARAMETERS, VERBS
from arbora.evals.profile import Profile
from arbora.evals.tasks import Task
from arbora.evals.transcript import Call, Final, Transcript

SYSTEM_PROMPT = (
    "You operate a platform through six tools. Call find first when unsure; copy "
    "its example call and change the values. Answer in plain words when done."
)
#: A tool result handed back to the model is bounded to this many characters.
RESULT_LIMIT = 4000


class Door(Protocol):
    """The sandbox door as an MCP client sees it."""

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class Model(Protocol):
    """One model turn over the conversation so far."""

    async def step(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelStep: ...


@dataclass(frozen=True, slots=True)
class ModelStep:
    """Either one tool call, or a final answer in ``text``."""

    tool: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    text: str = ""


def tool_definitions() -> list[dict[str, Any]]:
    """The six intent tools, and nothing else, in chat-completions form."""
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": VERB_DESCRIPTIONS[name],
                "parameters": dict(PARAMETERS),
            },
        }
        for name in VERBS
    ]


def _bounded(result: dict[str, Any]) -> str:
    return json.dumps(result, sort_keys=True, default=str)[:RESULT_LIMIT]


async def run_task(
    task: Task, door: Door, model: Model, profile: Profile, suite_digest: str
) -> Transcript:
    """Run one task; record every call, result and model output."""
    transcript = Transcript(
        task_id=task.id,
        profile=profile.name,
        seed=profile.seed,
        suite_digest=suite_digest,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": task.prompt},
    ]
    tools = tool_definitions()
    for _ in range(profile.max_turns):
        step = await model.step(messages, tools)
        if step.tool is None:
            transcript.final = Final(answer=step.text)
            break
        result = await door.call(step.tool, dict(step.arguments))
        transcript.calls.append(
            Call(
                tool=step.tool,
                arguments=dict(step.arguments),
                result=result,
                model_output=step.text,
            )
        )
        call_id = f"call_{len(transcript.calls)}"
        messages.append(
            {
                "role": "assistant",
                "content": step.text,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": step.tool,
                            "arguments": json.dumps(step.arguments, sort_keys=True),
                        },
                    }
                ],
            }
        )
        messages.append(
            {"role": "tool", "tool_call_id": call_id, "content": _bounded(result)}
        )
    return transcript


class McpDoor:
    """The door over MCP on the sandbox no-auth route."""

    def __init__(self, url: str) -> None:
        self._url = url

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        from fastmcp import Client

        # release-gate: the sandbox door is Arbora's own MCP endpoint, not a connector, so no connector is launched or attached
        async with Client(self._url) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
        payload = result.structured_content
        return payload if isinstance(payload, dict) else {"ok": False}


class ChatModel:
    """A standard chat-completions endpoint; the URL and key come from the environment."""

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        profile: Profile,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._api_key = api_key
        self._profile = profile
        self._transport = transport

    async def step(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelStep:
        body = {
            "model": self._profile.model_id,
            "messages": messages,
            "tools": tools,
            "temperature": self._profile.temperature,
            "seed": self._profile.seed,
            "max_tokens": self._profile.max_output_tokens,
        }
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        async with httpx.AsyncClient(transport=self._transport, timeout=120) as http:
            response = await http.post(
                f"{self._endpoint}/chat/completions", json=body, headers=headers
            )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        text = message.get("content") or ""
        if not calls:
            return ModelStep(text=text)
        function = calls[0]["function"]
        raw = function.get("arguments") or "{}"
        arguments = json.loads(raw) if isinstance(raw, str) else dict(raw)
        return ModelStep(tool=function["name"], arguments=arguments, text=text)
