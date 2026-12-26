"""The key-value records of an engine, in memory, with the answers of the real one."""

from __future__ import annotations

from typing import Any

__all__ = ["KeptRecords"]


class KeptRecords:
    """``rows`` holds the value and the version of each key of the one namespace."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[bytes, int]] = {}

    async def _send(
        self, method: str, params: dict[str, Any], _graph: Any, *, idempotency_key: Any
    ) -> Any:
        assert params["shared"] is False
        return getattr(self, method)(params)

    def KvGet(self, asked: dict[str, Any]) -> Any:
        found = self.rows.get(asked["key"])
        return None if found is None else {"value": found[0], "version": found[1]}

    def KvScan(self, asked: dict[str, Any]) -> dict[str, Any]:
        rows = [
            {"key": key, "value": value, "version": version}
            for key, (value, version) in sorted(self.rows.items())
            if key.startswith(asked["prefix"])
        ]
        return {"entries": rows[: asked["limit"]], "next_cursor": None}

    def KvCas(self, asked: dict[str, Any]) -> dict[str, Any]:
        key, version = asked["key"], self.rows.get(asked["key"], (b"", 0))[1]
        if version != asked["expected_version"]:
            return {"swapped": False, "version": version}
        if asked["new"] is None:
            del self.rows[key]
            return {"swapped": True, "version": 0}
        self.rows[key] = (asked["new"], version + 1)
        return {"swapped": True, "version": version + 1}
