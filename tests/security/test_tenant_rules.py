"""Ordered tenant rules resolve from claims, groups and patterns (ARBORA-IDENTITY-R033.1)."""

from __future__ import annotations

import json

import pytest

from arbora.security.identity import normalize_identity
from arbora.security.tenant_rules import (
    DEFAULT_RULES,
    TenantRefused,
    TenantRule,
    parse_rules,
    resolve_tenant,
)

BASE = {"sub": "usr:ada"}


@pytest.mark.spec("ARBORA-IDENTITY-R033.1")
def test_claim_prefix_and_regex_rules_resolve_in_order_and_refuse_ambiguity() -> None:
    prefix = (TenantRule("group_prefix", "tenant:"),)
    assert resolve_tenant({"groups": ["ops", "tenant:acme"]}, prefix) == "acme"
    regex = (TenantRule("group_regex", r"^org-(\w+)-staff$"),)
    assert resolve_tenant({"groups": ["org-acme-staff"]}, regex) == "acme"
    pointer = (TenantRule("claim", "/https:~1~1idp.example~1ns/tenant"),)
    claims = {"https://idp.example/ns": {"tenant": "acme"}}
    assert resolve_tenant(claims, pointer) == "acme"
    ordered = (*prefix, TenantRule("claim", "tid"))
    assert resolve_tenant({"groups": ["tenant:acme"], "tid": "acme"}, ordered) == "acme"
    with pytest.raises(TenantRefused) as ambiguous:
        resolve_tenant({"groups": ["tenant:acme"], "tid": "other"}, ordered)
    assert ambiguous.value.code == "TENANT_AMBIGUOUS"
    with pytest.raises(TenantRefused) as none:
        resolve_tenant({"groups": ["ops"]}, prefix)
    assert none.value.code == "TENANT_UNRESOLVED"
    with pytest.raises(TenantRefused) as bad:
        resolve_tenant({"groups": ["tenant:a b"]}, prefix)
    assert bad.value.code == "TENANT_INVALID"
    with pytest.raises(TenantRefused) as long:
        resolve_tenant({"tid": "x" * 129}, DEFAULT_RULES)
    assert long.value.code == "TENANT_INVALID"


@pytest.mark.spec("ARBORA-IDENTITY-R033.1")
def test_bad_rule_configuration_is_refused_and_the_default_matches_the_fixed_keys() -> (
    None
):
    for text in (
        "not json",
        "[]",
        '[{"kind":"nope","value":"x"}]',
        '[{"kind":"group_regex","value":"("}]',
        '[{"kind":"group_regex","value":"no-group"}]',
        '[{"kind":"claim"}]',
        '[{"kind":"everyone","value":"acme"}]',
        '[{"kind":"claim","value":"tid","issuer":"https://idp.example"}]',
    ):
        with pytest.raises(TenantRefused) as refused:
            parse_rules(text)
        assert refused.value.code == "TENANT_RULE_INVALID", text
    assert parse_rules(None) == DEFAULT_RULES == parse_rules("  ")
    assert parse_rules(json.dumps([{"kind": "claim", "value": "tid"}])) == (
        TenantRule("claim", "tid"),
    )
    # With no configured list a missing tenant stays empty, as before.
    assert normalize_identity({**BASE}).tenant == ""
    assert normalize_identity({**BASE, "org_id": "acme"}).tenant == "acme"


@pytest.mark.spec("ARBORA-IDENTITY-R033.1")
def test_an_invalid_rule_list_refuses_at_the_identity_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.identity.deployment_settings import identity_deployment

    identity_deployment()
    monkeypatch.setenv("ARBORA_TENANT_RULES", '[{"kind":"nope","value":"x"}]')
    with pytest.raises(TenantRefused) as refused:
        identity_deployment()
    assert refused.value.code == "TENANT_RULE_INVALID"


# spec: ARBORA-IDENTITY-R056
@pytest.mark.spec("ARBORA-IDENTITY-R056")
def test_everybody_of_one_issuer_belongs_to_the_named_tenant() -> None:
    issuer = "https://idp.example/"
    rules = parse_rules(f'[{{"kind":"everyone","value":"acme","issuer":"{issuer}"}}]')
    assert resolve_tenant({"iss": issuer}, rules) == "acme"
    assert resolve_tenant({"iss": issuer, "tenant_id": "acme"}, rules) == "acme"
    # Another issuer, a lookalike and a token that states another tenant stay outside.
    for claims in (
        {"iss": "https://other.example/"},
        {"iss": issuer + "more"},
        {"iss": issuer, "tenant_id": "other"},
        {},
    ):
        with pytest.raises(TenantRefused):
            resolve_tenant(claims, rules)
