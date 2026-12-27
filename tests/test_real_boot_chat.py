"""A person talks with their arbora through a chat (ARBORA-MESSAGING-R007.3 to R007.6).

A served arbora, its engine, a provider where people sign in, a connector that destroys, and
stand-ins for the model and for the platform of the chat. Nothing leaves this machine.
"""

from __future__ import annotations

import collections
import json
import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests import program_calls
from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import AGENT
from tests.messaging._bot_api import TOKEN, BotApi, bot_api
from tests.scenarios import test_agent_graph_real_boot as tree
from tests.scenarios import test_use_cases as cases
from tests.test_real_boot_bypass import Host, served_with_switch
from tests.test_real_boot_connector_approval import once
from tests.test_real_boot_governance import OWNER, PERSON_ROLES, Door

pytestmark = [
    pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.real_boot,
]
_NUMBER = re.compile(r"number-\d+")


def _said(request: dict[str, Any], role: str) -> list[str]:
    return [str(m["content"]) for m in request["messages"] if m["role"] == role]


class _Model(tree._Model):
    """Names the numbers that it was told so far, and wipes the path it is asked for."""

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        told = " ".join(_said(request, "user"))
        self.asked[(_NUMBER.findall(told) or [""])[-1]] += 1
        given = _said(request, "tool")
        paths = re.findall(r"/path-\w+", _said(request, "user")[-1])
        if not paths or given:
            known = " ".join(dict.fromkeys(_NUMBER.findall(told)))
            done = "wiped" if given else "known"
            return {"role": "assistant", "content": f"{done}: {known}"}
        call = {"server": real_boot.CONNECTOR, "tool": "wipe"}
        params = {**call, "arguments": {"path": paths[-1]}}
        order = {"op": "fleet.call", "params": params, "execute": True}
        function = program_calls.function("act", order)
        made = {"id": "call-1", "type": "function", "function": function}
        return {"role": "assistant", "content": None, "tool_calls": [made]}


class _Talk:
    """The chat and the page of one person."""

    def __init__(self, host: Host, api: BotApi) -> None:
        self.host, self.api = host, api
        self.page = self.door(AGENT)

    def door(self, name: str) -> Door:
        roles = tuple(sorted({*PERSON_ROLES, *cases._RIGHTS}))
        issuer = self.host.held["issuer"]
        client = real_boot.PAGE_CLIENT
        return Door(
            self.host.held, lambda: str(issuer.token(name, roles=roles, client=client))
        )

    def until(self, wanted: str, seconds: float = 120) -> str:
        """The next text of arbora that holds ``wanted``; what came before is done."""

        def there() -> bool:
            return any(wanted in text for text in self.api.texts())

        def told() -> str:
            return f"{self.api.texts()}\n{self.host.held['logs']()}"

        real_boot._wait(there, timeout=seconds, what=wanted, logs=told)
        [found, *_more] = [text for text in self.api.texts() if wanted in text]
        self.api.sent.clear()
        return found

    def manage(self, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        """An act at the page; the preview that comes first is accepted as it is."""
        headers = once()
        answer = self.page.post(op_id, params, **headers)
        if answer.status_code == 428:
            headers["Arbora-Plan-Ref"] = answer.json()["error"]["details"]["plan_ref"]
            answer = self.page.post(op_id, {**params, "require_plan": True}, **headers)
        assert answer.status_code == 200, (
            f"{op_id}: {answer.text}\n{self.host.held['logs']()}"
        )
        return dict(answer.json()["result"])

    def link(self) -> str:
        """The code of the page, sent in the chat. It is returned to look for it later."""
        code = str(self.manage("messaging.links.code", {})["code"])
        self.api.say(f"/link {code}")
        self.until("is connected")
        return code


@pytest.fixture(scope="module")
def talk(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Talk]:
    port = real_boot._free_port()
    folder = tmp_path_factory.mktemp("bypass") / "switch"
    with bot_api() as api, tree._gated(port, model=_Model):
        config = cases._installed(json.dumps(cases._steered(port))) | {
            "MESSAGING_INTAKE_ENABLED": "true",
            "MESSAGING_INTAKE_PLATFORMS": "telegram",
            "MESSAGING_BURST_WINDOW_S": "0.2",
            "TELEGRAM_API_BASE_URL": api.address,
            # The chat names the page where the person decides.
            "WEBUI_ORIGIN": "https://arbora.example",
        }
        env = {"TELEGRAM_BOT_TOKEN": TOKEN}
        with served_with_switch(folder, config, env) as host:
            yield _Talk(host, api)


@pytest.mark.spec("ARBORA-MESSAGING-R007.3")
@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
@pytest.mark.spec("ARBORA-MESSAGING-R007.5")
@pytest.mark.spec("ARBORA-MESSAGING-R007.6")
@pytest.mark.spec("ARBORA-A2A-R040")
def test_a_linked_person_works_with_arbora_through_the_chat(
    talk: _Talk, tmp_path: Path
) -> None:
    api = talk.api
    # Nobody knows this account yet, and in a group arbora talks about nothing.
    api.say("tell me number-0")
    assert "/link" in talk.until("not connected")
    api.say("tell me number-0", user=9, kind="group")
    talk.until("private chat")
    assert not _Model.asked

    code = talk.link()
    [mine] = talk.page.answer("messaging.links.list", {})["links"]
    assert (mine["platform"], mine["account_id"]) == ("telegram", "7"), mine
    others = talk.door(OWNER).answer("messaging.links.list", {})["links"]
    assert others == []

    # The first send of the answer fails, and the answer still arrives, once.
    api.refuse = 1
    api.say("remember number-1")
    assert talk.until("known:") == "known: number-1"
    api.say("and number-2")
    assert talk.until("known:") == "known: number-1 number-2"

    # A destructive call asks. The chat shows where, and a yes there decides nothing.
    api.say("please wipe /path-chat for number-3")
    asked = talk.until("/console/approve/")
    approval = re.findall(r"/console/approve/([\w:%-]+)", asked)[0]
    api.say("yes number-4")
    wanted = {"approval_id": approval}
    item = talk.page.answer("approvals.get", wanted)["item"]
    assert item["state"] == "pending" and "/path-chat" not in talk.host.done()

    # Arbora starts again while the question is open. Then the person decides at the page.
    talk.host.restart()
    decision = {"decision": "approved", "reason": "read"}
    decision["plan_digest"] = item["plan_digest"]
    talk.page.answer("approvals.decide", {**wanted, **decision}, **once())
    assert "number-3" in talk.until("wiped:", 300)
    assert talk.host.done().count("/path-chat") == 1
    assert "number-4" in talk.until("known:")

    # The person ends the link, and the account is nobody's again.
    link_id = {"link_id": mine["link_id"]}
    assert talk.manage("messaging.links.remove", link_id)["removed"] is True
    api.say("tell me number-5")
    talk.until("not connected")
    assert _Model.asked["number-5"] == 0
    logs = talk.host.held["logs"]()
    assert TOKEN not in logs and code not in logs and "number-1" not in logs
