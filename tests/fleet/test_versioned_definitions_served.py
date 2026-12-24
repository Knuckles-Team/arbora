"""Versioned definitions are admitted by the onboarding pass before the import.

ARBORA-FLEET-R002.5, R002.7 and R002.8. The captured pack, the onboarding pass
and the definition generation are real; the engine is a structural double that
answers ``Decide`` for ``skill_upgrade`` and records the receipt write.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.api.domain.fleet.engine_admission import EngineAdmission
from arbora.fleet.catalog_graph import to_ntriples
from arbora.fleet.declarations import Declarations
from arbora.fleet.definition_admission import DefinitionAdmission, admission_triples
from arbora.fleet.onboarding import FleetOnboarding
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.onboarding_steps import OnboardingStepRefused
from arbora.fleet.pack_projection import Projection
from tests.fleet.test_skill_upgrade_served import UpgradeEngine

ENDPOINT = FleetEndpoint("crm-mcp", "http://crm-mcp.example/mcp")


def _pack(version: str, properties: dict[str, Any]) -> Any:
    text = f"Look a record up.\n\nVersion: {version}\n"
    return _described_pack(text, properties)


def _described_pack(description: str, properties: dict[str, Any]) -> Any:
    import hashlib

    from medulla.generated.connector_pack import PackEntryKind, PackSection

    document = {
        "name": "lookup",
        "description": description,
        "input_schema": {"type": "object", "properties": properties},
    }
    body_bytes = json.dumps(document).encode()

    entry = SimpleNamespace(
        kind=PackEntryKind.TOOL,
        name="lookup",
        uri="tool://lookup",
        media_type="application/json",
        body=PackSection(
            length=len(body_bytes),
            offset=0,
            sha256=hashlib.sha256(body_bytes).hexdigest(),
        ),
    )
    archive = SimpleNamespace(server=None, entries=[entry], data=body_bytes)
    return SimpleNamespace(archive=archive)


class _Onboarding(FleetOnboarding):
    """The real ``onboard`` with the engine-bound steps outside admission stubbed."""

    async def pack_unchanged(self, endpoint: Any, pack: Any) -> bool:
        return False

    def register_contracts(self, endpoint: Any, pack: Any) -> tuple[()]:
        return ()

    async def approve_contracts(self, *a: Any, **k: Any) -> None:
        return None

    async def renew(self, *a: Any, **k: Any) -> tuple[()]:
        return ()

    def decide_imports(self, connectors: Any) -> None:
        return None

    async def published_components(self) -> dict[str, Any]:
        return {}

    def catalog_ledger(self) -> Any:
        return AsyncMock()

    def catalog_of(self, item: Any) -> Any:
        self.receipts = admission_triples("tenant-a", item.name, item.receipts)
        self.events.append("receipt")
        return item

    async def write_catalogs(self, writes: Any) -> dict[str, Exception]:
        return {}

    def _record_contract(self, connector: str, pack: Any) -> None:
        return None

    def _check_contract(self, connector: str, pack: Any) -> None:
        return None

    async def projection_state(self, connector: str) -> Projection:
        return Projection()

    async def _check_projection(self, connector: str, found: Any) -> None:
        return None

    events: list[str]
    receipts: list[Any]

    async def _import_pack(self, endpoint: Any, pack: Any, *_shared: Any) -> None:
        self.events.append("import")


class _Stack:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.events: list[str] = []
        self.pack = _pack("1.0.0", {"q": {"type": "string"}})
        self.engine = UpgradeEngine()

        async def capture(endpoint: Any, *, auth: Any) -> Any:
            return self.pack

        self.admission = DefinitionAdmission(
            EngineAdmission(self.engine.send, lambda _t: {})
        )
        self.onboarding = _Onboarding(
            engine=SimpleNamespace(
                graph_compute=SimpleNamespace(
                    for_graph=lambda graph: SimpleNamespace(async_client=object())
                )
            ),
            session=SimpleNamespace(
                graph="g",
                tenant="tenant-a",
                engine_verified_context=lambda: {"tenant": "tenant-a"},
            ),
            declarations=Declarations(),
            action_policies=ActionPolicies(),
            capture=capture,
            definition_admission=self.admission,
        )
        # FleetOnboarding is a frozen slots dataclass; its generated __setattr__ is
        # not callable on a subclass instance before Python 3.14, so bind the
        # subclass's own attribute directly.
        object.__setattr__(self.onboarding, "events", self.events)

    async def run(self) -> bool:
        return await self.onboarding.onboard(ENDPOINT, auth=None)


@pytest.mark.spec("ARBORA-FLEET-R002.5")
async def test_onboard_calls_admission_before_import(monkeypatch) -> None:
    stack = _Stack(monkeypatch)
    assert await stack.run() is True
    assert stack.events == ["import", "receipt"]  # admitted first, then imported

    stack.pack = _pack("2.0.0", {})  # a breaking major without a migration
    stack.events.clear()
    with pytest.raises(OnboardingStepRefused) as refused:
        await stack.run()
    assert refused.value.step == "DefinitionAdmission"
    assert refused.value.code == "SCHEMA_INCOMPATIBLE"
    assert stack.events == []  # no import ran on refusal
    assert stack.admission.generation.number == 1  # the prior generation stays


@pytest.mark.spec("ARBORA-FLEET-R002.7")
async def test_receipt_names_consumed_definition(monkeypatch) -> None:
    stack = _Stack(monkeypatch)
    await stack.run()
    stack.pack = _pack("1.1.0", {"q": {"type": "string"}, "r": {"type": "string"}})
    await stack.run()
    ntriples = to_ntriples(stack.onboarding.receipts)
    assert '"tenant-a"' in ntriples
    assert '"1.0.0"' in ntriples and '"1.1.0"' in ntriples  # old and new versions
    assert "DefinitionAdmissionReceipt" in ntriples
    assert '"dec-1"' in ntriples  # the engine decision id
    assert "inputSchema" not in ntriples and "properties" not in ntriples  # no body
    definitions = stack.admission.generation.definitions
    assert definitions is not None
    receipt = definitions["tool:crm-mcp/lookup"]
    assert receipt.version == "1.1.0"


@pytest.mark.spec("ARBORA-FLEET-R002.8")
async def test_catalog_reload_admits_compatible_update(monkeypatch) -> None:
    stack = _Stack(monkeypatch)
    await stack.run()
    stack.pack = _pack("1.0.1", {"q": {"type": "string"}, "x": {"type": "string"}})
    assert await stack.run() is True
    assert stack.admission.generation.number == 2


@pytest.mark.spec("ARBORA-FLEET-R002.8")
async def test_breaking_forged_stale_refuse(monkeypatch) -> None:
    stack = _Stack(monkeypatch)
    await stack.run()
    # Breaking: a major bump that drops a field, no migration declared.
    stack.pack = _pack("2.0.0", {})
    with pytest.raises(OnboardingStepRefused) as breaking:
        await stack.run()
    assert breaking.value.code == "SCHEMA_INCOMPATIBLE"
    # Forged: the same version with a changed body is a conflict.
    stack.pack = _pack("1.0.0", {"forged": {"type": "string"}})
    with pytest.raises(OnboardingStepRefused) as forged:
        await stack.run()
    assert forged.value.code == "DEFINITION_VERSION_CONFLICT"
    # Stale: an older version never replaces the admitted one.
    stack.pack = _pack("0.9.0", {"q": {"type": "string"}})
    with pytest.raises(OnboardingStepRefused) as stale:
        await stack.run()
    assert stale.value.code == "DEFINITION_VERSION_CONFLICT"
    assert stack.admission.generation.number == 1 and stack.events == [
        "import",
        "receipt",
    ]


def _release(stack: _Stack, version: str) -> None:
    async def admitted(self: Any, endpoint: Any, *, auth: Any) -> dict[str, Any]:
        return {"version": version, "verified": True}

    stack.monkeypatch.setattr(FleetOnboarding, "_admit_release", admitted)


@pytest.mark.spec("ARBORA-FLEET-R002.10")
async def test_a_new_release_asks_only_about_changed_entries(monkeypatch) -> None:
    stack = _Stack(monkeypatch)
    q, r = {"q": {"type": "string"}}, {"r": {"type": "string"}}
    asked: list[str] = []
    decide = DefinitionAdmission._decide

    async def counted(self: Any, tenant: str, prior: Any, candidate: Any) -> Any:
        asked.append(candidate.version)
        return await decide(self, tenant, prior, candidate)

    monkeypatch.setattr(DefinitionAdmission, "_decide", counted)
    stack.pack = _described_pack("Look a record up.", q)
    for version in ("1.4.0", "2.0.0", "1.4.0"):  # an upgrade and a rollback
        _release(stack, version)
        assert await stack.run() is True
    assert asked == []  # the content never changed
    stack.pack = _described_pack("Look a record up.", {**q, **r})
    _release(stack, "2.1.0")
    assert await stack.run() is True
    assert asked == ["2.1.0"]
    stack.pack = _described_pack(
        "Look a record up.", {}
    )  # drops both fields: the engine calls it breaking
    _release(stack, "2.2.0")
    with pytest.raises(OnboardingStepRefused) as refused:
        await stack.run()
    assert refused.value.code == "SCHEMA_INCOMPATIBLE"
