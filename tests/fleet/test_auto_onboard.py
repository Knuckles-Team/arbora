# ruff: noqa: F811
"""Every onboarding trigger reaches the one onboard function (ARBORA-FLEET-R041.3)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.fleet import onboarding as onboarding_module
from arbora.fleet import onboarding_pass
from arbora.fleet import onboarding_service as _onboarding_service
from arbora.fleet.onboarding import FleetOnboarding, OnboardingTrigger
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.onboarding_pass import onboard_fleet
from arbora.fleet.onboarding_service import FleetOnboardingService
from arbora.fleet.pack_projection import SCHEMA_TOO_LARGE, Projection
from tests.fleet.test_fleet_onboarding import (
    ALPHA,
    _Mux,
    _onboarding,
    _Registry,
    _run_in_session,
    eg,  # noqa: F401
)


@pytest.mark.spec("ARBORA-FLEET-R041.3")
def test_every_trigger_reaches_the_one_onboard_function(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``onboard_fleet``, ``run_pass`` and the handshake pass share one ``prepare``."""

    calls: list[tuple[str, str]] = []

    async def recording(
        _self: FleetOnboarding,
        endpoint: FleetEndpoint,
        *,
        auth: Any,
        trigger: OnboardingTrigger | None = None,
    ) -> None:
        calls.append((endpoint.name, trigger.reason if trigger else "default"))

    monkeypatch.setattr(FleetOnboarding, "prepare", recording)
    monkeypatch.setattr(
        _onboarding_service, "configured_fleet_endpoints", lambda **_kwargs: (ALPHA,)
    )

    async def drive() -> None:
        await onboard_fleet(_onboarding(eg), (ALPHA,))
        await FleetOnboardingService(
            onboarding=_onboarding(eg), multiplexer=_Mux({})
        ).run_pass()
        for reason in ("handshake", "list_changed"):
            await _onboarding(eg).handshake_pass(
                ALPHA,
                auth=None,
                trigger=OnboardingTrigger(ALPHA.name, reason, f"digest-{reason}"),
                server_version="1",
            )

    _run_in_session(drive())

    assert calls == [
        (ALPHA.name, "default"),
        (ALPHA.name, "default"),
        (ALPHA.name, "handshake"),
        (ALPHA.name, "list_changed"),
    ]


# --- R041.1 to R041.6, R041.19, R041.20: the onboarding record --------------

import types  # noqa: E402

from arbora.fleet.configured_fleet import ConfiguredView  # noqa: E402
from arbora.fleet.onboarding import (  # noqa: E402
    PackSurfaceCounts,
    ProjectionFailed,
)
from arbora.fleet.onboarding_pass import (  # noqa: E402
    OnboardingReport,
    _onboard_all,
)
from arbora.fleet.server_registry import ServerRegistration  # noqa: E402
from arbora.fleet.surfaces import pack_surface_report  # noqa: E402
from tests.fleet.test_connect_contract import (  # noqa: E402
    ENDPOINT,
    RecordingOnboarding,
    make_onboarding,
)


def _fake_report() -> OnboardingReport:
    return OnboardingReport()


def _counted_pack(release: bytes = b"m1", prompts: int = 1):
    import hashlib

    from medulla.connector_pack import PackAnnotations
    from medulla.generated.connector_pack import PackEntryKind, PackSection

    from tests.fleet.test_connect_contract import PackEntry, contract_pack

    def _section(body: bytes, offset: int) -> PackSection:
        return PackSection(
            length=len(body),
            offset=offset,
            sha256=hashlib.sha256(body).hexdigest(),
        )

    _annotations = PackAnnotations()

    pack = contract_pack(manifest=release)
    entries = list(pack.archive.entries)
    at = len(pack.archive.data)
    pack.archive.data += b"{}"  # what the tools and prompts below say
    kinds = [
        ("tool", "t1"),
        ("tool", "t2"),
        *[("prompt", f"p{i}") for i in range(prompts)],
    ]
    for kind, name in kinds:
        kind_enum = PackEntryKind.TOOL if kind == "tool" else PackEntryKind.PROMPT
        entries.append(
            PackEntry(
                kind=kind_enum,
                name=name,
                uri="",
                media_type="application/octet-stream",
                body=_section(b"{}", at),
                input_schema=None,
                output_schema=None,
                annotations=_annotations,
                references=[],
            )
        )
    pack.archive.entries = tuple(entries)
    return pack


