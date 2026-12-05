"""The first-try task format (ARBORA-FLEET-R093.1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from arbora.evals.tasks import TaskInvalid, load_file, load_suite, task_schema

ROOT = Path(__file__).resolve().parents[2] / "evals" / "mcp-first-try"
VALID = {
    "tasks": [
        {
            "id": "graph-one",
            "area": "graph",
            "family": "eg.graph",
            "prompt": "List some nodes from my knowledge graph.",
            "expect": {"kind": "op_call", "op": "eg.graph.GetNodesByLabel"},
            "budget": 3,
        }
    ]
}


def _write(tmp_path: Path, body: object, name: str = "graph.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(body), encoding="utf-8")
    return path


def _mutated(**changes: object) -> dict[str, object]:
    task = json.loads(json.dumps(VALID["tasks"][0]))
    task.update(changes)
    return {"tasks": [task]}


@pytest.mark.spec("ARBORA-FLEET-R093.1")
def test_valid_task_loads_and_each_schema_fault_is_named(tmp_path: Path) -> None:
    assert load_file(_write(tmp_path, VALID))[0].budget == 3
    faults = {
        "tasks.0.area": _mutated(area="weather"),
        "tasks.0.budget": _mutated(budget=0),
        "tasks.0.family": _mutated(family="nodots"),
        "tasks.0.prompt": _mutated(
            prompt="Please call eg.graph.GetNodesByLabel for me."
        ),
        "tasks.0.expect": _mutated(expect={"kind": "op_call"}),
        "tasks.0.id": {"tasks": [{**VALID["tasks"][0], "id": "Bad Id"}]},
        "tasks.0.extra": _mutated(extra=1),
    }
    for field, body in faults.items():
        path = _write(tmp_path, body, "fault.yaml")
        with pytest.raises(TaskInvalid) as raised:
            load_file(path)
        assert raised.value.code == "TASK_INVALID"
        assert raised.value.file == "fault.yaml"
        assert raised.value.field.startswith(field.rsplit(".", 1)[0]), (
            field,
            raised.value,
        )
    predicate = _mutated(expect={"kind": "result_predicate", "predicate": "made_up"})
    with pytest.raises(TaskInvalid) as unknown:
        load_file(_write(tmp_path, predicate, "p.yaml"))
    assert "predicate" in unknown.value.field


@pytest.mark.spec("ARBORA-FLEET-R093.1")
def test_the_published_schema_matches_the_model_and_the_shipped_files_load() -> None:
    published = json.loads((ROOT / "task.schema.json").read_text(encoding="utf-8"))
    assert published == json.loads(json.dumps(task_schema()))
    suite = load_suite(ROOT)
    assert len(suite.tasks) >= 10 and suite.digest.startswith("sha256:")


@pytest.mark.spec("ARBORA-FLEET-R093.1")
def test_a_duplicate_task_id_is_refused(tmp_path: Path) -> None:
    (tmp_path / "tasks").mkdir()
    _write(tmp_path / "tasks", VALID, "a.yaml")
    _write(tmp_path / "tasks", VALID, "b.yaml")
    with pytest.raises(TaskInvalid) as raised:
        load_suite(tmp_path)
    assert raised.value.file == "b.yaml" and raised.value.field == "id"
