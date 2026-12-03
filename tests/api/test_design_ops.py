"""Design agent discovery and artifact reads (ARBORA-OPS-R985)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import design
from arbora.api.ops.registry_factory import get_registry
from arbora.core.settings import RuntimeConfig
from tests.api._lane_double import EngineDouble, context

OPS = {op.id: op for op in design.operations()}
ARTIFACT = {
    "artifact_ref": "blob:1",
    "manifest": {"entry": "index.html"},
    "digest": "d" * 64,
    "execution_ref": "run-1",
    "skill_revision": "s1",
    "source_revision": "v1",
}


def _serves(monkeypatch: pytest.MonkeyPatch) -> None:
    import medulla.generated as generated

    monkeypatch.setattr(
        generated,
        "METHOD_IDS",
        frozenset(generated.METHOD_IDS)
        | {design.SKILLS_METHOD, design.ARTIFACT_METHOD},
    )

    async def send(client: Any, method: str, params: Any, graph: str, **kw: Any):
        return await client._send(method, params, graph, **kw)

    monkeypatch.setattr(generated, "send_by_id", send)


@pytest.mark.spec("ARBORA-OPS-R985")
@pytest.mark.asyncio
async def test_agents_are_path_discovered_with_admitted_sequence_and_artifacts_are_caller_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serves(monkeypatch)
    client = EngineDouble(
        DesignSkillSequenceRead=lambda p: {
            "admitted_skill_sequence": ["plan", p["request"]["executor_id"]]
        },
        DesignArtifactRead=ARTIFACT,
    )
    config = RuntimeConfig()
    config.design_executables = ["zed", "alpha", "gone"]
    probed: list[str] = []

    def which(name: str) -> str | None:
        probed.append(name)
        return None if name == "gone" else f"/usr/bin/{name}"

    ctx = context(client, monkeypatch, config=config, services={"design_path": which})
    page = await design.handle_design_agents_list(
        ctx, {"limit": 10}, OPS["design.agents.list"]
    )
    agents = {a["executor_id"]: a for a in page["value"]["agents"]}
    assert list(agents) == ["alpha", "gone", "zed"]  # ordered by id
    assert agents["alpha"]["availability"] == "available"
    assert agents["alpha"]["admitted_skill_sequence"] == ["plan", "alpha"]
    assert agents["gone"]["availability"] == "unavailable"
    assert agents["gone"]["admitted_skill_sequence"] == []
    assert sorted(probed) == ["alpha", "gone", "zed"]  # only the configured names
    paged = await design.handle_design_agents_list(
        ctx, {"limit": 1, "cursor": "alpha"}, OPS["design.agents.list"]
    )
    assert [a["executor_id"] for a in paged["value"]["agents"]] == ["gone"]
    assert paged["value"]["next_cursor"] == "gone"
    # Nothing is discovered by default.
    empty = context(client, monkeypatch)
    none = await design.handle_design_agents_list(
        empty, {"limit": 10}, OPS["design.agents.list"]
    )
    assert none["value"] == {"agents": [], "next_cursor": None}
    got = await design.handle_design_artifacts_get(
        ctx, {"artifact_ref": "blob:1"}, OPS["design.artifacts.get"]
    )
    assert got["value"] == ARTIFACT
    assert client.sent[-1][1] == {"request": {"artifact_ref": "blob:1"}}
    # A reference the caller cannot read answers as absent.
    absent = context(EngineDouble(DesignArtifactRead=None), monkeypatch)
    with pytest.raises(OperationRefused) as refused:
        await design.handle_design_artifacts_get(
            absent, {"artifact_ref": "blob:2"}, OPS["design.artifacts.get"]
        )
    assert refused.value.code == "NOT_FOUND"
    # An artifact that declares an external network dependency is not served.
    leaky = {**ARTIFACT, "manifest": {"external_dependencies": ["https://x"]}}
    with pytest.raises(OperationRefused) as unavailable:
        await design.handle_design_artifacts_get(
            context(EngineDouble(DesignArtifactRead=leaky), monkeypatch),
            {"artifact_ref": "blob:1"},
            OPS["design.artifacts.get"],
        )
    assert unavailable.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R985")
@pytest.mark.asyncio
async def test_scope_registration_and_pin_without_the_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert all(op.scopes == {"fleet:read"} for op in OPS.values())
    assert {op.id for op in get_registry()} >= set(OPS)
    client = EngineDouble(DesignArtifactRead=ARTIFACT)
    with pytest.raises(OperationRefused) as refused:
        await design.handle_design_artifacts_get(
            context(client, monkeypatch),
            {"artifact_ref": "blob:1"},
            OPS["design.artifacts.get"],
        )
    assert refused.value.code == "UNAVAILABLE" and client.sent == []
