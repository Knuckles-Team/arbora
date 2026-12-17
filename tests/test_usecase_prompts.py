"""The use-case catalogue is served as prompts and run as prioritised fan-out.

Spec: ARBORA-FLEET-R099 (rollup) with R099.1 to R099.5 and ARBORA-FLEET-R100.
Each question of the bundled catalogue is a native fastmcp prompt named
``usecase/<question-id>`` (the ARBORA-FLEET-R044.2 shape, ``_meta`` under
``team.knuckles/usecase``): the native ones from the first start, each
connector question once its connectors are admitted to the multiplexer. A run
is admitted with a priority (declared urgency, then critical-path length) and
hands its hop graph to the run loop's dependency-ordered fan-out.

The tests are hermetic: the catalogue under test is bundled from the fixture
double of the provider's questions document and schema
(``tests/fixtures/usecase``) through the real build-time bundler, so what is
proved here is the bundling contract (ARBORA-FLEET-R099.5), the prompt serving
(ARBORA-FLEET-R099.1 to R099.4) and the run admission (ARBORA-FLEET-R100).
The production fan-out is a named refusal (UPGRADE_REQUIRED, MERISTEM-RUN-R021)
until the run loop ships its task-graph fan-out; the run test injects the port
and proves the graph's stages run in parallel with dependencies honoured.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import time
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from mcp.shared.exceptions import MCPError

from arbora import work_items
from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase import (
    UsecaseCatalogue,
    UsecasePromptController,
    UsecaseQuestion,
    hop_graph_for,
    load_usecase_catalogue,
    run_priority,
    start_usecase_run,
    task_graph_fanout,
    usecase_run_plan,
)
from arbora.usecase.catalogue import (
    CatalogueInvalidError,
    builtin_agent_prompts,
    bundle_path,
    uncovered_builtin_agents,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "usecase"

# The build-time bundler, loaded from the script the release build runs.
_SPEC = importlib.util.spec_from_file_location(
    "bundle_usecase_catalogue",
    REPO_ROOT / "scripts" / "bundle_usecase_catalogue.py",
)
assert _SPEC is not None and _SPEC.loader is not None
bundler = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bundler)


def _fixture_pin(tmp_path: Path) -> Path:
    pin = tmp_path / "catalogue-pin.json"
    pin.write_text(
        (FIXTURES / "catalogue-pin.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return pin


def _serve_fixtures(
    monkeypatch: pytest.MonkeyPatch, *, questions: str | None = None
) -> None:
    """Serve the fixture catalogue in place of the pinned upstream version."""
    schema_text = (FIXTURES / "usecase-question.schema.json").read_text(
        encoding="utf-8"
    )
    questions_text = (
        questions
        if questions is not None
        else (FIXTURES / "questions.md").read_text(encoding="utf-8")
    )

    def fake_fetch(_base_url: str, pin: dict[str, Any], path: str) -> str:
        if path == pin["question_schema_path"]:
            return schema_text
        if path == pin["questions_path"]:
            return questions_text
        raise AssertionError(f"unexpected fetch of {path}")

    monkeypatch.setattr(bundler, "fetch", fake_fetch)


def _build_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, questions: str | None = None
) -> Path:
    _serve_fixtures(monkeypatch, questions=questions)
    return bundler.bundle(
        pin_path=_fixture_pin(tmp_path),
        out_path=tmp_path / "usecase-catalogue.json",
    )


def _catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> UsecaseCatalogue:
    return load_usecase_catalogue(_build_bundle(tmp_path, monkeypatch))


def _prompt_texts(result: Any) -> str:
    texts: list[str] = []

    def collect(block: Any) -> None:
        text = getattr(block, "text", None)
        if text is not None:
            texts.append(str(text))

    for message in result.messages:
        content = getattr(message, "content", message)
        if isinstance(content, list):
            for block in content:
                collect(block)
        else:
            collect(content)
    return "\n".join(texts)


@pytest.mark.spec("ARBORA-FLEET-R099.1")
@pytest.mark.asyncio
async def test_question_is_served_as_prompt_with_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A question is a native prompt whose _meta carries the run contract."""
    catalogue = _catalogue(tmp_path, monkeypatch)
    mcp = FastMCP("usecase")
    controller = UsecasePromptController(
        mcp, catalogue, lambda: {"github-agent", "openbao-mcp"}
    )
    controller.refresh()

    async with Client(mcp) as client:
        listed = {prompt.name: prompt for prompt in await client.list_prompts()}
        question = listed["usecase/UC-Q1"]
        assert question.title == "Did last night's ingest land, and what does it prove"
        # fastmcp carries the prompt's tags to clients under its own meta key.
        assert {"prompt", "usecase", "native"} <= set(question.meta["fastmcp"]["tags"])
        meta = question.meta["team.knuckles/usecase"]
        assert meta["id"] == "UC-Q1"
        assert meta["class"] == "native"
        assert meta["required_connectors"] == []
        assert "arbora/prompts/builtin-fleet-ops" in meta["agents"]
        assert meta["hop_graph"] == {
            "question_id": "UC-Q1",
            "nodes": [
                {"id": "hop-1", "after": []},
                {"id": "hop-2", "after": ["hop-1"]},
                {"id": "hop-3", "after": ["hop-1"]},
                {"id": "hop-4", "after": ["hop-2", "hop-3"]},
            ],
            "stages": [["hop-1"], ["hop-2", "hop-3"], ["hop-4"]],
            "critical_path": ["hop-1", "hop-2", "hop-4"],
        }
        assert meta["approval_steps"] == [
            "seal the verdict · approval: operator confirms the digest"
        ]

        got = await client.get_prompt("usecase/UC-Q1")
        assert got.meta["team.knuckles/usecase"]["id"] == "UC-Q1"
        text = _prompt_texts(got)
        assert "arbora/prompts/builtin-fleet-ops" in text
        assert "Stage 1: hop-1" in text
        assert "seal the verdict" in text
        assert "operator confirms the digest" in text

        with pytest.raises(MCPError):
            await client.get_prompt("usecase/UC-Q404")

    with pytest.raises(OperationRefused) as refused:
        usecase_run_plan(catalogue, "UC-Q404")
    assert refused.value.code == "USECASE_UNKNOWN"