@pytest.mark.spec("ARBORA-FLEET-R041.1")
def test_trigger_and_counts_round_trip() -> None:
    trigger = OnboardingTrigger("crm", "release_changed", "d1")
    assert (trigger.connector, trigger.reason, trigger.release_digest) == (
        "crm",
        "release_changed",
        "d1",
    )
    counts = PackSurfaceCounts.build(
        pack_surface_report(_counted_pack()),
        {
            "manifest_digest": "a" * 64,
            "ontology_digests": {"o": "b" * 64},
            "seed_digest": "",
        },
    )
    assert (counts.tools, counts.prompts, counts.contracts) == (2, 1, 2)
    assert counts.contract_state == "imported"
    with pytest.raises(AttributeError):
        counts.tools = 3  # type: ignore[misc]


@pytest.mark.spec("ARBORA-FLEET-R041.2")
@pytest.mark.asyncio
async def test_registration_and_release_start_one_pass_each(monkeypatch) -> None:
    packs = [_counted_pack(), _counted_pack(release=b"m2")]
    onboarding, imports = make_onboarding(packs, monkeypatch)
    first = await onboarding.onboard(
        ENDPOINT, auth=None, trigger=OnboardingTrigger("crm", "registered")
    )
    second = await onboarding.onboard(
        ENDPOINT, auth=None, trigger=OnboardingTrigger("crm", "release_changed", "d2")
    )
    assert first and second and len(imports) == 2
    assert onboarding.surfaces["crm"]["contract"]["changed"] == ["manifest"]

    renewed: list[str] = []

    class Unchanged(RecordingOnboarding):
        async def pack_unchanged(self, endpoint, pack):
            return True

        async def renew_stale_receipt(self, pack):
            return False

        async def renew(self, endpoints, *, now_ms=None, refused=None):
            renewed.extend(endpoints)
            return ()

    same, imports = make_onboarding([_counted_pack()], monkeypatch)
    quiet = Unchanged(
        **{
            f: getattr(same, f)
            for f in ("engine", "session", "declarations", "action_policies", "capture")
        }
    )
    assert await quiet.onboard(ENDPOINT, auth=None) is False
    assert renewed == ["crm"] and imports == []


@pytest.mark.spec("ARBORA-FLEET-R041.4")
@pytest.mark.asyncio
async def test_orphan_refusal_marks_contract_rejected_and_admits_no_tools(
    monkeypatch,
) -> None:
    from arbora.fleet.onboarding_steps import OnboardingStepRefused
    from arbora.semantic_provisioning import ConnectorPackRejected

    failure = ConnectorPackRejected("rejected", ("ONTOLOGY_INVALID",))
    onboarding, _ = make_onboarding([_counted_pack()], monkeypatch, error=failure)
    with pytest.raises(OnboardingStepRefused):
        await onboarding.onboard(ENDPOINT, auth=None)
    record = onboarding.surfaces["crm"]
    assert record["onboarding_state"] == "contract_rejected"
    assert record["cause"] == "ONTOLOGY_INVALID"
    assert record["counts"]["contract_state"] == "contract_rejected"
    assert "surface_gap" in record
    # another connector in the same pass is unaffected
    report = _fake_report()
    other = FleetEndpoint("other", "http://o/mcp")
    onboarding2, _ = make_onboarding([_counted_pack(), _counted_pack()], monkeypatch)
    monkeypatch.setattr(onboarding_pass, "_child_auth", lambda *_: None)
    await _onboard_all(onboarding2, [ENDPOINT, other], report)
    assert report.onboarded == ["crm", "other"] and report.failed == {}


