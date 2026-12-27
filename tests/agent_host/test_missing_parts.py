"""Every port of arbora names a missing part, and none is quiet (ARBORA-A2A-R051.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from meristem.host_ports import (
    EngineDecisionRefused,
    PartRefused,
    PartUnavailable,
)

from arbora.agent_host.declared_ways import RunWays
from arbora.agent_host.ecosystem_ports import brief_port, look_port
from arbora.agent_host.harness_cycle import HostCycleProvider
from arbora.api.domain.agent_host import port_services as services
from arbora.api.domain.agent_host.host_port_adapters import (
    HOST_PORT_FIELDS,
    EngineDecisionAdapter,
    decision_port,
    study_content_reader,
)
from arbora.api.domain.agent_host.missing_part import PartUnclear, missing_part
from arbora.api.error_kinds import ERROR_KINDS
from arbora.api.errors import ArboraErrorCode

pytestmark = pytest.mark.spec("ARBORA-A2A-R051.1")

RUN = "run-1"


def _tenant(_run: str) -> str:
    return "t"


def _brief(call: Any) -> Any:
    return brief_port(call, lambda: RUN)(None)


def _look(call: Any) -> Any:
    async def intent(*_args: Any) -> None:
        raise AssertionError("the look calls no tool")

    look = look_port(call, intent, lambda: RUN, frozenset)
    return look(SimpleNamespace(task="hello"))


def _summary(call: Any) -> Any:
    async def model(*_args: Any) -> Mapping[str, Any]:
        raise AssertionError("the model gets no context that was not compiled")

    return services.SummaryService(call, model)({"run_id": RUN}, RUN)


def _study(call: Any) -> Any:
    read = services.StudyContentService(call, lambda: RUN, _tenant)
    return study_content_reader(read)("t", "g", "node", 1)


def _measure(call: Any) -> Any:
    measure = services.TechniqueMeasureService(call, lambda: RUN, _tenant, lambda: 0)
    return measure("technique", "arm", "digest")


def _bytes(step: Any) -> bytes:
    return repr(step).encode()


def _trace(call: Any) -> Any:
    owner = SimpleNamespace(
        run_id=RUN,
        work_item_id="w",
        session=SimpleNamespace(tenant="t", graph="g"),
        task_id="task-1",
        claim={"lease_epoch": 1, "fencing_token": 1},
    )
    receipts = services.RunTraceReceipts(
        call, lambda _run: owner, lambda _r: {}, _bytes
    )
    return receipts.commit(RUN, [])


def _cycle(call: Any) -> Any:
    return HostCycleProvider(call)._library(RUN)


def _decision(call: Any) -> Any:
    ask = decision_port(
        call, tenant_of=_tenant, graph_of=_tenant, schema_of=lambda *_names: {}
    )
    return ask("BranchSelect", {"run_id": RUN, "arms": ["a"]}, "task")


def _engine(call: Any) -> Any:
    engine = EngineDecisionAdapter(call, lambda _method: None, tenant_of=_tenant)
    return engine.read("NoSuchMethod", {}, run_ref=RUN)


#: Each port that reads an operation of arbora for a run.
READS: Mapping[str, Callable[[Any], Any]] = MappingProxyType(
    {
        "ecosystem_brief": _brief,
        "ecosystem_look": _look,
        "summary_provider": _summary,
        "study_content": _study,
        "technique_measure": _measure,
        "cycle": _cycle,
    }
)
#: Each other port, with what it does when it can not answer.
OTHERS: Mapping[str, str] = MappingProxyType(
    {
        "run_trace": "a write; see its own test here",
        "engine_decision": "ends with the code of the engine; see its own test here",
        "decision": "abstains with the code; see its own test here",
        "decide": "makes the plan in this process",
        "models": "the door of the models ends the request with its code",
        "scaffold_publication": "ends with the code of the operation",
        "native": "each call gives the model the answer of arbora",
        "fleet": "a view of the catalogue in this process",
        "remote": "the connection ends with the fault of the server",
        "tool_client": "the connection ends with the fault of the server",
        "keepalive": "ends the run when its hold is gone",
        "tool_scope": "counts in this process",
        "run_history": "ends the run without its history",
        "run_memory": "not bound yet",
        "agent_steps": "ends the step with its reason",
        "step_gate": "holds the run",
        "alternatives": "data of this process",
        "call_effect": "a change, until the call says why it is refused",
        "more_changes": "the program may change no more",
        "cut_off_calls": "ends the run, which can go on again later",
        "program_workers": "ends the run without a closed process",
        "caller": "ends the step with the answer of arbora",
        "approval": "waits, and ends at its time",
        "confirm": "answers no, with the reason",
        "sandbox_processes": "a table of this process",
        "liveness_wait": "a clock",
        "checkpoint_store": "ends the run that can not be saved",
        "events": "ends the run whose events are lost",
        "changeset_submitter": "answers that the source refused",
        "gate_runner": "ends with the fault of the workspace",
        "probe": "answers with the fault of the probe",
    }
)


def test_no_port_is_outside_of_this_list() -> None:
    assert READS.keys() | OTHERS.keys() == set(HOST_PORT_FIELDS)
    assert not READS.keys() & OTHERS.keys()


def _answers(code: str) -> Any:
    async def call(*_args: Any, **_more: Any) -> dict[str, Any]:
        return {"outcome": "refused", "refusal_code": code, "payload": {}}

    return call


@pytest.mark.parametrize("port", READS)
async def test_a_source_that_can_not_be_read_is_named(port: str) -> None:
    with pytest.raises(PartUnavailable) as fault:
        await READS[port](_answers("UNAVAILABLE"))
    assert fault.value.reason == "UNAVAILABLE"


@pytest.mark.parametrize("port", sorted(READS.keys() - {"study_content"}))
@pytest.mark.parametrize("code", ["SCOPE_REQUIRED", "APPROVAL_REQUIRED", "NOT_LISTED"])
async def test_a_refusal_is_never_told_as_a_fault(port: str, code: str) -> None:
    with pytest.raises(PartRefused) as refused:
        await READS[port](_answers(code))
    assert refused.value.reason == code


async def test_a_hidden_study_source_is_absent() -> None:
    for code in ("SCOPE_REQUIRED", "NOT_FOUND"):
        with pytest.raises(LookupError, match="not found"):
            await _study(_answers(code))


async def test_a_record_with_an_unknown_end_is_no_missing_part() -> None:
    with pytest.raises(PartUnclear) as unclear:
        await _trace(_answers("INDETERMINATE"))
    assert (unclear.value.code, unclear.value.reason) == (
        "OUTCOME_UNKNOWN",
        "INDETERMINATE",
    )
    with pytest.raises(PartUnavailable):
        await _trace(_answers("UNAVAILABLE"))


async def test_a_decision_that_is_missing_names_its_code() -> None:
    with pytest.raises(EngineDecisionRefused):
        await _engine(_answers("UNAVAILABLE"))
    verdict = await _decision(_answers("POLICY_UNAVAILABLE"))
    assert verdict.abstention == "POLICY_UNAVAILABLE"


def test_every_code_of_arbora_has_one_kind_that_the_harness_knows() -> None:
    from meristem.core.fault_codes import FAULT_KINDS, KINDS

    assert ERROR_KINDS.keys() == set(ArboraErrorCode)
    assert set(ERROR_KINDS.values()) <= KINDS
    given = RunWays().fault_kinds()
    assert all(FAULT_KINDS.get(code, kind) == kind for code, kind in given.items())


@pytest.mark.parametrize("code", ArboraErrorCode)
def test_only_a_fault_becomes_a_part_that_may_be_left_out(
    code: ArboraErrorCode,
) -> None:
    fault = missing_part("an.operation", code.value)
    can_be_covered = ERROR_KINDS[code] in {"fault", "unknown_end"}
    assert isinstance(fault, PartUnavailable) is can_be_covered
