"""What the engine refused is not sent to it again (ARBORA-FLEET-R041.17.10)."""

from __future__ import annotations

import contextlib
import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.fleet import kept_refusals
from arbora.fleet.catalog_write import CatalogWrite
from arbora.fleet.kept_refusals import KeptRefusals, kept_form
from arbora.fleet.onboarding import FleetOnboarding, onboard_fleet
from arbora.fleet.onboarding_steps import (
    CATALOG_STEP,
    IMPORT_STEP,
    OnboardingStepRefused,
    onboarding_step,
)
from arbora.security.session import use_session
from arbora.semantic_provisioning import ConnectorPackRejected
from tests.fleet.test_fleet_onboarding import (
    ALPHA,
    BETA,
    _RecordingSink,
    _Registry,
    _run_in_session,
    _session,
    eg,
)
from tests.fleet.test_fleet_onboarding import _onboarding as onboarding_of

__all__ = ["eg"]

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.17.10")

SEED = "ConnectorPack import of 'c' was rejected: SEED_INVALID:seed://catalog:no"


def _rejected(detail: str) -> ConnectorPackRejected:
    """The rejection with the codes that the engine gave beside the text."""
    codes = ("SEED_INVALID", "UNRESOLVED_REFERENCE", "CLASS_IN_USE")
    return ConnectorPackRejected(detail, filter(detail.__contains__, codes))