@pytest.mark.spec("ARBORA-FLEET-R041.5")
@pytest.mark.asyncio
async def test_status_reports_counts_digests_receipt_and_reason(monkeypatch) -> None:
    result = types.SimpleNamespace(
        result="committed", pack_digest="sha256:" + "b" * 64, binding_revision=3
    )
    onboarding, _ = make_onboarding([_counted_pack()], monkeypatch, result=result)
    await onboarding.onboard(
        ENDPOINT, auth=None, trigger=OnboardingTrigger("crm", "list_changed", "d9")
    )
    record = onboarding.surfaces["crm"]
    assert record["counts"]["tools"] == 2 and record["counts"]["prompts"] == 1
    assert record["trigger"] == {"reason": "list_changed", "release_digest": "d9"}
    assert record["contract"]["manifest_digest"]
    assert record["contract"]["import_receipt"]["binding_revision"] == 3
    assert record["onboarding_state"] == "onboarded"


class ProjectionOnboarding(RecordingOnboarding):
    states: Any
    reprojects: list[str]

    async def projection_state(self, connector):
        return Projection(*self.states.pop(0))

    async def reproject(self, connector):
        self.reprojects.append(connector)


@pytest.mark.spec("ARBORA-FLEET-R041.19")
@pytest.mark.asyncio
async def test_commit_then_projection_failure_names_code_and_graph_and_reprojects_once(
    monkeypatch,
) -> None:
    base, _ = make_onboarding([_counted_pack()], monkeypatch)
    fields = {
        f: getattr(base, f)
        for f in ("engine", "session", "declarations", "action_policies", "capture")
    }
    onboarding = ProjectionOnboarding(**fields)
    ProjectionOnboarding.states = [
        ("failed", "PROJECTION_BUDGET"),
        ("failed", "PROJECTION_BUDGET"),
    ]
    ProjectionOnboarding.reprojects = []
    with pytest.raises(ProjectionFailed) as failed:
        await onboarding.onboard(ENDPOINT, auth=None)
    assert failed.value.code == "PROJECTION_BUDGET"
    record = onboarding.surfaces["crm"]
    assert record["onboarding_state"] == "imported_projection_failed"
    assert record["projection"] == {
        "connector": "crm",
        "code": "PROJECTION_BUDGET",
        "graph_name": "g",
    }
    assert ProjectionOnboarding.reprojects == ["crm"]
    # a retryable failure that the one reproject cures is a normal import
    ProjectionOnboarding.states = [("failed", "X"), ("applied", "")]
    ProjectionOnboarding.reprojects = []
    base, _ = make_onboarding([_counted_pack()], monkeypatch)
    healed = ProjectionOnboarding(**{f: getattr(base, f) for f in fields})
    await healed.onboard(ENDPOINT, auth=None)
    assert ProjectionOnboarding.reprojects == ["crm"]


@pytest.mark.spec("ARBORA-FLEET-R041.19")
@pytest.mark.asyncio
async def test_a_failed_projection_is_a_note_for_a_server_the_deployment_names(
    monkeypatch,
) -> None:
    base, _ = make_onboarding([_counted_pack()], monkeypatch)
    fields = ("engine", "session", "declarations", "action_policies", "capture")
    onboarding = ProjectionOnboarding(**{f: getattr(base, f) for f in fields})
    ProjectionOnboarding.states = [("failed", "PROJECTION_BUDGET")] * 2
    ProjectionOnboarding.reprojects = []
    crm = {"name": "crm", "transport": "streamable-http", "url": ENDPOINT.url}
    view = ConfiguredView({"crm": ServerRegistration.model_validate(crm)})
    view.replace(())  # the engine holds no record yet
    monkeypatch.setattr("arbora.fleet.server_registry._installed", view)
    assert await onboarding.onboard(ENDPOINT, auth=None)
    record = onboarding.surfaces["crm"]
    assert record["onboarding_state"] == "imported_projection_failed"
    assert record["projection"]["code"] == "PROJECTION_BUDGET"


