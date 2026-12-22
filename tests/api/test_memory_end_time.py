"""Memory entries that end at a stated time (ARBORA-OPS-R934)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import memory

pytestmark = pytest.mark.spec("ARBORA-OPS-R934")
_SECRET = "only for an hour"


class _Kv:
    """The engine's KV methods, which replay a key and refuse it for another request."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.done: dict[str, tuple[Any, Any]] = {}

    async def _send(
        self, method: str, params: Any, _graph: Any, *, idempotency_key: str | None
    ) -> Any:
        if idempotency_key is None:
            return getattr(self, method)(params)
        request = (method, sorted(params.items()))
        if idempotency_key not in self.done:
            self.done[idempotency_key] = (request, getattr(self, method)(params))
        first, answer = self.done[idempotency_key]
        assert first == request, "IDEMPOTENCY_CONFLICT"
        return answer

    def KvGet(self, params: Any) -> Any:
        return self.rows.get(params["key"])

    def KvPut(self, params: Any) -> Any:
        version = self.rows.get(params["key"], {"version": 0})["version"] + 1
        self.rows[params["key"]] = {"value": params["value"], "version": version}
        return {"version": version}

    def KvCas(self, params: Any) -> Any:
        version = self.rows.get(params["key"], {"version": 0})["version"]
        if version != params["expected_version"]:
            return {"swapped": False, "version": version}
        self.rows[params["key"]] = {"value": params["new"], "version": version + 1}
        return {"swapped": True, "version": version + 1}

    def KvScan(self, params: Any) -> Any:
        rows = [{"key": key, **row} for key, row in sorted(self.rows.items())]
        return {"entries": [r for r in rows if r["key"].startswith(params["prefix"])]}


class _Host:
    def __init__(self) -> None:
        self.now, self.kv = 1_000_000, _Kv()

    async def __call__(self, name: str, idem: str | None = None, **params: Any) -> Any:
        context = SimpleNamespace(
            services={"engine": lambda: self.kv, "clock": lambda: self.now},
            caller=SimpleNamespace(session=None, effective_scopes=frozenset()),
            idempotency_key=idem,
        )
        handler = getattr(memory, f"handle_memory_{name}")
        return (await handler(context, params, None))["value"]


async def test_an_ended_entry_is_never_returned() -> None:
    host = _Host()
    await host("write", "a", key="note", value={"text": _SECRET}, expires_in_s=60)
    await host("write", "b", key="kept", value={"text": "stays"})
    host.now += 59_999
    read = await host("read", key="note")
    assert (read["found"], read["value"]) == (True, {"text": _SECRET})
    assert read["ends_at_ms"] == 1_060_000

    host.now += 1
    # Nothing has cleaned up: the content is still stored, and no read returns it.
    assert _SECRET.encode() in host.kv.rows["default/note"]["value"]
    read = await host("read", key="note")
    assert (read["found"], read["value"], read["version"]) == (False, {}, 0)
    assert [row["key"] for row in (await host("list"))["entries"]] == ["kept"]


async def test_the_next_write_with_an_end_time_takes_the_ended_content_out() -> None:
    host = _Host()
    await host("write", "a", key="note", value={"text": _SECRET}, expires_in_s=60)
    await host("write", "b", key="kept", value={"text": "stays"})
    host.now += 60_000
    await host("write", "c", key="other", value={"n": 1}, expires_in_s=60)
    assert _SECRET.encode() not in host.kv.rows["default/note"]["value"]
    assert (await host("read", key="kept"))["value"] == {"text": "stays"}
    assert (await host("read", key="other"))["value"] == {"n": 1}


@pytest.mark.parametrize("extra", [{}, {"expires_in_s": 60}])
async def test_a_name_is_free_again_after_the_end(extra: dict[str, int]) -> None:
    host = _Host()
    first = {"key": "note", "expected_version": 0}
    await host("write", "a", **first, value={"n": 1}, expires_in_s=60)
    assert not (await host("write", "b", **first, value={"n": 2}))["swapped"]
    host.now += 60_000
    for _ in range(2):  # the second one is the client's repetition
        assert (await host("write", "c", **first, value={"n": 3}, **extra))["swapped"]
    assert (await host("read", key="note"))["value"] == {"n": 3}


async def test_a_repeated_request_keeps_the_first_end_time() -> None:
    host = _Host()
    request = {"key": "note", "value": {"n": 1}, "expires_in_s": 60}
    first = await host("write", "a", **request)
    host.now += 5_000
    assert await host("write", "a", **request) == first
    assert (await host("read", key="note"))["ends_at_ms"] == 1_060_000


async def test_a_value_cannot_carry_an_end_mark_of_its_own() -> None:
    with pytest.raises(OperationRefused) as refused:
        await _Host()("write", "a", key="note", value={"$ends_at_ms": 1})
    assert refused.value.code == "INVALID_ARGUMENT"
