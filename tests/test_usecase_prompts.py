"""The use-case catalogue is served as prompts that start the run of their case.

Spec: ARBORA-FLEET-R099 (rollup) with R099.1 to R099.5, R100, R127 and R128.
Each use case of the bundled catalogue is a native fastmcp prompt named
``usecase/<id>`` when it can run: the native ones from the first start, each
connector one once its connectors are admitted (and, for a case that needs the
next release, once the running versions satisfy it); ``planned`` ones never.
A prompt starts ``agents.run`` with the workflow of its case; the run itself is proven
in ``tests/test_usecase_workflows.py``.

The tests are hermetic: the catalogue under test is bundled from the fixture
double of the page's published document and schema (``tests/fixtures/usecase``)
through the real build-time bundler.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client, FastMCP
from mcp.shared.exceptions import MCPError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.agents import AgentRunParams
from arbora.usecase import (
    UsecaseCatalogue,
    UsecasePromptController,
    load_usecase_catalogue,
    serve_builtin_agents,
    step_graph_for,
)
from arbora.usecase.catalogue import (
    CatalogueInvalidError,
    UsecaseCase,
    builtin_agent_prompts,
    bundle_path,
    catalogue_from_document,
    served_agent_prompts,
    uncovered_builtin_agents,
    unknown_arbora_agents,
)
from arbora.usecase.prompts import build_usecase_prompt
from arbora.usecase.run_graphs import UsecaseGraphs, render_answer_form

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "usecase"

_SPEC = importlib.util.spec_from_file_location(
    "bundle_usecase_catalogue", REPO_ROOT / "scripts" / "bundle_usecase_catalogue.py"
)
assert _SPEC is not None and _SPEC.loader is not None
bundler = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bundler)

#: The arbora prompts the fixture catalogue names (the double of the package's own).
_FIXTURE_PROMPTS = ("builtin-fleet-ops", "builtin-code-cartographer", "builtin-forge")


def _document() -> dict[str, Any]:
    return json.loads((FIXTURES / "catalogue.json").read_text(encoding="utf-8"))


def _prompts_dir(tmp_path: Path, stems: tuple[str, ...] = _FIXTURE_PROMPTS) -> Path:
    directory = tmp_path / "prompts"
    directory.mkdir(exist_ok=True)
    for stem in stems:
        (directory / f"{stem}.json").write_text("{}", encoding="utf-8")
    return directory


def _write_pin(path: Path, document: Any = None) -> Path:
    """A pin over the fixture schema and the served document, by content digest."""
    pin = json.loads((FIXTURES / "catalogue-pin.json").read_text(encoding="utf-8"))
    schema_text = (FIXTURES / "catalogue.schema.json").read_text(encoding="utf-8")
    document_text = json.dumps(_document() if document is None else document)
    pin["schema_sha256"] = hashlib.sha256(schema_text.encode()).hexdigest()
    pin["catalogue_sha256"] = hashlib.sha256(document_text.encode()).hexdigest()
    path.write_text(json.dumps(pin), encoding="utf-8")
    return path


def _serve_fixtures(monkeypatch: pytest.MonkeyPatch, *, document: Any = None) -> None:
    """Serve the fixture catalogue in place of the pinned upstream version."""
    schema_text = (FIXTURES / "catalogue.schema.json").read_text(encoding="utf-8")
    document_text = json.dumps(_document() if document is None else document)

    def fake_fetch(_site: str, path: str) -> str:
        if path.endswith("schema.json"):
            return schema_text
        if path.endswith("v2.json"):
            return document_text
        raise AssertionError(f"unexpected fetch of {path}")

    monkeypatch.setattr(bundler, "fetch", fake_fetch)


def _build_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, document: Any = None
) -> Path:
    _serve_fixtures(monkeypatch, document=document)
    pin = _write_pin(tmp_path / "catalogue-pin.json", document)
    return bundler.bundle(
        pin_path=pin,
        out_path=tmp_path / "usecase-catalogue.json",
        prompts_dir=_prompts_dir(tmp_path),
    )


def _catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> UsecaseCatalogue:
    return load_usecase_catalogue(_build_bundle(tmp_path, monkeypatch))


def _text(result: Any) -> str:
    out: list[str] = []
    for message in result.messages:
        content = getattr(message, "content", message)
        for block in content if isinstance(content, list) else [content]:
            if getattr(block, "text", None) is not None:
                out.append(str(block.text))
    return "\n".join(out)


class _Fleet:
    """The multiplexer's admitted set, the handshake versions and the built-ins on offer."""

    def __init__(self) -> None:
        self.admitted: set[str] = set()
        self.versions: dict[str, str] = {}
        self.offered: set[str] = {"fleet-ops", "code-cartographer"}

    def controller(
        self, mcp: FastMCP, catalogue: UsecaseCatalogue
    ) -> UsecasePromptController:
        return UsecasePromptController(
            mcp,
            catalogue,
            lambda: set(self.admitted),
            lambda: dict(self.versions),
            lambda: set(self.offered),
        )


