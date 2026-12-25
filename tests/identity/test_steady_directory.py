"""A short fault of the engine does not turn a person away (ARBORA-IDENTITY-R063)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest

from arbora.identity.engine import IdentityUnavailable
from arbora.identity.steady_directory import PAUSES_S, WITHIN_S, SteadyDirectory

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-IDENTITY-R063")]
_READS = {
    "session_holder": ("secret-of-a-session",),
    "linked": ("idp", "subject-of-ann"),
    "current": ("usr:ann",),
    "cutoff": ("usr:ann",),
}
_WRITES = {
    "sign_in": ({"session_token": "secret-of-a-session"},),
    "open_session": ({"session_token": "secret-of-a-session"},),
    "end_session": ("secret-of-a-session",),
    "end_tokens": ("usr:ann", None),
}
_RECORD = {"record": ("usr:ann", "", "user")}


class _Refused(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(f"{code}: usr:ann has a private detail")
        self.code = code


class _Engine:
    """Answers with the given faults first, then with a value; it counts what arrives."""

    def __init__(self, *faults: BaseException, takes: float = 0.0) -> None:
        self._faults: Iterator[BaseException] = iter(faults)
        self.asked, self.waited, self.now, self._takes = 0, [0.0] * 0, 0.0, takes

    def __getattr__(self, name: str) -> Any:
        async def answer(*_given: Any) -> Any:
            self.asked += 1
            self.now += self._takes
            if fault := next(self._faults, None):
                raise fault
            return {"answer": name}

        return answer

    async def sleep(self, pause: float) -> None:
        self.waited.append(pause)
        self.now += pause

    def steady(self) -> SteadyDirectory:
        return SteadyDirectory(self, clock=lambda: self.now, sleep=self.sleep)


@pytest.mark.parametrize("name", _READS)
@pytest.mark.parametrize(
    "fault",
    [_Refused("BUSY"), TimeoutError(), ConnectionResetError(), IdentityUnavailable("")],
)
async def test_a_read_is_asked_again(name: str, fault: BaseException) -> None:
    engine = _Engine(fault, fault)
    answer = await getattr(engine.steady(), name)(*_READS[name])
    assert answer == {"answer": name}
    assert engine.waited == list(PAUSES_S[:2])


@pytest.mark.parametrize("name", _READS)
async def test_the_fault_comes_through_when_it_stays(name: str) -> None:
    engine = _Engine(*[TimeoutError() for _ in range(9)])
    with pytest.raises(TimeoutError):
        await getattr(engine.steady(), name)(*_READS[name])
    assert engine.asked == len(PAUSES_S) + 1


async def test_slow_faults_end_within_the_bound() -> None:
    engine = _Engine(*[TimeoutError() for _ in range(9)], takes=2.0)
    with pytest.raises(TimeoutError):
        await engine.steady().linked("idp", "subject-of-ann")
    assert engine.asked == 2
    assert engine.now <= WITHIN_S + 2.0


@pytest.mark.parametrize("name", [*_READS, *_WRITES])
@pytest.mark.parametrize(
    "answer", [_Refused("ACCESS_DENIED"), PermissionError("disabled")]
)
async def test_an_answer_is_never_asked_again(name: str, answer: BaseException) -> None:
    engine = _Engine(answer)
    with pytest.raises(type(answer)):
        await getattr(engine.steady(), name)(*(_READS | _WRITES)[name])
    assert engine.asked == 1


@pytest.mark.parametrize("name", _WRITES)
async def test_a_write_is_sent_again_only_if_the_engine_did_not_begin(
    name: str,
) -> None:
    refused = _Engine(_Refused("BUSY"))
    await getattr(refused.steady(), name)(*_WRITES[name])
    assert refused.asked == 2
    unclear = _Engine(TimeoutError())
    with pytest.raises(TimeoutError):
        await getattr(unclear.steady(), name)(*_WRITES[name])
    assert unclear.asked == 1


async def test_the_two_audit_entries_are_never_written_twice() -> None:
    engine = _Engine(_Refused("BUSY"))
    with pytest.raises(_Refused):
        await engine.steady().record(*_RECORD["record"])
    assert engine.asked == 1


async def test_the_log_names_the_fault_and_no_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    engine = _Engine(_Refused("BUSY"), TimeoutError(), takes=0.3)
    with caplog.at_level(logging.WARNING):
        await engine.steady().session_holder(*_READS["session_holder"])
    first, second = caplog.messages
    assert "session.resolve" in first and "_Refused BUSY, try 1, after 300 ms" in first
    assert "TimeoutError without a code, try 2" in second and "asked again" in second
    assert not any(word in caplog.text for word in ("secret-of", "usr:ann", "private"))
