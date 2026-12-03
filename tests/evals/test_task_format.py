"""ARBORA-FLEET-R093.1: task format: prompt, machine-checkable outcome and call budget."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from arbora.evals.tasks import (
    AREAS,
    SUITE_ROOT,
    TaskInvalid,
    load_suite,
    task_file_schema,
)

GOOD: dict[str, Any] = {
    "tasks": [
        {
            "id": "records-read-one",
            "area": "records",
            "family": "memory.read",
            "prompt": "Read the stored note named plan and show it to me.",
            "expect": {
                "type": "op_call",
                "op": "memory.read",
                "params_match": {"key": "plan"},
            },
            "budget": 3,
        },
        {
            "id": "graph-count-agents",
            "area": "graph",
            "family": "eg.graph",
            "prompt": "How many Agent nodes are in the graph?",
            "expect": {
                "type": "result_predicate",
                "predicate": "node_count_gte",
                "args": {"value": 1},
            },
            "budget": 4,
        },
    ]
}


def _write(root: Path, name: str, body: Any) -> None:
    folder = root / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(yaml.safe_dump(body), encoding="utf-8")


def _fault(tmp_path: Path, mutate: Any) -> TaskInvalid:
    body = json.loads(json.dumps(GOOD))
    mutate(body)
    _write(tmp_path, "broken.yaml", body)
    with pytest.raises(TaskInvalid) as raised:
        load_suite(tmp_path)
    return raised.value


@pytest.mark.spec("ARBORA-FLEET-R093.1")
def test_valid_task_loads_and_each_schema_fault_is_named(tmp_path: Path) -> None:
    _write(tmp_path, "records.yaml", GOOD)
    suite = load_suite(tmp_path)
    assert [t.id for t in suite.tasks] == ["graph-count-agents", "records-read-one"]
    assert len(suite.digest) == 64
    assert suite.by_id("records-read-one").budget == 3

    cases = {
        "budget": lambda b: b["tasks"][0].update(budget=0),
        "area": lambda b: b["tasks"][0].update(area="weather"),
        "expect": lambda b: b["tasks"][0].update(expect={"type": "op_call"}),
        "prompt": lambda b: b["tasks"][0].update(
            prompt="Please call memory.read with the key plan."
        ),
        "args": lambda b: b["tasks"][1]["expect"].update(args={}),
    }
    for name, mutate in cases.items():
        fault = _fault(tmp_path, mutate)
        assert fault.code == "TASK_INVALID"
        assert fault.file == "broken.yaml"
        assert name in fault.field, (name, fault.field)
        (tmp_path / "tasks" / "broken.yaml").unlink()

    _write(tmp_path, "twin.yaml", GOOD)
    with pytest.raises(TaskInvalid, match="duplicate"):
        load_suite(tmp_path)


@pytest.mark.spec("ARBORA-FLEET-R093.1")
def test_the_published_schema_matches_the_models_and_closes_the_area_list() -> None:
    published = json.loads(
        (SUITE_ROOT / "task.schema.json").read_text(encoding="utf-8")
    )
    assert published == task_file_schema()
    assert set(published["$defs"]["Task"]["properties"]["area"]["enum"]) == set(AREAS)
