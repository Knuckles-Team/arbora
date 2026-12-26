"""A served arbora with sign-in, two people, a connector and a model that is steered."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from tests import test_real_boot as boot
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.acp._steered_coder import coder_model
from tests.test_real_boot_governance import PERSON_ROLES, Door

ANN, BOB = OWNER, AGENT
_CONNECTOR = ("_boot_open_connector.py", *boot.FIXTURES[0][1:])


@dataclass(frozen=True)
class SignedIn:
    """The door as each person reaches it."""

    stack: dict[str, Any]
    issuer: Any
    model: Any

    @property
    def url(self) -> str:
        return str(self.stack["base_url"])

    def token(self, who: str, client: str = boot.PAGE_CLIENT) -> str:
        return str(self.issuer.token(who, roles=PERSON_ROLES, client=client))

    def proof(
        self, who: str, client: str = boot.PAGE_CLIENT
    ) -> Callable[[], dict[str, str]]:
        return lambda: {"Authorization": f"Bearer {self.token(who, client)}"}

    def call(self, who: str, tool: str, **arguments: str) -> Any:
        """One call of the connector as this person, without any run."""
        door = Door(self.stack, lambda: self.token(who))
        params = {"server": boot.CONNECTOR, "tool": tool, "arguments": arguments}
        return door.answer("fleet.call", params)["value"]["structuredContent"]

    def has_connector(self) -> bool:
        """Whether arbora has read the connector; just after a start it asks to wait."""
        door = Door(self.stack, lambda: self.token(ANN))
        params = {"server": boot.CONNECTOR, "tool": "left", "arguments": {}}
        answer = door.post("fleet.call", params)
        assert answer.status_code == 200 or "retry_after_s" in answer.text, answer.text
        return bool(answer.status_code == 200)

    def left(self) -> str:
        """Everything that left through the connector."""
        return str(self.call(ANN, "left")["result"])


@contextmanager
def signed_in_door(root: Path, **config: str) -> Iterator[SignedIn]:
    held: dict[str, Any] = {}

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"], runtime = value["issuer"], Runtime(value)
        asyncio.run(_prepare(runtime, value["signer_key"]))
        asyncio.run(enter_people(runtime, ANN, BOB))

    port = boot._free_port()
    model = {"id": "boot-model", "api_key_env": "ARBORA_BOOT_MODEL_KEY"}
    models = [{**model, "base_url": f"http://127.0.0.1:{port}/v1"}]
    with pytest.MonkeyPatch.context() as patched, coder_model(port) as steered:
        patched.setattr(boot, "FIXTURES", (_CONNECTOR, *boot.FIXTURES[1:]))
        with boot._booted_stack(
            extra_config={"CHAT_MODELS": json.dumps(models), **config},
            private_root=root,
            before_serve=two_people,
            signer_grants=(f"tenant:{boot.TENANT}",),
        ) as stack:
            served = SignedIn(stack, held["issuer"], steered)
            boot._wait(served.has_connector, timeout=60, what="the connector")
            yield served
