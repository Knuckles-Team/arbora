"""The declared clients converge through either registrar (ARBORA-IDENTITY-R031.3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.identity import client_contract as cc
from arbora.identity.client_registrar import SecretsRegistrationStore, build_registrar
from arbora.security.secrets import SecretsClient
from tests._support import FakeSecretsBackend
from tests.identity._registration_provider import INITIAL, RegistrationProvider
from tests.identity.test_client_contract import CONFIG, FakeRealm, factory


def _cycle(supervisor: cc.ClientContractSupervisor) -> cc.ReconcileResult:
    return cc.run_pass(
        supervisor.reconciler, supervisor.config, supervisor.admin_factory
    )


def _next_cycle(supervisor: cc.ClientContractSupervisor) -> cc.ReconcileResult:
    supervisor.reconciler.apply(cc.ContractEvent.INTERVAL_ELAPSED)
    return _cycle(supervisor)


def _assert_registered(provider: RegistrationProvider) -> dict[str, dict]:
    declared = cc.build_contract(CONFIG).clients
    registered = {c["client_name"]: c for c in provider.clients.values()}
    assert len(provider.clients) == len(declared)
    for spec in declared:
        held = registered[spec.name]
        assert sorted(held["redirect_uris"]) == sorted(spec.redirect_uris)
        assert set(held["scope"].split()) == set(spec.default_scopes)
    return registered


def _dynamic_factory(provider: RegistrationProvider, store: SecretsRegistrationStore):
    def build(config: cc.ContractConfig):
        return build_registrar(
            config,
            realm_admin=lambda: None,  # type: ignore[arg-type, return-value]
            resolve_secret=lambda ref: INITIAL,
            store=store,
            http_client=provider.client(),
        )

    return build


@pytest.mark.spec("ARBORA-IDENTITY-R031")
@pytest.mark.spec("ARBORA-IDENTITY-R031.3")
def test_declared_clients_converge_through_either_registrar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ARBORA_CLIENT_REGISTRAR", "dynamic_registration")
    monkeypatch.setenv("ARBORA_CLIENT_REGISTRATION_TOKEN_REF", "env://TOKEN")
    provider = RegistrationProvider()
    factory_ = _dynamic_factory(
        provider, SecretsRegistrationStore(SecretsClient(backend=FakeSecretsBackend()))
    )

    supervisor = cc.ClientContractSupervisor(CONFIG, admin_factory=factory_)
    supervisor.reconciler.apply(cc.ContractEvent.RECONCILE_START)
    first = _cycle(supervisor)
    assert first.ok and first.changed
    registered = _assert_registered(provider)
    writes = [call for call in provider.calls if call[0] != "GET"]
    second = _next_cycle(supervisor)
    assert second.ok and not second.changed
    assert [call for call in provider.calls if call[0] != "GET"] == writes

    monkeypatch.setenv("ARBORA_CLIENT_REGISTRAR", "realm_admin")
    realm = FakeRealm()
    admin = cc.ClientContractSupervisor(CONFIG, admin_factory=factory(realm))
    admin.reconciler.apply(cc.ContractEvent.RECONCILE_START)
    assert _cycle(admin).ok
    assert {c["name"] for c in realm.clients.values()} == set(registered)