@pytest.mark.spec("ARBORA-FLEET-R099")
@pytest.mark.spec("ARBORA-FLEET-R099.2")
@pytest.mark.asyncio
async def test_native_questions_listed_on_fresh_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh install lists every native question from its first start."""
    catalogue = _catalogue(tmp_path, monkeypatch)
    mcp = FastMCP("usecase")
    controller = UsecasePromptController(mcp, catalogue, lambda: set())
    controller.refresh()

    async with Client(mcp) as client:
        names = {prompt.name for prompt in await client.list_prompts()}
    assert names == {"usecase/UC-Q1", "usecase/UC-Q3"}


@pytest.mark.spec("ARBORA-FLEET-R099.3")
@pytest.mark.asyncio
async def test_onboarding_adds_and_removal_withdraws_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Onboarding a connector adds its questions; removal withdraws them.

    Every change sends the prompts list-changed notification; the listed
    questions are exactly those whose connectors are all admitted.
    """
    catalogue = _catalogue(tmp_path, monkeypatch)
    admitted: set[str] = set()
    mcp = FastMCP("usecase")
    controller = UsecasePromptController(mcp, catalogue, lambda: set(admitted))
    controller.refresh()

    notices: list[str] = []

    async def record_notice() -> None:
        notices.append("prompts")

    monkeypatch.setattr(mcp, "notify_prompts_changed", record_notice)

    async def listed() -> set[str]:
        async with Client(mcp) as client:
            return {prompt.name for prompt in await client.list_prompts()}

    assert await listed() == {"usecase/UC-Q1", "usecase/UC-Q3"}

    # One connector of the two: the question stays closed.
    admitted.add("github-agent")
    change = await controller.refresh_and_notify()
    assert not change.any
    assert notices == []
    assert await listed() == {"usecase/UC-Q1", "usecase/UC-Q3"}

    # The last connector lands: the question is added, and clients are told.
    admitted.add("openbao-mcp")
    change = await controller.refresh_and_notify()
    assert change.added == ("UC-Q2",)
    assert notices == ["prompts"]
    assert await listed() == {"usecase/UC-Q1", "usecase/UC-Q2", "usecase/UC-Q3"}

    # Withdrawing one connector withdraws the questions that need it.
    admitted.remove("github-agent")
    change = await controller.refresh_and_notify()
    assert change.withdrawn == ("UC-Q2",)
    assert notices == ["prompts", "prompts"]
    assert await listed() == {"usecase/UC-Q1", "usecase/UC-Q3"}

    # A refresh that changes nothing notifies nobody.
    change = await controller.refresh_and_notify()
    assert not change.any
    assert len(notices) == 2