async def _listed(mcp: FastMCP) -> set[str]:
    async with Client(mcp) as client:
        return {prompt.name for prompt in await client.list_prompts()}


@pytest.mark.spec("ARBORA-FLEET-R099")
def _start_in(text: str) -> dict[str, Any]:
    """The parameters of the start that the text of a prompt shows."""
    [line] = [each for each in text.splitlines() if each.startswith("{")]
    return dict(json.loads(line))


@pytest.mark.spec("ARBORA-FLEET-R099.1")
async def test_a_use_case_is_a_prompt_carrying_its_whole_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = _catalogue(tmp_path, monkeypatch)
    fleet = _Fleet()
    fleet.admitted = {"ticket-mcp", "code-mcp"}
    mcp = FastMCP("usecase")
    fleet.controller(mcp, catalogue).refresh()

    async with Client(mcp) as client:
        listed = {p.name: p for p in await client.list_prompts()}
        meta = listed["usecase/ticket-to-code"].meta["team.knuckles/usecase"]
        assert meta["id"] == "ticket-to-code"
        assert meta["connectors"] == [
            {"id": "ticket-mcp", "min_version": "1.0.0"},
            {"id": "code-mcp", "min_version": "1.0.0"},
        ]
        assert "ticket-mcp/prompts/responder" in meta["agents"]
        assert meta["step_graph"]["stages"][0] == ["projects", "ticket"]
        assert [a["step"] for a in meta["approvals"]] == ["link"]
        inputs = {"which": "the ticket number"}
        assert meta["workflow"] == {"id": "usecase/ticket-to-code", "inputs": inputs}
        got = await client.get_prompt("usecase/ticket-to-code")
        text = _text(got)
        assert (
            "the ticket number" in text and "who approves: the person who asked" in text
        )
        assert "code-mcp/link_project" in text
        started = _start_in(text)
        assert started["workflow"] == {
            "id": "usecase/ticket-to-code",
            "inputs": {"which": "<the ticket number>"},
        }
        # The start is a valid one of the served operation, and waits for nobody.
        assert AgentRunParams.model_validate(started).blocking is False
        assert "One project matches." in text
        with pytest.raises(MCPError):
            await client.get_prompt("usecase/nothing")
    with pytest.raises(OperationRefused) as refused:
        UsecaseGraphs(catalogue, lambda _name: None).graph("usecase/nothing", {})
    assert refused.value.code == "USECASE_UNKNOWN"