class _Engine:
    """The three engine methods behind the record."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.record: bytes | None = None
        self.version = "3.3.6"
        self.writes = 0
        self.down = False
        monkeypatch.setattr(
            kept_refusals, "bind_session_graph", lambda _graph: contextlib.nullcontext()
        )
        cluster, storage = "medulla.generated.cluster", "medulla.generated.storage"
        monkeypatch.setattr(f"{cluster}.send_engine_capabilities", self.identity)
        monkeypatch.setattr(f"{cluster}.decode_engine_capabilities", lambda seen: seen)
        monkeypatch.setattr(f"{storage}.send_kv_get", self.get)
        monkeypatch.setattr(f"{storage}.decode_kv_get", lambda seen: seen)
        monkeypatch.setattr(f"{storage}.send_kv_put", self.put)

    async def identity(self, *_request: Any) -> Any:
        if self.down:
            raise EngineResponseError("UNAVAILABLE")
        return SimpleNamespace(model_dump_json=lambda: self.version)

    async def get(self, *_request: Any) -> Any:
        return self.record and SimpleNamespace(value=self.record)

    async def put(self, _client: Any, params: dict[str, Any], _graph: str) -> None:
        self.writes += 1
        self.record = params["value"]


def _said(refusal: Any) -> str:
    return str(refusal.detail)


async def _started(engine: _Engine) -> KeptRefusals:
    """The refusals as a new process reads them."""
    refusals = KeptRefusals()
    await refusals.load(lambda: (engine, "g"))
    return refusals


@pytest.mark.parametrize(
    ("step", "code", "detail", "kept", "of_the_fleet"),
    [
        (IMPORT_STEP, "", SEED, True, False),
        (
            IMPORT_STEP,
            "",
            f"{SEED}; UNRESOLVED_REFERENCE:x:y",
            True,
            True,
        ),
        (
            IMPORT_STEP,
            "",
            f"{SEED}; CLASS_IN_USE:x:y",
            False,
            False,
        ),
        (IMPORT_STEP, "", "ONTOLOGY_INCONSISTENT:x:y", True, False),
        (IMPORT_STEP, "", "no list of parts", False, False),
        (IMPORT_STEP, "WRITE_CONFLICT", "another writer", False, False),
        (IMPORT_STEP, "ACCESS_DENIED", "no right", False, False),
        (CATALOG_STEP, "SHACL_VIOLATION", "<urn:x> has no owner", True, True),
        (CATALOG_STEP, "UNAVAILABLE", "", False, False),
    ],
)
def test_only_a_refusal_that_lasts_is_kept(
    step: str, code: str, detail: str, kept: bool, of_the_fleet: bool
) -> None:
    refusal = EngineResponseError(code, detail) if code else _rejected(detail)
    form = kept_form(lambda: "content", step, refusal)
    assert (form is not None) is kept
    assert getattr(form, "of_the_fleet", False) is of_the_fleet


def test_a_violation_beyond_the_cut_off_text_counts_too() -> None:
    long = f"{SEED}{'o' * 500}; CLASS_IN_USE:x:y"
    with pytest.raises(OnboardingStepRefused) as refused, onboarding_step(IMPORT_STEP):
        raise _rejected(long)
    assert "CLASS_IN_USE" not in refused.value.detail
    assert kept_form(lambda: "content", IMPORT_STEP, refused.value) is None


async def test_the_record_counts_for_the_same_content_and_the_same_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _Engine(monkeypatch)
    first = await _started(engine)
    first.note(IMPORT_STEP, "c", lambda: "one", _rejected(SEED))
    await first.save(lambda: (engine, "g"))
    second = await _started(engine)
    assert _said(second.of(IMPORT_STEP, "c", lambda: "one")) == SEED
    assert second.of(IMPORT_STEP, "c", lambda: "two") is None
    assert second.of(IMPORT_STEP, "d", lambda: "one") is None
    await second.save(lambda: (engine, "g"))
    assert engine.writes == 1  # a start with nothing new writes nothing
    engine.version = "3.3.7"
    assert (await _started(engine)).of(IMPORT_STEP, "c", lambda: "one") is None


async def test_an_imported_pack_lifts_what_waited_for_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refusals = await _started(_Engine(monkeypatch))
    no_class = EngineResponseError("SHACL_VIOLATION", "no class")
    refusals.note(CATALOG_STEP, "a", lambda: "x", no_class)
    refusals.note(IMPORT_STEP, "b", lambda: "y", _rejected(SEED))
    refusals.note(CATALOG_STEP, "c", lambda: "z", None)
    assert _said(refusals.of(CATALOG_STEP, "a", lambda: "x")) == "no class"
    refusals.note(IMPORT_STEP, "c", lambda: "z", None)
    assert refusals.of(CATALOG_STEP, "a", lambda: "x") is None
    assert _said(refusals.of(IMPORT_STEP, "b", lambda: "y")) == SEED


@pytest.mark.parametrize(
    "record",
    [b"no json", b"[]", b'{"engine": "%s", "refusals": {"a": {"x": 1}}}', None],
)
async def test_a_damaged_record_or_an_engine_that_is_down_keeps_nothing_out(
    record: bytes | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _Engine(monkeypatch)
    engine.down = record is None
    identity = "" if engine.down else await kept_refusals._engine_identity(engine, "g")
    engine.record = record and record.replace(b"%s", identity.encode())
    refusals = await _started(engine)
    assert refusals.of(IMPORT_STEP, "a", lambda: "x") is None


def test_a_refused_pack_is_sent_once_and_again_when_something_changed(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each pass is a new process; ``alpha-mcp`` is refused and ``beta-mcp`` is not."""
    engine = _Engine(monkeypatch)
    sent: list[str] = []

    async def import_pack(_sink: Any, pack: Any, **_options: Any) -> Any:
        sent.append(pack.connector)
        if pack.connector == ALPHA.name:
            raise _rejected(SEED)
        return SimpleNamespace(result="imported")

    monkeypatch.setattr(_RecordingSink, "import_pack", import_pack)

    def start(**options: Any) -> dict[str, str]:
        sent.clear()
        onboarding = dataclasses.replace(onboarding_of(eg), **options)
        return _run_in_session(onboard_fleet(onboarding, (ALPHA, BETA))).failed

    first = start()
    assert sent == [ALPHA.name, BETA.name] and "SEED_INVALID" in first[ALPHA.name]
    assert start() == first  # the same refusal by name, and nothing is sent
    assert (sent, engine.writes) == ([BETA.name], 1)
    assert start(allow_mass_withdrawal=frozenset({ALPHA.name})) == first
    assert ALPHA.name in sent
    engine.version = "3.3.7"
    assert start() == first and ALPHA.name in sent


async def test_a_refused_catalog_is_not_written_again(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _Engine(monkeypatch)
    asked: list[str] = []

    async def refuse(writes: list[CatalogWrite]) -> dict[str, Exception]:
        asked.extend(write.connector for write in writes)
        broken = EngineResponseError("SHACL_VIOLATION", "a rule")
        return {w.connector: broken for w in writes if w.connector == "a"}

    writes = [CatalogWrite(name, []) for name in ("a", "b")]
    for expected in (["a", "b"], ["b"]):
        onboarding = onboarding_of(eg)
        onboarding.surfaces.update(a={}, b={})
        monkeypatch.setattr(
            FleetOnboarding,
            "catalog_ledger",
            lambda _self: SimpleNamespace(write=refuse),
        )
        asked.clear()
        with use_session(_session()):
            await onboarding.refusals.load(lambda: (engine, "g"))
            failed = await onboarding.write_catalogs(writes)
            await onboarding.keep_refusals()
        assert asked == expected and list(failed) == ["a"]
        assert "SHACL_VIOLATION" in onboarding.surfaces["a"]["catalog_error"]
    assert engine.writes == 1
