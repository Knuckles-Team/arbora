"""The list of what arbora's process may ask is exactly what the code asks (R036.2).

A question that is missing on the list fails only at run time, and one that nobody asks any
more is a right without a use. So the questions are collected from the code: from each part
that gets the sender of the process. A new part that gets it has to be named here.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest
from medulla.generated._ids import METHOD_IDS

import arbora
from arbora.mcp_server.process_send import (
    PROCESS_METHODS,
    PROCESS_NAMESPACES,
    PROCESS_READS,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R036.2")
_ROOT = Path(arbora.__file__).parent

#: Who gets the sender, and the modules in which it is asked. An empty entry only passes
#: the sender on, and whoever gets it from there has its own entry.
_ASKERS: dict[str, tuple[str, ...]] = {
    "AgentChoice": ("a2a/choice.py",),
    "HostedInvocation": (),
    "TenantSeeds": ("api/invoke/approval_seeding.py", "api/invoke/approval_rules.py"),
    "WorkflowRecords": ("usecase/workflow_records.py",),
    "_admission_gate_from_config": (),
    "_decision_wiring": ("a2a/engine_decide.py", "a2a/held_output_source.py"),
    "_seeded_gate_reader": (),
    "agents.bind": (
        "a2a/agent_start.py",
        "a2a/library_reads.py",
        "a2a/template_start.py",
    ),
    "bind_fleet_gateway": (),
    "bind_team_coordination": ("api/domain/a2a/team.py",),
    "build_ask_decide": ("a2a/engine_decide.py",),
    "build_invoke_services": (),
    "capacity_verdict_ask": ("fleet/capacity_binding.py",),
    "decide.bind": ("a2a/engine_decide.py",),
    "engine_ask": ("api/domain/fleet/ranking.py",),
    "engine_authority": ("gateway/credential_engine.py",),
    "engine_gate_reader": ("api/invoke/gate_class.py",),
    "engine_port": ("api/domain/fleet/engine_admission.py",),
    "engine_tool_order": ("fleet/tool_ranking.py",),
    "production_changeset_seams": ("agent_host/changeset_seams.py",),
    "resource_gate_for_host": ("access/host_ports.py",),
    "served_autonomy": ("api/invoke/autonomy.py",),
    "tool_ranker_for": (),
    "with_capacity": ("fleet/capacity_binding.py",),
    "with_model_capacity": (
        "mcp_server/model_capacity.py",
        "fleet/model_processes.py",
    ),
}
_SENDERS = {"ask_engine", "engine_send", "gate_send"}
_OPERATIONS = {"op", "operation"}


def _trees() -> Iterator[ast.Module]:
    for path in (_ROOT / "mcp_server").rglob("*.py"):
        yield ast.parse(path.read_text())
    for name in ("api/invoke/bootstrap.py", "a2a/held_output_source.py"):
        yield ast.parse((_ROOT / name).read_text())


def _reads_sender(value: ast.expr) -> bool:
    text = ast.unparse(value)
    return "process_sender(" in text or "'engine_send'" in text


def _sender_names(function: ast.AST) -> set[str]:
    return _SENDERS | {
        target.id
        for node in ast.walk(function)
        if isinstance(node, ast.Assign) and _reads_sender(node.value)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _is_sender(value: ast.expr, names: set[str]) -> bool:
    if isinstance(value, ast.Attribute):
        return value.attr == "engine_send"
    return isinstance(value, ast.Name) and value.id in names


_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _functions(tree: ast.Module) -> list[_Function]:
    return [node for node in ast.walk(tree) if isinstance(node, _Function)]


def _hands_on(node: ast.AST, function: _Function) -> tuple[str, list[ast.expr]]:
    """Who gets values here, and which: the called function, or the caller of this one."""
    if isinstance(node, ast.Call):
        name = ".".join(ast.unparse(node.func).split(".")[-2:])
        return name, [*node.args, *(k.value for k in node.keywords)]
    if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple):
        return function.name, node.value.elts
    return "", []


def _receivers(tree: ast.Module) -> Iterator[str]:
    """What gets the sender as an argument, or gives it back."""
    for function in _functions(tree):
        names = _sender_names(function)
        for node in ast.walk(function):
            receiver, given = _hands_on(node, function)
            if any(_is_sender(value, names) for value in given):
                yield receiver


def _words(node: ast.AST) -> set[str]:
    return {
        found.value
        for found in ast.walk(node)
        if isinstance(found, ast.Constant) and isinstance(found.value, str)
    }


def _operations(function: ast.AST) -> set[str]:
    """The operations that the function names under ``op`` or ``operation``."""
    return {
        str(value.value)
        for node in ast.walk(function)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Constant)
        and key.value in _OPERATIONS
        and isinstance(value, ast.Constant)
    }


def _reads(function: _Function) -> set[tuple[str, str]]:
    here = _words(function) & set(PROCESS_READS)
    return {(method, op) for method in here for op in _operations(function)}


def _asked() -> tuple[set[str], set[tuple[str, str]]]:
    """Every method that is asked, and for some of them which operation."""
    methods: set[str] = set()
    reads: set[tuple[str, str]] = set()
    for name in sorted({name for names in _ASKERS.values() for name in names}):
        tree = ast.parse((_ROOT / name).read_text())
        methods |= _words(tree) & METHOD_IDS
        reads |= {read for function in _functions(tree) for read in _reads(function)}
    return methods, reads


def test_each_part_that_gets_the_sender_of_the_process_is_named() -> None:
    found = {name for tree in _trees() for name in _receivers(tree)}
    assert found == set(_ASKERS)


def test_the_list_holds_every_question_and_no_other() -> None:
    methods, reads = _asked()
    listed = PROCESS_METHODS | set(PROCESS_READS) | set(PROCESS_NAMESPACES)
    assert methods == listed
    allowed = {(m, op) for m, (_, ops) in PROCESS_READS.items() for op in ops}
    assert reads == allowed