@pytest.mark.spec("ARBORA-FLEET-R041.19")
@pytest.mark.parametrize("heals", [True, False])
async def test_an_unchanged_pack_that_nobody_can_find_is_projected_once_and_named(
    heals: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next start meets the same pack: it is not onboarded while it is dark."""
    base, imports = make_onboarding([_counted_pack()] * 2, monkeypatch)
    dark = ("failed", "PROJECTION_BUDGET")

    class Unchanged(ProjectionOnboarding):
        async def pack_unchanged(self, endpoint: Any, pack: Any) -> bool:
            self.projections[endpoint.name] = Projection(*dark)
            self.declarations.remember_deployed(
                endpoint.name, DeployedPack(3, "sha256:" + "b" * 64, {})
            )
            return True

        async def renew_stale_receipt(self, pack: Any) -> bool:
            return False

    fields = ("engine", "session", "declarations", "action_policies", "capture")
    onboarding = Unchanged(**{f: getattr(base, f) for f in fields})
    ProjectionOnboarding.states = [("applied", "") if heals else dark]
    ProjectionOnboarding.reprojects = []
    crm = {"name": "crm", "transport": "streamable-http", "url": ENDPOINT.url}
    view = ConfiguredView({"crm": ServerRegistration.model_validate(crm)})
    monkeypatch.setattr("arbora.fleet.server_registry._installed", view)
    assert await onboarding.onboard(ENDPOINT, auth=None) is False
    record = onboarding.surfaces["crm"]
    if heals:
        assert record["onboarding_state"] == "onboarded"
    else:
        # A later pass names it again and does not project it again.
        assert await onboarding.onboard(ENDPOINT, auth=None) is False
        record = onboarding.surfaces["crm"]
        assert record["onboarding_state"] == "imported_projection_failed"
        assert record["projection"]["code"] == "PROJECTION_BUDGET"
    assert ProjectionOnboarding.reprojects == ["crm"] and imports == []


@pytest.mark.spec("ARBORA-FLEET-R041.19")
@pytest.mark.parametrize("unchanged", [False, True])
@pytest.mark.parametrize("code", sorted(SCHEMA_TOO_LARGE))
async def test_a_schema_that_is_only_too_large_fails_no_server_and_names_the_gap(
    code: str, unchanged: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also a server added at run time goes on, and is not reported as onboarded."""
    base, imports = make_onboarding([_counted_pack()], monkeypatch)
    large = ("failed", code, "9 MiB, the limit is 8 MiB")

    class Large(ProjectionOnboarding):
        async def pack_unchanged(self, endpoint: Any, pack: Any) -> bool:
            self.projections[endpoint.name] = Projection(*large)
            return unchanged

        async def renew_stale_receipt(self, pack: Any) -> bool:
            return False

    fields = ("engine", "session", "declarations", "action_policies", "capture")
    onboarding = Large(**{f: getattr(base, f) for f in fields})
    ProjectionOnboarding.states = [large, large]
    ProjectionOnboarding.reprojects = []
    assert await onboarding.onboard(ENDPOINT, auth=None) is not unchanged
    record = onboarding.surfaces["crm"]
    assert record["onboarding_state"] == "imported_without_schema"
    assert record["projection"] == {
        "connector": "crm",
        "code": code,
        "graph_name": "g",
        "detail": large[2],
        "missing": ["source mappings", "typed queries"],
    }
    assert len(imports) == (0 if unchanged else 1)


@pytest.mark.spec("ARBORA-FLEET-R041.20")
@pytest.mark.asyncio
async def test_pass_longer_than_authority_lifetime_renews_between_imports(
    monkeypatch,
) -> None:
    class Authority:
        def __init__(self) -> None:
            self.renewals = 0
            self.near = False

        def near_expiry(self) -> bool:
            return self.near

        async def renew(self) -> None:
            self.renewals += 1
            self.near = False

    authority = Authority()
    base, imports = make_onboarding([_counted_pack(), _counted_pack()], monkeypatch)
    fields = {
        f: getattr(base, f)
        for f in ("engine", "session", "declarations", "action_policies", "capture")
    }
    onboarding = RecordingOnboarding(**fields, authority=authority)
    report = _fake_report()
    monkeypatch.setattr(onboarding_pass, "_child_auth", lambda *_: None)
    other = FleetEndpoint("other", "http://o/mcp")

    original = onboarding_module.FleetOnboarding.import_prepared
    monkeypatch.setattr("arbora.fleet.fleet_import.IMPORTS_AT_ONCE", 1)

    async def aging(self, item, decisions, components):
        await original(self, item, decisions, components)
        # The lifetime runs out during the first import.
        authority.near = authority.renewals == 0

    monkeypatch.setattr(RecordingOnboarding, "import_prepared", aging)
    await _onboard_all(onboarding, [ENDPOINT, other], report)
    assert authority.renewals == 1 and report.failed == {}
    assert len(imports) == 2


@pytest.mark.spec("ARBORA-FLEET-R041.20.1")
def test_onboard_fleet_wires_the_session_lease_as_the_renew_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one-shot pass renews its own process credential between imports."""

    import asyncio
    import time
    from contextlib import contextmanager
    from types import SimpleNamespace

    from arbora.deployment import production_ops
    from arbora.fleet import onboarding_capture
    from arbora.security.actor_context import CredentialLease, LeaseState
    from arbora.security.process_authority import LeaseRenewalAuthority

    now = time.time()
    lease = CredentialLease(int(now) + 200, issued_at=now - 200)
    session = SimpleNamespace(
        actor=SimpleNamespace(credential_lease=lease), graph="g", tenant="t"
    )
    bare = SimpleNamespace(
        actor=SimpleNamespace(credential_lease=None), graph="g", tenant="t"
    )
    renewed: list[Any] = []
    captured: list[FleetOnboarding] = []

    class Host:
        def __init__(self, held: Any) -> None:
            self.held = held

        @contextmanager
        def open(self):
            client = SimpleNamespace(async_client=None)
            compute = SimpleNamespace(for_graph=lambda _graph: client)
            yield self.held, SimpleNamespace(graph_compute=compute)

        def renewer(self, held: Any):
            return lambda: renewed.append(held)

        def action_policies(self, _session: Any, _engine: Any) -> Any:
            return SimpleNamespace()

    async def stub_pass(
        onboarding: FleetOnboarding, _endpoints: Any, **_kwargs: Any
    ) -> Any:
        captured.append(onboarding)
        return SimpleNamespace(failed={}, as_dict=lambda **_kw: {})

    monkeypatch.setattr(onboarding_pass, "onboard_fleet", stub_pass)
    monkeypatch.setattr(
        onboarding_capture, "configured_fleet_endpoints", lambda **_kwargs: ()
    )
    monkeypatch.setattr(onboarding_capture, "self_served_connectors", lambda: ())

    result = asyncio.run(production_ops._onboard_fleet("", Host(session)))
    assert result["ok"] is True
    hook = captured[0].authority
    assert isinstance(hook, LeaseRenewalAuthority)
    assert hook.session is session
    assert hook.near_expiry() is True
    assert hook.credential_lease.state is LeaseState.RENEW_DUE
    asyncio.run(hook.renew())
    assert renewed == [session]

    # A session holding no credential lease constructs without the hook.
    asyncio.run(production_ops._onboard_fleet("", Host(bare)))
    assert captured[1].authority is None
