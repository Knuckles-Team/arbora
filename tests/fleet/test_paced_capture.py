"""A pack capture stays below the connector rate limit (ARBORA-FLEET-R041.12)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet import onboarding_capture as capture

#: What the connector SDK allows one caller.
SDK_BURST, SDK_PER_S = 20, 10

SKILLS = [f"skill://s{i}/SKILL.md" for i in range(70)]


class _Clock:
    """Time that only passes while the capture waits."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now, real = 100.0, asyncio.sleep
        self.until: list[float] = []

        async def sleep(delay: float) -> None:
            until = self.now + delay
            self.until.append(until)
            while self.now < until:
                await real(0)
                if self.until and min(self.until) == until:
                    self.now = until
            self.until.remove(until)

        monkeypatch.setattr(capture.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(capture.asyncio, "sleep", sleep)


class _Session:
    name = "fixture"

    def __init__(self, uris: list[str], clock: Any = None) -> None:
        self.uris, self.clock = uris, clock
        self.sent: list[tuple[float, str]] = []

    async def list_resources(self) -> list[Any]:
        self._note("list")
        return [SimpleNamespace(uri=uri) for uri in self.uris]

    async def read_resource(self, uri: str) -> str:
        self._note(uri)
        if uri.startswith("ontology://broken"):
            raise ConnectionError("lost")
        return f"body of {uri}"

    def _note(self, what: str) -> None:
        self.sent.append((self.clock.now if self.clock else 0.0, what))


@pytest.mark.spec("ARBORA-FLEET-R041.12")
async def test_a_large_capture_stays_below_the_limit_of_the_connector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inner = _Session(SKILLS, _Clock(monkeypatch))
    paced = capture._PacedSession(inner)
    await paced.list_resources()
    bodies = [await paced.read_resource(uri) for uri in SKILLS]
    assert bodies == [f"body of {uri}" for uri in SKILLS]
    tokens, last = float(SDK_BURST - 3), inner.sent[0][0]  # the release check took some
    for at, _ in inner.sent:
        tokens = min(SDK_BURST, tokens + (at - last) * SDK_PER_S) - 1
        last = at
        assert tokens >= 0
    assert inner.sent[capture.CAPTURE_BURST - 1][0] == inner.sent[0][0]  # at once
    assert inner.sent[-1][0] - inner.sent[0][0] < len(SKILLS) / SDK_PER_S


@pytest.mark.spec("ARBORA-FLEET-R041.12")
async def test_a_capture_lists_once_and_reads_only_what_the_pack_takes() -> None:
    wanted = [SKILLS[0], "ontology://a/a.ttl", "connector://resources"]
    other = ["skill://s0/_manifest", "skill://s0/files/SKILL.md", "connector://status"]
    inner = _Session([*wanted, *other])
    paced = capture._PacedSession(inner)
    assert await paced.list_resources() == await paced.list_resources()
    assert [await paced.read_resource(uri) for uri in wanted]
    assert [what for _, what in inner.sent] == ["list", *wanted]
    assert paced.name == "fixture"  # plain attributes pass through


@pytest.mark.spec("ARBORA-FLEET-R041.12")
async def test_a_failed_read_fails_the_capture_and_leaves_nothing_open() -> None:
    paced = capture._PacedSession(_Session(["ontology://broken/a.ttl", *SKILLS]))
    await paced.list_resources()
    with pytest.raises(ConnectionError):
        await paced.read_resource("ontology://broken/a.ttl")
    await paced.aclose()
    assert all(task.done() for task in paced._bodies.values())