@pytest.mark.spec("ARBORA-FLEET-R099.2")
@pytest.mark.spec("ARBORA-FLEET-R127")
async def test_native_cases_are_served_from_first_start_and_planned_never(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = _catalogue(tmp_path, monkeypatch)
    fleet = _Fleet()
    mcp = FastMCP("usecase")
    fleet.controller(mcp, catalogue).refresh()
    # The planned case is not served; the forge case waits for its built-in agent.
    assert await _listed(mcp) == {"usecase/native-check"}
    fleet.offered.add("forge")
    fleet.admitted = {"ticket-mcp", "code-mcp"}
    fleet.controller(mcp, catalogue)  # a second controller must not add planned either
    mcp2 = FastMCP("usecase2")
    fleet.controller(mcp2, catalogue).refresh()
    names = await _listed(mcp2)
    assert "usecase/not-built" not in names
    assert "usecase/needs-an-unoffered-agent" in names


@pytest.mark.spec("ARBORA-FLEET-R099.3")
@pytest.mark.spec("ARBORA-FLEET-R127")
async def test_onboarding_adds_removal_withdraws_and_next_release_follows_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalogue = _catalogue(tmp_path, monkeypatch)
    fleet = _Fleet()
    mcp = FastMCP("usecase")
    controller = fleet.controller(mcp, catalogue)
    controller.refresh()
    notices: list[str] = []

    async def notice() -> None:
        notices.append("prompts")

    monkeypatch.setattr(mcp, "notify_prompts_changed", notice)
    assert await _listed(mcp) == {"usecase/native-check"}

    fleet.admitted.add("ticket-mcp")
    assert not (await controller.refresh_and_notify()).any and notices == []

    fleet.admitted.add("code-mcp")
    fleet.versions = {"ticket-mcp": "1.2.0", "code-mcp": "1.5.0"}
    change = await controller.refresh_and_notify()
    assert change.added == ("ticket-to-code",) and notices == ["prompts"]
    # The next-release case waits until the running version satisfies it.
    assert "usecase/needs-new-code" not in await _listed(mcp)

    fleet.versions["code-mcp"] = "2.0.1"
    assert (await controller.refresh_and_notify()).added == ("needs-new-code",)
    fleet.versions.pop("code-mcp")
    assert (await controller.refresh_and_notify()).withdrawn == ("needs-new-code",)
    fleet.versions["code-mcp"] = "1.5.0"

    fleet.admitted.remove("ticket-mcp")
    assert (await controller.refresh_and_notify()).withdrawn == ("ticket-to-code",)
    assert await _listed(mcp) == {"usecase/native-check"}
    assert not (await controller.refresh_and_notify()).any


@pytest.mark.spec("ARBORA-FLEET-R099.2")
@pytest.mark.spec("ARBORA-FLEET-R099.4")
async def test_the_first_start_serves_native_cases_and_names_uncovered_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    mcp: FastMCP = FastMCP("first-start")
    with caplog.at_level("WARNING", logger="arbora.usecase.prompts"):
        controller = serve_builtin_agents(
            mcp,
            _catalogue(tmp_path, monkeypatch),
            lambda: (),
            offered_builtins=lambda: {"fleet-ops"},
        )
    assert await _listed(mcp) == {"usecase/native-check"}
    uncovered = controller.uncovered_agents()
    assert uncovered
    assert "builtin-fleet-ops" not in uncovered
    assert all(f"arbora/prompts/{stem}" in caplog.text for stem in uncovered)


@pytest.mark.spec("ARBORA-FLEET-R099.4")
@pytest.mark.spec("ARBORA-FLEET-R128")
def test_every_agent_has_a_use_case_and_every_use_case_names_existing_agents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    catalogue = _catalogue(tmp_path, monkeypatch)
    prompts = _prompts_dir(tmp_path)
    assert uncovered_builtin_agents(catalogue, served_agent_prompts(prompts)) == ()
    assert unknown_arbora_agents(catalogue, prompts) == ()
    # The agents a person talks to are the catalogue's entries, not every prompt file:
    # internal prompts need no use case, and the fixture leaves most entries uncovered.
    from arbora.builtin_agents import BUILTIN_AGENTS

    served = served_agent_prompts()
    assert set(served) == {spec.prompt for spec in BUILTIN_AGENTS}
    assert set(builtin_agent_prompts()) > set(served)
    assert set(uncovered_builtin_agents(catalogue, served)) == set(served) - {
        "builtin-fleet-ops",
        "builtin-code-cartographer",
        "builtin-forge",
    }
    # The build fails on an agent no case names ...
    (prompts / "builtin-orphan.json").write_text("{}", encoding="utf-8")
    pin = _write_pin(tmp_path / "pin.json")
    with pytest.raises(SystemExit):
        bundler.bundle(pin_path=pin, out_path=tmp_path / "o.json", prompts_dir=prompts)
    assert "builtin-orphan" in capsys.readouterr().err
    (prompts / "builtin-orphan.json").unlink()
    # ... and on a case that names an arbora agent that does not exist.
    (prompts / "builtin-forge.json").unlink()
    with pytest.raises(SystemExit):
        bundler.bundle(pin_path=pin, out_path=tmp_path / "o.json", prompts_dir=prompts)
    assert "needs-an-unoffered-agent" in capsys.readouterr().err


@pytest.mark.spec("ARBORA-FLEET-R099.5")
def test_the_catalogue_is_one_pinned_versioned_schema_and_the_old_form_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pin = json.loads((REPO_ROOT / "arbora/usecase/catalogue-pin.json").read_text())
    assert pin["pin_schema"] == "knuckles-ecosystem/usecase-catalogue/pin-v3"
    assert "ref" not in pin
    assert "repository" not in pin
    assert bundle_path().relative_to(REPO_ROOT).as_posix() == pin["bundle_path"]
    assert "arbora/usecase/data/" in (REPO_ROOT / ".gitignore").read_text()
    for gone in ("questions.md", "usecase-question.schema.json"):
        assert not (FIXTURES / gone).exists()
    for module in ("hop_graph.py", "fanout.py"):
        assert not (REPO_ROOT / "arbora/usecase" / module).exists()

    bundle = _build_bundle(tmp_path, monkeypatch)
    catalogue = load_usecase_catalogue(bundle)
    assert [c.id for c in catalogue.cases] == [
        "native-check",
        "ticket-to-code",
        "needs-new-code",
        "not-built",
        "needs-an-unoffered-agent",
    ]
    assert (
        catalogue.upstream["catalogue_sha256"]
        == json.loads(_write_pin(tmp_path / "again.json").read_text())[
            "catalogue_sha256"
        ]
    )

    refusals: list[tuple[str, str]] = []
    # The earlier question form, an unknown schema id, and a schema-violating case.
    for mutate, expected in (
        (lambda d: d.update(schema="usecase-catalogue/1"), "usecase-catalogue/1"),
        (lambda d: d["use_cases"][0].pop("question"), "question"),
        (lambda d: d["use_cases"][1]["steps"][4].update(after=["ghost"]), "TASK_GRAPH"),
        (lambda d: d["use_cases"][1].update(approvals=[]), "no approval"),
        (
            lambda d: d["use_cases"][0]["steps"][0].update(after=["verdict"]),
            "TASK_GRAPH_CYCLE",
        ),
        (
            lambda d: d["use_cases"][2]["connectors"][0].update(min_version=""),
            "minimum version",
        ),
        (
            lambda d: d["use_cases"][1]["steps"][1].update(connector="stranger"),
            "stranger",
        ),
    ):
        broken = _document()
        mutate(broken)
        _serve_fixtures(monkeypatch, document=broken)
        pin_file = _write_pin(tmp_path / "p.json", broken)
        try:
            bundler.bundle(
                pin_path=pin_file,
                out_path=tmp_path / "x.json",
                prompts_dir=_prompts_dir(tmp_path),
            )
        except (SystemExit, OperationRefused) as exc:
            err = capsys.readouterr().err + str(getattr(exc, "code", ""))
            refusals.append((expected, err))
    assert len(refusals) == 7
    for expected, err in refusals:
        assert expected in err, (expected, err)

    document = json.loads(bundle.read_text())
    document["catalogue"]["use_cases"][0]["availability"] = "someday"
    bad = tmp_path / "bad-bundle.json"
    bad.write_text(json.dumps(document))
    with pytest.raises(CatalogueInvalidError) as invalid:
        load_usecase_catalogue(bad)
    assert invalid.value.code == "CATALOGUE_INVALID"


def _changes_told(case: UsecaseCase) -> list[dict[str, Any]]:
    meta = build_usecase_prompt(case).meta
    assert meta is not None
    return list(meta["team.knuckles/usecase"]["approvals"])


@pytest.mark.spec("ARBORA-FLEET-R100")
def test_a_case_names_its_parallel_steps_and_its_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _catalogue(tmp_path, monkeypatch).case("ticket-to-code")
    graph = step_graph_for(case)
    assert graph.stages == (("projects", "ticket"), ("match",), ("link",), ("report",))
    assert graph.width == 2 and graph.critical_path_length == 4
    changes = [(c["step"], c["call"], c["who"]) for c in _changes_told(case)]
    assert changes == [("link", "code-mcp/link_project", "the person who asked")]
    assert "One project matches." in render_answer_form(case)


@pytest.mark.spec("ARBORA-FLEET-R100")
def test_a_broken_graph_is_refused_before_anything_runs() -> None:
    document = _document()
    document["use_cases"][0]["steps"][0]["after"] = ["verdict"]
    with pytest.raises(OperationRefused) as cyclic:
        catalogue_from_document(document, upstream={})
    assert cyclic.value.code == "TASK_GRAPH_CYCLE"
    document = _document()
    document["use_cases"][0]["steps"][0]["after"] = ["ghost"]
    with pytest.raises(OperationRefused) as unknown:
        catalogue_from_document(document, upstream={})
    assert unknown.value.code == "TASK_GRAPH_DEPENDENCY_UNKNOWN"


@pytest.mark.spec("ARBORA-FLEET-R100")
def test_a_change_made_by_a_served_operation_is_named_as_a_change() -> None:
    document = _document()
    step = document["use_cases"][1]["steps"][4]
    step.update(operation={"id": "work.items.create"})
    step.pop("connector"), step.pop("tool")
    case = catalogue_from_document(document, upstream={}).case("ticket-to-code")
    (change,) = _changes_told(case)
    assert change["call"] == "`work.items.create`"


@pytest.mark.spec("ARBORA-FLEET-R099.5")
def test_a_published_file_that_is_not_the_pinned_content_fails_by_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve_fixtures(monkeypatch)
    drifted = json.loads(_write_pin(tmp_path / "drift.json").read_text())
    drifted["catalogue_sha256"] = "1" * 64
    (tmp_path / "drift.json").write_text(json.dumps(drifted))
    with pytest.raises(SystemExit):
        bundler.bundle(
            pin_path=tmp_path / "drift.json",
            out_path=tmp_path / "drift-out.json",
            prompts_dir=_prompts_dir(tmp_path),
        )
    assert "the pin says" in capsys.readouterr().err


@pytest.mark.spec("ARBORA-FLEET-R099.5")
def test_a_pin_that_is_not_a_digest_fails_the_build(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pin = json.loads((FIXTURES / "catalogue-pin.json").read_text())
    short = tmp_path / "short.json"
    short.write_text(json.dumps({**pin, "catalogue_sha256": "main"}))
    with pytest.raises(SystemExit):
        bundler.bundle(pin_path=short, out_path=tmp_path / "other.json")
    assert "CATALOGUE_INVALID" in capsys.readouterr().err


@pytest.mark.spec("ARBORA-FLEET-R127")
def test_the_admitted_set_holds_only_engine_admitted_connectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A registered server the engine never admitted is mountable, not admitted."""
    from dataclasses import replace

    from arbora.fleet.multiplexer import MCPMultiplexer
    from arbora.fleet.state import FleetState
    from tests.test_fleet_catalog_reader import (
        SERVER,
        FakeFleetCatalogPort,
        reconciled_reader,
        server_page,
    )

    bare = replace(SERVER, server_id="srv:bare-mcp", name="bare-mcp")
    port = FakeFleetCatalogPort(server_pages=[server_page(SERVER, bare)])
    mux = MCPMultiplexer(reconciled_reader(port), fleet=FleetState())
    assert mux.admitted_connectors() == frozenset()  # before the first read

    def overlay(raw: dict[str, dict[str, object]]) -> None:
        # The registry of record holds a pending external server and the bare
        # connector as enabled registrations.
        raw["pending-external"] = {"url": "https://example.invalid/mcp"}
        raw["bare-mcp"] = {"url": "https://example.invalid/bare"}

    monkeypatch.setattr(MCPMultiplexer, "_overlay_registry", staticmethod(overlay))
    asyncio.run(mux.refresh_engine_catalog())

    mountable = set(mux.load_catalog())
    assert {"pending-external", "bare-mcp", SERVER.name} <= mountable
    assert mux.admitted_connectors() == frozenset({SERVER.name})


@pytest.mark.spec("ARBORA-FLEET-R099.4")
def test_a_planned_case_does_not_cover_an_agent_that_ships(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only servable availabilities cover an agent; the bundler refuses otherwise."""
    # builtin-forge is named by one case only; make that case planned.
    document = _document()
    for case in document["use_cases"]:
        if "arbora/prompts/builtin-forge" in case["agents"]:
            case["availability"] = "planned"
    # The release build refuses a catalogue naming that agent only in a planned case.
    with pytest.raises(SystemExit):
        _build_bundle(tmp_path, monkeypatch, document=document)
    assert "builtin-forge" in capsys.readouterr().err
    # The same rule on the catalogue itself: planned names cover nothing.
    from types import SimpleNamespace

    def row(availability: str, *agents: str) -> Any:
        return SimpleNamespace(availability=availability, agents=agents)

    held: Any = SimpleNamespace(
        cases=(
            row("planned", "arbora/prompts/builtin-a", "arbora/prompts/builtin-b"),
            row("next_release", "arbora/prompts/builtin-b"),
            row("works_today", "arbora/prompts/builtin-c"),
        )
    )
    assert uncovered_builtin_agents(
        held,
        ("builtin-a", "builtin-b", "builtin-c"),
    ) == ("builtin-a",)


# The served-case machine (ARBORA-FLEET-R127.1).
from arbora.usecase.prompts import (  # noqa: E402
    EDGES as SERVED_EDGES,
)
from arbora.usecase.prompts import (
    RefreshFacts,
    ServedCaseEvent,
    ServedCaseState,
    ServedCaseTransitionIllegal,
    reconcile,
    transition,
)


def _case(case_id: str, connectors: tuple[str, ...], availability: str) -> Any:
    return SimpleNamespace(
        id=case_id,
        connector_ids=connectors,
        availability=availability,
        connectors=tuple(SimpleNamespace(id=c, min_version=None) for c in connectors),
        agent_refs=lambda _owner: (),
    )


@pytest.mark.parametrize(
    ("state", "event", "servable", "target"),
    [
        pytest.param(s, e, g, t, id=f"{s.value}-{e.value}-{g}")
        for (s, e, g), t in SERVED_EDGES.items()
    ],
)
@pytest.mark.spec("ARBORA-FLEET-R127.1")
def test_each_serving_edge_changes_the_served_set_once(
    state: ServedCaseState,
    event: ServedCaseEvent,
    servable: bool,
    target: ServedCaseState,
) -> None:
    assert transition(state, event, servable) is target
    assert target is (ServedCaseState.SERVED if servable else ServedCaseState.HIDDEN)
    with pytest.raises(ServedCaseTransitionIllegal) as refused:
        transition(state, cast(Any, "not-an-event"), servable)
    assert refused.value.code == "SERVED_CASE_TRANSITION_ILLEGAL"


@pytest.mark.spec("ARBORA-FLEET-R127.1")
def test_an_unchanged_refresh_sends_no_notice() -> None:
    cases = [_case("a", ("crm",), "works_today")]
    first = RefreshFacts(frozenset({"crm"}), {}, None)
    once = reconcile(cases, {}, first)
    assert once == {"a": ServedCaseState.SERVED}
    again = reconcile(cases, once, first, first)
    assert again == once
    withdrawn = reconcile(cases, once, RefreshFacts(frozenset(), {}, None), first)
    assert withdrawn == {"a": ServedCaseState.HIDDEN}


@pytest.mark.spec("ARBORA-FLEET-R127.1")
def test_a_planned_case_never_leaves_hidden() -> None:
    cases = [_case("p", ("crm",), "planned")]
    for admitted in (frozenset(), frozenset({"crm"})):
        facts = RefreshFacts(admitted, {"crm": "9.9.9"}, frozenset({"x"}))
        assert reconcile(cases, {}, facts) == {"p": ServedCaseState.HIDDEN}
