"""The two network adapters of the harness: a chat-completions model and the MCP door (ARBORA-FLEET-R094.1)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from arbora.core.answer_json import answer_default
from arbora.core.environment import read_reference
from arbora.evals.client import Action
from arbora.evals.profile import Profile
from arbora.evals.score import Call

_TOOL_SPEC: Mapping[str, Any] = MappingProxyType(
    {
        "type": "function",
        "function": {
            "parameters": {
                "type": "object",
                "properties": {
                    "op": {"type": "string"},
                    "intent": {"type": "string"},
                    "params": {"type": "object"},
                    "plan_ref": {"type": "string"},
                    "execute": {"type": "boolean"},
                },
            }
        },
    }
)


class ChatCompletionsModel:
    """A model behind a standard chat-completions endpoint; only the six tools are offered."""

    def __init__(self, profile: Profile, endpoint: str) -> None:
        self.profile, self.endpoint = profile, endpoint.rstrip("/")

    def _messages(self, prompt: str, history: Sequence[Call]) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
        for index, call in enumerate(history):
            ident = f"call-{index}"
            messages.append(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": ident,
                            "type": "function",
                            "function": {
                                "name": call.tool,
                                "arguments": json.dumps(call.arguments),
                            },
                        }
                    ],
                }
            )
            body = {"code": call.code, "details": call.details, "value": call.value}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": ident,
                    "content": json.dumps(body, default=answer_default),
                }
            )
        return messages

    async def next_action(
        self, prompt: str, history: Sequence[Call], tools: Sequence[str]
    ) -> Action:
        import httpx

        headers: dict[str, str] = {}
        key = read_reference(self.profile.api_key_env)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {
            "model": self.profile.model_id,
            "messages": self._messages(prompt, history),
            "tools": [
                {**_TOOL_SPEC, "function": {**_TOOL_SPEC["function"], "name": name}}
                for name in tools
            ],
            "temperature": self.profile.temperature,
            "seed": self.profile.seed,
            "max_tokens": self.profile.max_output_tokens,
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            reply = await client.post(
                f"{self.endpoint}/chat/completions", json=body, headers=headers
            )
        reply.raise_for_status()
        message = reply.json()["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        if not calls:
            return Action(answer=message.get("content"))
        function = calls[0]["function"]
        return Action(
            tool=str(function["name"]),
            arguments=json.loads(function.get("arguments") or "{}"),
        )


class McpDoor:
    """The no-auth sandbox door over MCP; a refusal comes back as its code and details."""

    def __init__(self, url: str) -> None:
        self.url = url

    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        from fastmcp import Client

        # release-gate: this is arbora's own sandbox door, not a launched fleet release
        async with Client(self.url) as client:
            result = await client.call_tool(tool, dict(arguments), raise_on_error=False)
        data = (
            result.structured_content
            if isinstance(result.structured_content, dict)
            else {}
        )
        error = data.get("error") if isinstance(data.get("error"), dict) else None
        if error is not None or result.is_error:
            error = error or {}
            return {
                "code": str(error.get("code", "INTERNAL")),
                "details": error.get("details") or {},
            }
        return {
            "code": str(data.get("code", "OK")),
            "details": data.get("details") or {},
            "value": data,
        }
