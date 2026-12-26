"""No model request goes past the one door (ARBORA-CAPACITY-R752.2)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import arbora

ROOT = Path(arbora.__file__).parent


@pytest.mark.spec("ARBORA-CAPACITY-R752.2")
def test_nothing_in_arbora_reaches_a_model_past_the_door() -> None:
    """A model is made in one place, and that place puts it behind the door."""
    makes = re.compile(
        r"\b(?:OpenAI|Anthropic|Google|Groq|Mistral|Bedrock)\w*Model\(|\binfer_model\("
        r"|\bAsyncOpenAI\(|/chat/completions|_endpoint_model\("
    )
    found = {
        str(path.relative_to(ROOT))
        for path in ROOT.rglob("*.py")
        if makes.search(path.read_text(encoding="utf-8"))
    }
    # evals measures a model by itself, in a process of its own without an arbora.
    assert found == {"agent_runs.py", "evals/adapters.py"}


@pytest.mark.spec("ARBORA-CAPACITY-R752.2")
def test_each_agent_gets_its_model_from_the_door() -> None:
    """Each module that builds an agent is known, and says where its model comes from."""
    builds = re.compile(r"(?<![\w.])Agent\(\s*([\w.]+)")
    found = {
        str(path.relative_to(ROOT)): match.group(1)
        for path in ROOT.rglob("*.py")
        if "from pydantic_ai import Agent" in (text := path.read_text(encoding="utf-8"))
        for match in builds.finditer(text)
    }
    assert found == {
        # It wraps what the door gave, so that the wait for a place is no work.
        "api/domain/mcp_server/task_plan_runtime.py": "ClockedModel",
        # It asks once which parts a question has.
        "mcp_server/question_split.py": "models",
        # The page's agent asks no model: it hands the turn to a run of arbora.
        "webui_host/webui_co_service.py": "build_orchestrator_model",
    }
    planner = ROOT / "api/domain/mcp_server/task_plan_runtime.py"
    assert "place_of(resolve_model(base.model))" in planner.read_text(encoding="utf-8")
