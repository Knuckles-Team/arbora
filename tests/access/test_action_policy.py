"""Action policy, approval decisions and the moved-capability refusal."""

from __future__ import annotations

import pytest

from arbora.access import action_policy as ap


@pytest.fixture(autouse=True)
def _fresh_policy(monkeypatch):
    monkeypatch.delenv("ACTION_POLICY_PATH", raising=False)
    monkeypatch.delenv("ACTION_IRREVERSIBILITY_AVERSION", raising=False)
    yield


def _request(kind: str, target: str = "svc", actor: str = ""):
    return ap.ActionRequest(kind=kind, target=target, source="test", actor_id=actor)


@pytest.mark.parametrize(
    ("kind", "tier"),
    [
        ("diagnose", ap.TIER_AUTO),
        ("observe", ap.TIER_AUTO),
        ("restart_service", ap.TIER_APPROVAL),
        ("an_unknown_kind", ap.TIER_APPROVAL),
    ],
)
def test_embedded_default_policy_tiers(kind: str, tier: str) -> None:
    assert ap.ActionPolicies().for_engine().classify(_request(kind)) == tier


def test_policy_file_rule_wins(tmp_path, monkeypatch) -> None:
    policy = tmp_path / "policy.yml"
    policy.write_text(
        "version: 1\ndefaults: {tier: approval_required}\n"
        "rules:\n  - {kind: restart_service, target: '*', tier: forbidden}\n"
    )
    monkeypatch.setenv("ACTION_POLICY_PATH", str(policy))
    assert ap.ActionPolicies().for_engine().classify(_request("restart_service")) == (
        ap.TIER_FORBIDDEN
    )


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("delete_volume", True), ("rollback_release", True), ("diagnose", False)],
)
def test_irreversible_kinds(kind: str, expected: bool) -> None:
    assert ap.is_irreversible(kind) is expected


@pytest.mark.parametrize(
    ("window", "hour", "inside"),
    [(None, 3, True), ("02:00-04:00", 3, True), ("02:00-04:00", 5, False)],
)
def test_maintenance_window(window: str | None, hour: int, inside: bool) -> None:
    assert ap.in_maintenance_window(window, now=hour * 3600.0) is inside


def test_unbound_trust_ramp_never_widens_scope() -> None:
    policy = ap.ActionPolicies().for_engine()
    assert policy._graduates(_request("restart_service", actor="a")) is False


def test_notifier_receives_message_and_failure_is_contained() -> None:
    seen: list[str] = []
    ports = ap.ActionPolicyPorts(notifier=seen.append)
    ap.ActionPolicies(ports).for_engine()._notify("hello")
    assert seen == ["hello"]

    def broken(_message: str) -> None:
        raise RuntimeError("down")

    ap.ActionPolicies(ap.ActionPolicyPorts(notifier=broken)).for_engine()._notify(
        "still fine"
    )


def test_policy_cache_is_per_engine() -> None:
    engine = object()
    policies = ap.ActionPolicies()
    assert policies.for_engine(engine) is policies.for_engine(engine)
    assert policies.for_engine(engine) is not policies.for_engine(object())
