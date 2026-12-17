"""Backend choice and fallback for ``research.web`` (ARBORA-OPS-R067.3)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops import research
from tests.api import _research_fakes
from tests.api._research_fakes import (
    FakeFleet,
    research_context,
    research_op,
    research_params,
)

FIRST = "https://a.example/pdb?utm_source=x"


async def _run(
    fleet: FakeFleet, monkeypatch: pytest.MonkeyPatch, **params: Any
) -> tuple[dict[str, Any], Any]:
    context, ingest, _ = research_context(fleet, monkeypatch)
    result = await research.handle_research_web(
        context, research_params(**params), research_op()
    )
    return result["value"], ingest


def _without_backend(value: dict[str, Any]) -> list[dict[str, Any]]:
    """Documents with every backend-identifying field removed."""
    stripped = []
    for doc in value["documents"]:
        doc = {k: v for k, v in doc.items() if k not in {"backend", "fallback_from"}}
        doc["citations"] = [
            {k: v for k, v in c.items() if k not in {"backend", "retrieved_at"}}
            for c in doc["citations"]
        ]
        stripped.append(doc)
    return stripped


@pytest.mark.spec("ARBORA-OPS-R067.3")
async def test_explicit_archivebox_run(monkeypatch: pytest.MonkeyPatch) -> None:
    primary, _ = await _run(FakeFleet(), monkeypatch, max_pages=2)
    archived, ingest = await _run(
        FakeFleet(), monkeypatch, max_pages=2, backend=_research_fakes.ARCHIVEBOX_SERVER
    )
    assert {d["backend"] for d in archived["documents"]} == {
        _research_fakes.ARCHIVEBOX_SERVER
    }
    assert all(
        c["backend"] == _research_fakes.ARCHIVEBOX_SERVER
        for d in archived["documents"]
        for c in d["citations"]
    )
    assert _without_backend(archived) == _without_backend(primary)
    assert {doc.page.backend for doc in ingest.committed} == {
        _research_fakes.ARCHIVEBOX_SERVER
    }
    assert (
        research._document_properties(ingest.committed[0])["backend"]
        == _research_fakes.ARCHIVEBOX_SERVER
    )


@pytest.mark.spec("ARBORA-OPS-R067.3")
async def test_forced_fallback_run(monkeypatch: pytest.MonkeyPatch) -> None:
    primary, _ = await _run(FakeFleet(), monkeypatch, max_pages=2)
    fleet = FakeFleet(webarchiver_fails={FIRST}, reason="upstream_failed")
    fallback, _ = await _run(fleet, monkeypatch, max_pages=2)
    first, second = fallback["documents"]
    assert first["backend"] == _research_fakes.ARCHIVEBOX_SERVER
    assert first["fallback_from"] == "upstream_failed"
    assert second["backend"] == _research_fakes.WEBARCHIVER_SERVER
    assert fallback["fallbacks"] == 1
    assert _without_backend(fallback) == _without_backend(primary)
    retried = [
        a["request"]["url"]
        for s, _t, a in fleet.calls
        if s == _research_fakes.ARCHIVEBOX_SERVER
    ]
    assert retried == [FIRST]


@pytest.mark.spec("ARBORA-OPS-R067.3")
@pytest.mark.parametrize(
    "reason",
    [
        "robots_disallowed",
        "policy_refused",
        "egress_denied",
        "unsupported_type",
        "size_exceeded",
        "rate_limited",
        "extract_empty",
    ],
)
async def test_policy_refusal_is_not_retried(
    reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fleet = FakeFleet(webarchiver_fails={FIRST}, reason=reason)
    value, _ = await _run(fleet, monkeypatch, max_pages=1)
    assert value["skipped"] == [
        {"url": FIRST, "backend": _research_fakes.WEBARCHIVER_SERVER, "reason": reason}
    ]
    assert value["documents"][0]["url"] == "https://b.example/pdb"
    assert not any(s == _research_fakes.ARCHIVEBOX_SERVER for s, _t, _a in fleet.calls)


@pytest.mark.spec("ARBORA-OPS-R067.3")
async def test_unreachable_webarchiver_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Unreachable(FakeFleet):
        async def call(
            self,
            caller: Any,
            server: str,
            tool: str,
            arguments: dict[str, Any],
            **kw: Any,
        ) -> Any:
            if server == _research_fakes.WEBARCHIVER_SERVER:
                self.calls.append((server, tool, dict(arguments)))
                raise ConnectionError("child down")
            return await super().call(caller, server, tool, arguments, **kw)

    value, _ = await _run(Unreachable(), monkeypatch, max_pages=1)
    assert value["documents"][0]["backend"] == _research_fakes.ARCHIVEBOX_SERVER
    assert value["documents"][0]["fallback_from"] == "unreachable"


@pytest.mark.spec("ARBORA-OPS-R067.3")
async def test_caller_urls_skip_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet = FakeFleet()
    context, _, _ = research_context(fleet, monkeypatch)
    params = research.ResearchWebParams(urls=("https://b.example/pdb",)).model_dump()
    value = (await research.handle_research_web(context, params, research_op()))[
        "value"
    ]
    assert [d["url"] for d in value["documents"]] == ["https://b.example/pdb"]
    assert not any(s == _research_fakes.SEARCH_SERVER for s, _t, _a in fleet.calls)
    with pytest.raises(ValueError):
        research.ResearchWebParams()
    with pytest.raises(ValueError):
        research.ResearchWebParams(query="q", max_pages=33)


@pytest.mark.spec("ARBORA-OPS-R067.8")
async def test_backends_use_the_sdk_web_source_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet = FakeFleet(webarchiver_fails={FIRST}, reason="upstream_failed")
    value, _ = await _run(fleet, monkeypatch, max_pages=2)
    assert value["documents"]
    fetches = [(s, a) for s, t, a in fleet.calls if t == _research_fakes.WEB_EXTRACT]
    assert fetches and all(
        set(a) == {"request"} and a["request"]["url"] for _s, a in fetches
    )
    assert {s for s, _a in fetches} == {
        _research_fakes.WEBARCHIVER_SERVER,
        _research_fakes.ARCHIVEBOX_SERVER,
    }


class _Hangs(FakeFleet):
    """A fleet whose named servers never answer ``web_extract``."""

    def __init__(self, hanging: set[str], **kw: Any) -> None:
        super().__init__(**kw)
        self.hanging = hanging

    async def call(
        self,
        caller: Any,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        **kw: Any,
    ) -> Any:
        if server in self.hanging and tool == _research_fakes.WEB_EXTRACT:
            import asyncio

            self.calls.append((server, tool, dict(arguments)))
            await asyncio.Event().wait()
        return await super().call(caller, server, tool, arguments, **kw)


@pytest.mark.spec("ARBORA-OPS-R067.9")
async def test_hanging_archivebox_times_out_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance c17: archivebox ``web_extract`` never returned (300 s)."""
    import asyncio

    monkeypatch.setattr(research, "PAGE_TIMEOUT_S", 0.05)
    fleet = _Hangs({_research_fakes.ARCHIVEBOX_SERVER})
    value, _ = await asyncio.wait_for(
        _run(
            fleet, monkeypatch, max_pages=1, backend=_research_fakes.ARCHIVEBOX_SERVER
        ),
        timeout=5,
    )
    (doc,) = value["documents"]
    assert doc["backend"] == _research_fakes.WEBARCHIVER_SERVER
    assert doc["fallback_from"] == "timeout"


@pytest.mark.spec("ARBORA-OPS-R067.9")
async def test_both_backends_hanging_skip_within_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    monkeypatch.setattr(research, "PAGE_TIMEOUT_S", 0.05)
    fleet = _Hangs(
        {_research_fakes.ARCHIVEBOX_SERVER, _research_fakes.WEBARCHIVER_SERVER}
    )
    value, _ = await asyncio.wait_for(_run(fleet, monkeypatch, max_pages=1), timeout=5)
    assert value["documents"] == []
    assert value["skipped"] and all(
        s["reason"] == "timeout" and s["backend"] == _research_fakes.ARCHIVEBOX_SERVER
        for s in value["skipped"]
    )


@pytest.mark.spec("ARBORA-OPS-R067.9")
async def test_page_timeout_never_passes_the_deadline() -> None:
    import asyncio

    loop = asyncio.get_running_loop()
    assert research._page_timeout(None) == research.PAGE_TIMEOUT_S
    assert research._page_timeout(loop.time() - 1) == 0.0
    assert 0 < research._page_timeout(loop.time() + 2) <= 2