@pytest.mark.spec("ARBORA-FLEET-R099.4")
def test_every_builtin_agent_has_a_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every prompt under arbora/prompts/ is a catalogue agent with a question."""
    catalogue = _catalogue(tmp_path, monkeypatch)
    stems = builtin_agent_prompts()
    assert stems, "the package ships built-in agent prompts"
    assert stems == tuple(
        sorted(path.stem for path in (REPO_ROOT / "arbora/prompts").glob("*.json"))
    )

    # The catalogue names every built-in agent, and only served prompts.
    named = {
        agent
        for question in catalogue.questions
        for agent in question.agents
        if agent.startswith("arbora/prompts/")
    }
    assert named == {f"arbora/prompts/{stem}" for stem in stems}
    assert uncovered_builtin_agents(catalogue) == ()

    # A catalogue that names none reports every built-in agent by name.
    empty = UsecaseCatalogue((), upstream={})
    assert uncovered_builtin_agents(empty) == stems


@pytest.mark.spec("ARBORA-FLEET-R099.5")
def test_bundled_catalogue_is_pinned_and_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The catalogue is built from a pinned version and never committed."""
    pin = json.loads(
        (REPO_ROOT / "arbora/usecase/catalogue-pin.json").read_text(encoding="utf-8")
    )
    assert pin["pin_schema"] == "knuckles-ecosystem/usecase-catalogue/pin-v1"
    assert pin["repository"] == "Knuckles-Team/.github"
    assert re.fullmatch(r"[0-9a-f]{40}", str(pin["ref"]))
    assert pin["question_schema_path"] == "contracts/usecase-question.schema.json"
    assert pin["questions_path"] == "catalogue/questions.md"
    assert pin["bundle_path"] == "arbora/usecase/data/usecase-catalogue.json"
    assert bundle_path().relative_to(REPO_ROOT).as_posix() == pin["bundle_path"]

    # The generated bundle is gitignored: no committed copy exists.
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "arbora/usecase/data/" in gitignore

    # The build bundles the pinned version and validates every question.
    bundle = _build_bundle(tmp_path, monkeypatch)
    catalogue = load_usecase_catalogue(bundle)
    assert [question.id for question in catalogue.questions] == [
        "UC-Q1",
        "UC-Q2",
        "UC-Q3",
    ]
    assert catalogue.upstream["ref"] == pin["ref"]

    # A catalogue that fails the provider's schema fails the build.
    broken = (
        "```json\n"
        '{"id": "UC-Q9", "title": "T", "question": "Q?", "class": "connector",'
        ' "required_connectors": [], "agents": [], "competency_question": null,'
        ' "hops": [{"node": "a"}], "actions": []}\n```'
    )
    with pytest.raises(SystemExit):
        _build_bundle(tmp_path, monkeypatch, questions=broken)
    assert "CATALOGUE_INVALID" in capsys.readouterr().err

    # A pin that is not a version fails the same way.
    short_pin = tmp_path / "short-pin.json"
    short_pin.write_text(json.dumps({**pin, "ref": "main"}), encoding="utf-8")
    with pytest.raises(SystemExit):
        bundler.bundle(pin_path=short_pin, out_path=tmp_path / "other.json")
    assert "CATALOGUE_INVALID" in capsys.readouterr().err

    # And a bundle that fails validation on read serves nothing.
    document = json.loads(bundle.read_text(encoding="utf-8"))
    document["questions"][0]["class"] = "connector"
    broken_bundle = tmp_path / "broken-bundle.json"
    broken_bundle.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(CatalogueInvalidError) as invalid:
        load_usecase_catalogue(broken_bundle)
    assert invalid.value.code == "QUESTION_METADATA_INVALID"
    assert "UC-Q1" in invalid.value.detail


