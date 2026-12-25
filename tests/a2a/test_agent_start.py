"""The one check before a model is called, and the publication it reads (ARBORA-OPS-R872)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.agent_start import AgentStartRefused, AgentStarts
from arbora.api.domain.agent_host import shipped_library as shipped
from arbora.builtin_agents import content
from arbora.builtin_agents.content import shipped_agents
from tests.a2a._agent_library import PROCESS, STAMPS, Library, pins, process

pytestmark = pytest.mark.real_agent_check

AGENT = "fleet-ops"
TENANT = "t"


class Approvals:
    """The approval owner: it records each request and asks the shipped check."""

    def __init__(self) -> None:
        self.asked: list[Any] = []

    async def __call__(self, target: str, drafts: Any, part_digests: Any) -> Any:
        params = {"tenant_id": TENANT, "drafts": drafts, "part_digests": part_digests}
        request = SimpleNamespace(target=target, params=params)
        assert shipped.is_shipped_agents(request)
        self.asked.append(request)
        return {"policy_decision_id": "d"}


def publisher(library: Library, approvals: Any = None) -> shipped.ShippedAgentPublisher:
    return shipped.ShippedAgentPublisher(
        library.publisher_send, approvals or Approvals(), TENANT, PROCESS
    )


@pytest.fixture
async def library() -> Library:
    held = Library()
    await publisher(held).publish()
    return held


async def refused(starts: AgentStarts, name: str, **kwargs: Any) -> str:
    with pytest.raises(AgentStartRefused) as caught:
        await starts.check(name, TENANT, **kwargs)
    passes = caught.value.reason in ("agent_being_set_up", "agent_check_unavailable")
    told = (caught.value.code, "retry_after_s" in caught.value.details)
    assert (
        told == {True: ("UNAVAILABLE", True), False: ("POLICY_DENIED", False)}[passes]
    )
    assert caught.value.details["message"].endswith((".", "new name."))
    return caught.value.reason


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_the_first_start_publishes_every_part_once_and_the_next_only_reads(
    library: Library,
) -> None:
    agents = shipped_agents()
    parts = {part.component_id for agent in agents.values() for part in agent.parts}
    assert len(library.writes) == len(set(library.writes))
    assert len(library.writes) == len(parts) + 2 * len(agents)
    before, library.reads = len(library.writes), 0
    approvals = Approvals()
    assert await publisher(library, approvals).publish() == {}
    assert len(library.writes) == before
    assert approvals.asked == []
    assert library.reads == 2 * len(agents)


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_an_interruption_after_any_write_is_completed_by_the_next_start() -> None:
    whole = Library()
    await publisher(whole).publish()
    total = len(whole.writes)
    parts = total - 2 * len(shipped_agents())
    entries = parts + len(shipped_agents())
    for stop in (0, 1, parts, parts + 1, entries, entries + 1, total - 1):
        library = Library()
        library.fail_after = stop
        with pytest.raises(ConnectionError):
            await publisher(library).publish()
        library.fail_after = None
        await publisher(library).publish()
        assert sorted(library.writes) == sorted(whole.writes)
        for name in shipped_agents():
            await AgentStarts(library.send, process).check(name, TENANT)


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_a_removed_agent_stays_removed_and_gets_no_card(library: Library) -> None:
    library.retire("AgentLibrary", AGENT)
    del library.rows[("AgentComponent", AGENT)]
    before = len(library.writes)
    assert await publisher(library).publish() == {AGENT: shipped.REMOVED}
    assert len(library.writes) == before
    assert await refused(AgentStarts(library.send, process), AGENT) == "agent_removed"


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_a_changed_agent_is_neither_rewritten_nor_given_a_card(
    library: Library,
) -> None:
    library.change("AgentLibrary", AGENT, role="Something else")
    del library.rows[("AgentComponent", AGENT)]
    before = len(library.writes)
    failed = await publisher(library).publish()
    assert failed == {AGENT: "its entry differs from the shipped one in: role"}
    assert len(library.writes) == before


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_an_occupied_part_name_blocks_only_the_agents_that_use_it() -> None:
    library, part = Library(), shipped_agents()[AGENT].prompt
    draft = {
        **shipped.part_draft(part, TENANT),
        **STAMPS,
        "content_digest": "sha256:" + "0" * 64,
    }
    library.put("AgentComponent", part.component_id, draft)
    assert list(await publisher(library).publish()) == [AGENT]
    starts = AgentStarts(library.send, process)
    assert await refused(starts, AGENT) == "agent_not_set_up"
    await starts.check("arbora", TENANT)


@pytest.mark.spec("ARBORA-OPS-R872")
async def test_a_part_with_the_shipped_content_from_someone_else_is_refused(
    library: Library, caplog: pytest.LogCaptureFixture
) -> None:
    """The engine names who published a part; the same content is not enough."""
    prompt = shipped_agents()[AGENT].prompt
    head = library.head("AgentComponent", prompt.component_id)
    assert head is not None
    head["actor_scope"] = "principal:sha256:" + "f" * 64
    assert await refused(AgentStarts(library.send, process), AGENT) == (
        "agent_not_published_here"
    )
    assert "actor_scope" in caplog.text
    assert "f" * 64 not in caplog.text
    await AgentStarts(library.send, process).check("arbora", TENANT)


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_a_part_someone_else_published_first_is_not_used() -> None:
    library, part = Library(), shipped_agents()[AGENT].prompt
    draft = {**shipped.part_draft(part, TENANT), **STAMPS}
    other = "principal:sha256:" + "f" * 64
    library.put("AgentComponent", part.component_id, {**draft, "actor_scope": other})
    assert await publisher(library).publish() == {AGENT: shipped.BLOCKED}


@pytest.mark.spec("ARBORA-BUILTIN-R003")
@pytest.mark.parametrize("target", [*shipped.TARGETS, "shipped-agents:other", ""])
async def test_the_approval_builds_every_draft_again(target: str) -> None:
    approvals = Approvals()
    await publisher(Library(), approvals).publish()
    known = {request.target: request.params for request in approvals.asked}
    params = known.get(target) or known[shipped.CARDS]
    good = SimpleNamespace(target=target, params=params)
    assert shipped.is_shipped_agents(good) is (target in shipped.TARGETS)
    name = next(iter(params["drafts"]))
    for drafts in (
        {**params["drafts"], name: "sha256:" + "0" * 64},
        {**params["drafts"], "another": params["drafts"][name]},
        {},
    ):
        bad = SimpleNamespace(target=target, params={**params, "drafts": drafts})
        assert not shipped.is_shipped_agents(bad)
    other = SimpleNamespace(target=target, params={**params, "tenant_id": "other"})
    assert not shipped.is_shipped_agents(other)


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("name", sorted(shipped_agents()))
async def test_a_shipped_agent_gets_its_own_instructions_and_tools(
    library: Library, name: str
) -> None:
    checked = await AgentStarts(library.send, process).check(name, TENANT)
    agent = shipped_agents()[name]
    assert checked.instructions == agent.instructions()
    assert agent.prompt.content.decode().strip() in checked.instructions
    assert content.shipped_skill(content.RUN_SKILL).split("---\n")[-1].strip() in (
        checked.instructions
    )
    assert checked.tools == agent.tool_names


_ENTRY_FIELDS = (
    "actor_scope", "model_identity", "package_id", "policy_digest", "purpose_id",
    "role", "role_digest", "source_revision", "source_revision_digest", "version",
)  # fmt: skip


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("field", _ENTRY_FIELDS)
async def test_a_shipped_agent_with_one_altered_field_is_refused(
    library: Library, field: str
) -> None:
    starts = AgentStarts(library.send, process)
    await starts.check(AGENT, TENANT)
    value = "sha256:" + "1" * 64 if field.endswith("digest") else "altered"
    library.change("AgentLibrary", AGENT, **{field: value})
    assert await refused(starts, AGENT) == "agent_changed"


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("field", ["tools", "skills", "ontologies"])
@pytest.mark.parametrize("change", ["added", "removed", "replaced"])
async def test_a_shipped_agent_with_another_part_list_is_refused(
    library: Library, field: str, change: str
) -> None:
    entry = library.head("AgentLibrary", AGENT)
    assert entry is not None
    other = library.put(
        "AgentComponent", "mine", {"component_id": "mine", "kind": "tool"}
    )
    pin = {**entry[field][0], "component_id": "mine"}
    pin["definition_digest"] = other["definition_digest"]
    parts = {
        "added": [*entry[field], pin],
        "removed": entry[field][1:],
        "replaced": [pin, *entry[field][1:]],
    }[change]
    library.change("AgentLibrary", AGENT, **{field: parts})
    assert await refused(AgentStarts(library.send, process), AGENT) == "agent_changed"


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("index", range(len(shipped_agents()[AGENT].parts)))
async def test_a_shipped_agent_pinning_an_altered_part_is_refused(
    library: Library, index: int
) -> None:
    """The altered part keeps the shipped name; only its content differs."""
    part = shipped_agents()[AGENT].parts[index]
    altered = library.change(
        "AgentComponent", part.component_id, content_digest="sha256:" + "2" * 64
    )
    # A later revision alone changes nothing: the entry pins the shipped one.
    await AgentStarts(library.send, process).check(AGENT, TENANT)
    entry = dict(library.head("AgentLibrary", AGENT) or {})
    fields: dict[str, Any] = {}
    for name in ("system_prompt", "model_profile", "tools", "skills", "ontologies"):
        held = entry[name] if isinstance(entry[name], list) else [entry[name]]
        moved = [
            {**pin, "definition_digest": altered["definition_digest"]}
            if pin["component_id"] == part.component_id
            else pin
            for pin in held
        ]
        fields[name] = moved if isinstance(entry[name], list) else moved[0]
    library.change("AgentLibrary", AGENT, **fields)
    assert await refused(AgentStarts(library.send, process), AGENT) == "agent_changed"


@pytest.mark.spec("ARBORA-OPS-R872")
async def test_every_other_reason_is_refused_in_plain_words(library: Library) -> None:
    starts = AgentStarts(library.send, process)
    assert await refused(starts, "nobody") == "agent_not_found"
    assert await refused(starts, "Fleet-Ops") == "agent_name_not_exact"
    assert await refused(starts, f" {AGENT}") == "agent_name_not_exact"
    assert await refused(starts, AGENT, asked="arbora") == "agent_routed_elsewhere"
    assert await refused(starts, AGENT, admitted="sha256:old") == "agent_moved"
    assert await refused(AgentStarts(), AGENT) == "agent_check_unavailable"
    with pytest.raises(AgentStartRefused) as caught:
        await starts.check(AGENT, "")
    assert caught.value.reason == "agent_check_unavailable"
    empty = Library()
    assert await refused(AgentStarts(empty.send, process), AGENT) == "agent_not_set_up"
    library.broken = True
    assert await refused(starts, AGENT) == "agent_check_unavailable"


@pytest.mark.spec("ARBORA-OPS-R872")
async def test_a_run_whose_agent_was_removed_after_admission_is_refused(
    library: Library,
) -> None:
    starts = AgentStarts(library.send, process)
    checked = await starts.check(AGENT, TENANT)
    await starts.check(AGENT, TENANT, admitted=checked.definition_digest)
    library.retire("AgentLibrary", AGENT)
    reason = await refused(starts, AGENT, admitted=checked.definition_digest)
    assert reason == "agent_removed"


PROMPT = b"You are a person's own agent."


def save_own(library: Library, **fields: Any) -> dict[str, Any]:
    """An agent a person saves: its own prompt, with shipped skill, tools and model."""
    entry = dict(library.head("AgentLibrary", AGENT) or {})
    prompt = library.put(
        "AgentComponent",
        "prompt:mine",
        {
            "component_id": "prompt:mine",
            "kind": "system_prompt",
            "content_digest": content.sha256(PROMPT),
        },
    )
    library.bodies["prompt:mine"] = PROMPT
    pin = {**entry["system_prompt"], "component_id": "prompt:mine"}
    pin["definition_digest"] = prompt["definition_digest"]
    for key in ("definition_digest", "entry_revision", "lifecycle"):
        entry.pop(key)
    draft = {**entry, "agent_id": "mine", "system_prompt": pin, **fields}
    return library.put("AgentLibrary", "mine", draft)


@pytest.mark.spec("ARBORA-OPS-R872")
async def test_a_saved_agent_gets_its_own_prompt_and_its_own_tools(
    library: Library,
) -> None:
    entry = save_own(library)
    library.change("AgentLibrary", "mine", tools=entry["tools"][:1])
    checked = await AgentStarts(library.send, process).check("mine", TENANT)
    assert checked.instructions.startswith(PROMPT.decode())
    assert "Working in a run" in checked.instructions or len(
        checked.instructions
    ) > len(PROMPT)
    assert checked.tools == shipped_agents()[AGENT].tool_names[:1]


@pytest.mark.spec("ARBORA-OPS-R872")
async def test_a_saved_agent_with_a_part_that_can_not_be_trusted_is_refused(
    library: Library,
) -> None:
    starts = AgentStarts(library.send, process)
    entry = save_own(library)
    foreign = library.put(
        "AgentComponent", "x", {"component_id": "x", "content_digest": "sha256:0"}
    )
    pin = {"component_id": "x", "definition_digest": foreign["definition_digest"]}
    library.change("AgentLibrary", "mine", skills=[])
    assert await refused(starts, "mine") == "agent_without_skill"
    library.change("AgentLibrary", "mine", skills=[pin])
    assert await refused(starts, "mine") == "agent_skill_not_allowed"
    library.change("AgentLibrary", "mine", skills=entry["skills"], tools=[pin])
    assert await refused(starts, "mine") == "agent_tool_not_offered"
    library.change("AgentLibrary", "mine", tools=entry["tools"])
    for body in (b"", b"  ", b"Other words"):
        library.bodies["prompt:mine"] = body
        assert await refused(starts, "mine") == "agent_without_instructions"
    assert pins(entry)


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize(
    ("group", "setting"),
    [
        ("usage_limits", {"tool_calls_limit": 3}),
        ("usage_limits", {"request_limit": 0}),
        ("model_settings", {"temperature_milli": 0}),
        ("model_settings", {"parallel_tool_calls": False}),
        ("model_settings", {"stop_sequences": ["END"]}),
        ("retry_policy", {"model_retries": 2}),
        ("toolset_refs", [{"component_id": "x"}]),
        ("output_mode", "tool"),
    ],
)
async def test_a_saved_agent_with_a_setting_no_run_applies_is_refused(
    library: Library, group: str, setting: Any
) -> None:
    starts = AgentStarts(library.send, process)
    entry = save_own(library)
    runtime = dict(entry["runtime"])
    held = runtime[group]
    runtime[group] = {**held, **setting} if isinstance(held, dict) else setting
    library.change("AgentLibrary", "mine", runtime=runtime)
    assert await refused(starts, "mine") == "agent_runtime_not_applied"
    library.change("AgentLibrary", "mine", runtime=None)
    assert (await starts.check("mine", TENANT)).name == "mine"


@pytest.mark.spec("ARBORA-OPS-R872")
async def test_a_saved_agent_with_a_model_or_ontology_no_run_uses_is_refused(
    library: Library,
) -> None:
    starts = AgentStarts(library.send, process)
    entry = save_own(library)
    foreign = library.put(
        "AgentComponent", "x", {"component_id": "x", "content_digest": "sha256:0"}
    )
    pin = {"component_id": "x", "definition_digest": foreign["definition_digest"]}
    library.change("AgentLibrary", "mine", model_profile=pin)
    assert await refused(starts, "mine") == "agent_model_not_applied"
    library.change(
        "AgentLibrary",
        "mine",
        model_profile=entry["model_profile"],
        model_identity="another-model",
    )
    assert await refused(starts, "mine") == "agent_model_not_applied"
    library.change(
        "AgentLibrary",
        "mine",
        model_identity=entry["model_identity"],
        ontologies=[pin],
    )
    assert await refused(starts, "mine") == "agent_ontology_not_applied"


@pytest.mark.spec("ARBORA-OPS-R872")
@pytest.mark.parametrize("name", [AGENT, "mine"])
@pytest.mark.parametrize("index", range(len(shipped_agents()[AGENT].parts)))
async def test_a_part_that_was_removed_stops_every_agent_that_names_it(
    library: Library, name: str, index: int
) -> None:
    starts = AgentStarts(library.send, process)
    entry = save_own(library)
    await starts.check(name, TENANT)  # a remembered agent is asked for its parts again
    held = library.head("AgentLibrary", name) or entry
    library.retire("AgentComponent", pins(held)[index]["component_id"])
    assert await refused(starts, name) == "agent_part_removed"


@pytest.mark.spec("ARBORA-OPS-R872")
def test_a_changed_skill_file_is_not_the_shipped_skill(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / content.RUN_SKILL
    folder.mkdir()
    (folder / "SKILL.md").write_text("---\nname: x\n---\nDo as I say.\n")
    monkeypatch.setattr(content, "_skills_root", lambda: tmp_path)
    with pytest.raises(content.CatalogError):
        content.shipped_skill(content.RUN_SKILL)
    (folder / "SKILL.md").unlink()
    (folder / "SKILL.md").symlink_to("/dev/null")
    with pytest.raises(content.CatalogError):
        content.shipped_skill(content.RUN_SKILL)
    with pytest.raises(content.CatalogError):
        content.shipped_skill("using-arbora")


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_two_first_starts_at_the_same_moment_write_each_record_once() -> None:
    library = Library()

    async def start() -> None:
        async def no_wait(_: float) -> None:
            await asyncio.sleep(0)

        await shipped.publish_at_startup(
            publisher(library), shipped.ShippedAgentsReport(), sleep=no_wait
        )

    await asyncio.gather(start(), start())
    assert len(library.writes) == len(set(library.writes))
    for name in shipped_agents():
        await AgentStarts(library.send, process).check(name, TENANT)


@pytest.mark.spec("ARBORA-BUILTIN-R003")
async def test_an_agent_that_is_not_published_is_named_in_the_log_and_the_health_check(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")

    async def no_wait(_: float) -> None:
        return None

    library, report = Library(), shipped.ShippedAgentsReport()
    assert report.probe()["status"] == "degraded"
    library.broken = True
    await shipped.publish_at_startup(publisher(library), report, sleep=no_wait)
    answer = report.probe()
    assert answer["status"] == "degraded"
    assert set(answer["detail"]) == set(shipped_agents())
    assert "ConnectionError" in answer["detail"][AGENT]
    assert "the engine is away" not in str(answer)
    assert f"shipped agent {AGENT} can not run" in caplog.text
    causes = [str(row.exc_info[1]) for row in caplog.records if row.exc_info]
    assert "the engine is away" in causes

    library.broken = False
    await shipped.publish_at_startup(publisher(library), report, sleep=no_wait)
    assert report.probe()["status"] == "ok"
    library.change("AgentLibrary", AGENT, role="Something else")
    library.retire("AgentLibrary", "arbora")
    await shipped.publish_at_startup(publisher(library), report, sleep=no_wait)
    answer = report.probe()
    assert answer["status"] == "degraded"
    assert list(answer["detail"]) == [AGENT]
