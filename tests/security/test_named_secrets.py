"""Who may name which secret (ARBORA-IDENTITY-R064)."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from arbora.a2a import peer_transport
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import a2a_peers
from arbora.security.named_secrets import (
    OPERATOR,
    SecretNotYours,
    may_name,
    of_person,
    of_tenant,
    read_named,
)
from arbora.security.person_secrets import PersonSecrets
from tests.a2a.test_peer_registry_served import _call, _context, _params

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R064")

ACME = of_tenant("acme")
OURS = "openbao://kv/tenants/acme/hub#TOKEN"
NOT_OURS = (
    "env://VAULT_TOKEN",
    "env:VAULT_TOKEN",
    "openbao://kv/apps/arbora#KEY",
    "openbao://kv/tenants/other/hub#TOKEN",
    "openbao://kv/tenants/acme-two/hub#TOKEN",
    "openbao://kv/tenants/acme#TOKEN",
    "openbao://kv/tenants/acme/#TOKEN",
    "openbao://tenants/acme/hub#TOKEN",
    "openbao://kv/x/tenants/acme/hub#TOKEN",
    "openbao://kv/tenants/acme/../other/hub#TOKEN",
    "openbao://kv/tenants/acme/./hub#TOKEN",
    "openbao://kv/tenants/acme//hub#TOKEN",
    "openbao://kv/tenants/acme/%2e%2e/other#TOKEN",
    "OPENBAO://kv/tenants/acme/hub#TOKEN",
    "file:///etc/arbora/tenants/acme/hub",
    "kv/tenants/acme/hub",
    "",
)


@pytest.mark.parametrize("reference", NOT_OURS)
def test_a_tenant_names_only_its_own_secrets(reference: str) -> None:
    assert may_name(OURS, ACME) and may_name(OURS.replace("//", ""), ACME)
    assert not may_name(reference, ACME)
    with pytest.raises(SecretNotYours) as refused:
        read_named(reference, ACME, lambda _own: pytest.fail("it was read"))
    assert reference not in str(refused.value) or not reference


@pytest.mark.parametrize(
    "tenant", ["", ".", "..", "a/b", "acme/../other", "a b", "a%2f"]
)
def test_a_tenant_without_a_plain_name_names_nothing(tenant: str) -> None:
    assert not may_name(f"openbao://kv/tenants/{tenant}/hub#TOKEN", of_tenant(tenant))


def test_the_operator_names_anything_and_a_person_only_what_they_gave() -> None:
    assert all(may_name(reference, OPERATOR) for reference in NOT_OURS)
    kept: dict[str, str] = {}

    class Place:
        get = staticmethod(kept.get)
        set = staticmethod(kept.__setitem__)
        delete = staticmethod(lambda key: kept.pop(key, None) is not None)

    store = PersonSecrets(Place)
    handle = store.keep("ann", {"token": "t"})
    assert store.read("ann", handle) == {"token": "t"}
    for owner, asked in (("bob", handle), ("", handle), ("ann", OURS)):
        with pytest.raises(SecretNotYours):
            store.read(owner, asked)
        with pytest.raises(SecretNotYours):
            store.drop(owner, asked)
    assert not may_name(handle, ACME) and may_name(handle, of_person("ann"))
    store.drop("ann", handle)
    assert store.read("ann", handle) == {} == kept


def test_without_a_vault_the_file_belongs_to_arbora_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SECRETS_VAULT_URL", raising=False)
    monkeypatch.setattr("arbora.core.settings.data_dir", lambda: tmp_path)
    store = PersonSecrets()
    handle = store.keep("ann", {"token": "t"})
    [path] = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert PersonSecrets().read("ann", handle) == {"token": "t"}
    store.drop("ann", handle)
    assert not path.exists() and store.read("ann", handle) == {}


# -- the peers of a tenant ---------------------------------------------------------


@pytest.mark.parametrize(
    "reference", ["env:VAULT_TOKEN", "vault:apps/x#K", "openbao:kv/tenants/other/x#K"]
)
def test_a_registered_peer_gets_no_secret_of_the_installation(
    reference: str, tmp_path: Path
) -> None:
    registry = a2a_peers.PeerRegistry(lambda: tmp_path / "a2a_peers.yml")
    with pytest.raises(OperationRefused) as refused:
        _call(
            a2a_peers.handle_peer_register,
            _context(registry),
            _params(credential_ref=reference),
        )
    assert refused.value.code == "SECRET_REFERENCE_REFUSED"
    assert registry.list("tenant-a") == []


def test_a_peer_is_judged_again_when_its_credential_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A record from before the rule sends nothing; the operator's own record does."""
    monkeypatch.setenv("A_PEER_TOKEN", "v")
    peer = {"tenant": "acme", "credential_ref": "env:A_PEER_TOKEN"}
    author = peer_transport._author
    assert (
        peer_transport.runtime_credential(peer["credential_ref"], author(peer)) == "v"
    )
    stored = {**peer, "revisions": [{"caller": "person:a"}]}
    transport = peer_transport.A2APeerTransport()
    with pytest.raises(peer_transport.FederationRefused) as refused:
        transport._client(stored)
    assert "PEER_CREDENTIAL_UNAVAILABLE" in str(refused.value.code)


# -- every reader of a reference -----------------------------------------------------

#: What turns a reference into a value: two functions of the SDK and one of arbora.
RESOLVERS = {
    "default_credential_resolver",
    "resolve_ref",
    "resolve_runtime_secret_reference",
    "resolve_secret_reference",
}
ROOT = Path(__file__).parents[2] / "arbora"


def _names(tree: ast.AST) -> set[tuple[int, int, str]]:
    """Where a resolver is used in ``tree``; an import or a definition is no use."""
    found = set()
    for node in ast.walk(tree):
        name = getattr(node, "id", None) or getattr(node, "attr", None)
        if name in RESOLVERS:
            found.add((node.lineno, node.col_offset, str(name)))  # type: ignore[attr-defined]
    return found


def _judged(tree: ast.AST) -> set[tuple[int, int, str]]:
    """The uses inside a call that hands them to ``read_named``."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            named = [getattr(part, "id", "") for part in (node.func, *node.args)]
            if "read_named" in named:
                found |= _names(node)
    return found


def test_the_walk_finds_a_reader_that_goes_past_the_rule() -> None:
    past = ast.parse("a = client.resolve_ref(x)\nb = resolve_secret_reference")
    held = ast.parse("a = read_named(x, OPERATOR, client.resolve_ref)")
    assert len(_names(past) - _judged(past)) == 2
    assert _names(held) == _judged(held) != set()


def test_every_reader_of_a_reference_says_who_named_it() -> None:
    readers, past = 0, []
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        uses = _names(tree)
        readers += len(uses)
        past += [
            f"{path.relative_to(ROOT)}:{line} {name}"
            for line, _, name in uses - _judged(tree)
        ]
    assert readers > 25 and past == []


def test_only_the_configuration_speaks_as_the_operator() -> None:
    """The modules that take a reference from a call never pass it as the operator's."""
    for name in (
        "a2a/push.py",
        "messaging/memory_webhooks.py",
        "messaging/memory_subscriptions.py",
        "api/ops/a2a_peers.py",
    ):
        assert "OPERATOR" not in (ROOT / name).read_text(encoding="utf-8"), name
