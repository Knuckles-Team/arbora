"""Arbora's table knows every refusal code of the engine it is locked to."""

from __future__ import annotations

import json
from importlib.metadata import version
from pathlib import Path

import pytest

from arbora.api.engine_errors import ENGINE_ERRORS
from arbora.api.engine_refusals import _BY_STATUS
from arbora.api.errors import EngineRefusal, to_envelope

pytestmark = pytest.mark.spec("ARBORA-OPS-R009.15")

LISTED = json.loads(Path(__file__).with_name("engine_codes.json").read_text())


def test_the_list_is_the_one_of_the_installed_engine() -> None:
    assert LISTED["medulla"] == version("medulla")


def test_every_code_of_the_engine_has_its_status() -> None:
    assert len(LISTED["codes"]) > 1400
    assert sorted(set(LISTED["codes"]) - ENGINE_ERRORS.keys()) == []


def test_a_code_stands_in_one_group_only() -> None:
    codes = [code for _, group in _BY_STATUS for code in group.split()]
    assert len(codes) == len(set(codes))


def _answered(code: str) -> str:
    _status, envelope = to_envelope(
        EngineRefusal(code), op="spec.status", request_id="r", registry_digest="d"
    )
    return envelope["error"]["code"]


def test_no_code_of_the_engine_becomes_internal() -> None:
    hidden = [c for c in LISTED["codes"] if _answered(c) == "INTERNAL"]
    assert set(hidden) <= {"INTERNAL"}
