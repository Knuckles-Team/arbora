"""A text of the agent library is read once for its digest (ARBORA-HOST-R053.7)."""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any

import pytest

from arbora.a2a.library_reads import LibraryReads
from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused

pytestmark = pytest.mark.spec("ARBORA-HOST-R053.7")


class Store:
    """The components of two tenants, and how often each question came."""

    def __init__(self) -> None:
        self.asked: Counter[str] = Counter()
        self.lifecycle = "published"
        self.texts: dict[tuple[str, str], bytes] = {}

    def add(self, tenant: str, name: str, text: bytes) -> dict[str, str]:
        self.texts[tenant, name] = text
        return {"component_id": name, "definition_digest": f"d-{name}"}

    async def send(self, _method: str, params: dict[str, Any], tenant: str) -> Any:
        op = params["op"]
        self.asked[op["op"]] += 1
        name = op.get("component_id") or op["request"]["component_id"]
        assert (op.get("tenant_id") or op["request"]["tenant_id"]) == tenant
        text = self.texts.get((tenant, name))
        if op["op"] == "current":
            return {"component_id": name, "lifecycle": self.lifecycle}
        if op["op"] == "content":
            return {"body": text}
        if text is None:
            return []
        digest = "sha256:" + hashlib.sha256(b"Be brief.").hexdigest()
        row = {"definition_digest": f"d-{name}", "entry_revision": 3}
        return [{"definition_digest": "older"}, {**row, "content_digest": digest}]


async def _start(reads: LibraryReads, pin: dict[str, str], tenant: str = "t") -> str:
    """What each start does with a part."""
    await reads.require_in_use(pin["component_id"], tenant)
    return await reads.text(pin, tenant)


async def test_a_text_is_read_once_and_a_withdrawn_part_is_still_refused() -> None:
    store = Store()
    pin, reads = store.add("t", "prompt", b"Be brief."), LibraryReads(store.send)
    for _ in range(4):
        assert await _start(reads, pin) == "Be brief."
    assert store.asked == {"current": 4, "history": 1, "content": 1}
    store.lifecycle = "retired"
    with pytest.raises(AgentStartRefused) as refused:
        await _start(reads, pin)
    assert refused.value.reason == "agent_part_removed"


async def test_another_tenant_reads_for_itself() -> None:
    store = Store()
    pin, reads = store.add("t", "prompt", b"Be brief."), LibraryReads(store.send)
    await _start(reads, pin)
    with pytest.raises(AgentStartRefused):
        await _start(reads, pin, "other")
    store.add("other", "prompt", b"Be brief.")
    assert await _start(reads, pin, "other") == "Be brief."
    assert store.asked["content"] == 2


@pytest.mark.parametrize("wrong", [b"Be rude.", b"", b"  "])
async def test_a_text_that_does_not_fit_its_digest_is_not_kept(wrong: bytes) -> None:
    store = Store()
    pin, reads = store.add("t", "prompt", wrong), LibraryReads(store.send)
    for _ in range(2):
        with pytest.raises(AgentStartRefused) as refused:
            await _start(reads, pin)
        assert refused.value.reason == "agent_without_instructions"
    assert store.asked["content"] == 2
    store.add("t", "prompt", b"Be brief.")
    assert await _start(reads, pin) == "Be brief."


async def test_a_caller_can_not_change_what_is_kept() -> None:
    store = Store()
    pin, reads = store.add("t", "prompt", b"Be brief."), LibraryReads(store.send)
    (await reads.pinned(pin, "t"))["entry_revision"] = 99  # type: ignore[index]
    assert (await reads.pinned(pin, "t"))["entry_revision"] == 3


async def test_the_oldest_goes_when_the_kept_ones_are_too_large() -> None:
    store = Store()
    pins = [store.add("t", f"part-{n}", b"Be brief.") for n in range(3)]
    reads = LibraryReads(store.send, kept_bytes=300)  # two records, and the one text
    for pin in (*pins[:2], pins[0], pins[2], pins[0]):
        await reads.text(pin, "t")
    assert store.asked == {"history": 3, "content": 1}
    await reads.text(pins[1], "t")
    assert store.asked["history"] == 4