class _ParallelFanout:
    """The run loop's fan-out as a test double: stages run in parallel.

    Each hop records its start and end; a stage's hops are gathered, so the
    recorded spans prove which hops ran at once and which waited.
    """

    def __init__(self) -> None:
        self.spans: dict[str, tuple[float, float]] = {}

    async def submit(self, graph: Any, *, run_ref: str) -> dict[str, Any]:
        for stage in graph.stages:

            async def hop(node: str) -> None:
                start = time.monotonic()
                await asyncio.sleep(0.02)
                self.spans[node] = (start, time.monotonic())

            await asyncio.gather(*(hop(node) for node in stage))
        return {"ran": sorted(self.spans), "run_ref": run_ref}


@pytest.mark.spec("ARBORA-FLEET-R100")
@pytest.mark.asyncio
async def test_run_is_prioritised_and_stages_run_in_parallel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A use-case run is admitted by priority; its stages run in parallel."""
    catalogue = _catalogue(tmp_path, monkeypatch)
    question = catalogue.question("UC-Q1")
    graph = hop_graph_for(question)
    assert graph.stages == (("hop-1",), ("hop-2", "hop-3"), ("hop-4",))

    captured: list[dict[str, Any]] = []

    def fake_submit(_engine: Any, **kwargs: Any) -> tuple[str, bool]:
        captured.append(kwargs)
        return ("wi-usecase-1", True)

    monkeypatch.setattr(work_items, "submit_work_item_atomic", fake_submit)

    fanout = _ParallelFanout()
    result = await start_usecase_run(None, catalogue, "UC-Q1", fanout=fanout)
    assert result["work_item_id"] == "wi-usecase-1"
    assert result["created"] is True

    # The run is admitted with its priority, kind and graph binding.
    assert captured[0]["kind"] == "usecase.run"
    assert captured[0]["priority"] == run_priority(question, graph) == 3
    assert captured[0]["idempotency_key"].startswith("usecase-run:UC-Q1:")
    assert captured[0]["metadata"]["usecase_question"] == "UC-Q1"

    # Dependent hops wait only for what they need.
    spans = fanout.spans
    assert spans["hop-2"][0] >= spans["hop-1"][1]
    assert spans["hop-3"][0] >= spans["hop-1"][1]
    assert spans["hop-4"][0] >= max(spans["hop-2"][1], spans["hop-3"][1])
    # The independent hops of one stage run at once.
    assert max(spans["hop-2"][0], spans["hop-3"][0]) < min(
        spans["hop-2"][1], spans["hop-3"][1]
    )

    # The priority packs the declared urgency above the critical path.
    def shaped(**overrides: Any) -> UsecaseQuestion:
        base: dict[str, Any] = {
            "id": "UC-P1",
            "title": "P",
            "question": "Q?",
            "class": "native",
            "required_connectors": [],
            "agents": [],
            "hops": [
                {"node": "a", "after": []},
                {"node": "b", "after": [1]},
                {"node": "c", "after": [2]},
            ],
            "actions": [],
        }
        return UsecaseQuestion.model_validate({**base, **overrides})

    plain = shaped()
    urgent = shaped(id="UC-P2", urgency=2)
    shorter = shaped(id="UC-P3", hops=shaped().hops[:2])
    assert run_priority(plain, hop_graph_for(plain)) == 3
    assert run_priority(urgent, hop_graph_for(urgent)) == 2 * 41 + 3
    assert run_priority(urgent, hop_graph_for(urgent)) > run_priority(
        plain, hop_graph_for(plain)
    )
    assert run_priority(plain, hop_graph_for(plain)) > run_priority(
        shorter, hop_graph_for(shorter)
    )

    # While MERISTEM-RUN-R021 is unmerged the production binding refuses by
    # name, and no run is admitted against a fan-out that cannot run it.
    with pytest.raises(OperationRefused) as refused:
        task_graph_fanout()
    assert refused.value.code == "UPGRADE_REQUIRED"
    assert refused.value.details["row"] == "MERISTEM-RUN-R021"

    captured.clear()
    with pytest.raises(OperationRefused) as refused:
        await start_usecase_run(None, catalogue, "UC-Q1")
    assert refused.value.code == "UPGRADE_REQUIRED"
    assert captured == []
