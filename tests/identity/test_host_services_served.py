"""SCIM routes and the directory sync job are composed by the served host.

ARBORA-IDENTITY-R011.2.4 and ARBORA-IDENTITY-R010.2.3.2: landed means reachable, so the
tests compose the served invocation through the real composition function and reach SCIM
over the mounted API application and the sync job through the host's background services.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from starlette.testclient import TestClient

from arbora.access.action_policy import ActionPolicies
from arbora.core.settings import RuntimeConfig
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.identity.directory_sync import JOB_ID
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.host_services import (
    SCIM_CREDENTIALS_PATH,
    DirectorySyncService,
    EngineScimIdentity,
    ProvisioningPort,
    scim_ports_from_store,
)
from arbora.identity.ldap import DirectoryUser
from arbora.identity.scim import ScimUser
from arbora.mcp_server.served_invocation import (
    compose_served_invocation,
    refused_fleet_effect,
)
from arbora.run_origin import agent_run
from arbora.security import request_identity
from arbora.security.actor_context import ActorContext, ActorType
from arbora.security.key_cache import JwksCache
from tests.schema_pins import SchemaPins
from tests.test_served_operation_api import FakeClient, FakePool

USER = {
    "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
    "userName": "ada",
    "active": True,
}


class _Admin:
    """The engine administration port double: records every ``Identity`` request."""

    def __init__(self, existing: list[dict] | None = None) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.existing = existing or []
        self.rights: list[tuple[tuple[str, ...], tuple[str, ...]]] = []

    async def identity(self, client, claims, family, op, request=None, *, expect):
        self.calls.append((family, op, request))
        self.rights.append((tuple(claims["roles"]), tuple(claims["scopes"])))
        if (family, op) == ("user", "list"):
            return self.existing
        if (family, op) == ("user", "create"):
            return {"principal_id": "p-new"}
        return {}


def _member(name: str) -> dict[str, Any]:
    """Somebody who signed in through the provider before."""
    return {
        "username": name,
        "principal_id": f"p-{name}",
        "roles": [],
        "source": "jit:provider",
    }


class _Store:
    def __init__(self, value: str | None) -> None:
        self.value = value

    def get(self, name: str) -> str | None:
        assert name == SCIM_CREDENTIALS_PATH
        return self.value


class _Directory:
    def __init__(self) -> None:
        self.binds = 0

    def bind(self, config: Any) -> None:
        self.binds += 1

    def snapshot(self) -> list[DirectoryUser]:
        return [
            DirectoryUser("ann", ("cn=eng",)),
            DirectoryUser("eve", ("cn=eng",), disabled=True),
        ]


class _Clock:
    def now(self) -> float:
        return 0.0

    async def sleep(self, seconds: float) -> None:
        return None


def _compose(monkeypatch: pytest.MonkeyPatch, admin: _Admin, **changes: Any) -> Any:
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:fixture")
    actor = ActorContext(
        actor_id="person:one",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=PROCESS_IDENTITY_ROLES,
        credential_expires_at=int(time.time()) + 3600,
    )
    process = request_identity.mint_graph_session(actor, RuntimeConfig())
    return compose_served_invocation(
        config=RuntimeConfig(),
        keys=JwksCache(RuntimeConfig()),
        pool=FakePool(FakeClient()),
        graph=process.graph,
        process_session=lambda: process,
        action_policies=ActionPolicies(),
        bindings={"identity_admin": admin, "task_plan_schema_pins": SchemaPins()},
        fleet_effect=refused_fleet_effect,
        **changes,
    )


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.4")
def test_served_api_mounts_scim_over_the_service_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = _Admin()
    store = _Store(json.dumps({"okta": "tok-okta"}))
    invocation = _compose(monkeypatch, admin, scim_store=store)
    client = TestClient(invocation.http_application())
    auth = {"Authorization": "Bearer tok-okta"}
    created = client.post("/scim/v2/okta/Users", json=USER, headers=auth)
    assert created.status_code == 201 and created.json() == {"id": "p-new"}
    # One right for one call, and never those of the process (ARBORA-IDENTITY-R060).
    assert set(admin.rights) == {((), ("identity:admin",))}
    off = {**USER, "active": False}
    assert (
        client.patch("/scim/v2/okta/Users/p-new", json=off, headers=auth).status_code
        == 200
    )
    assert client.delete("/scim/v2/okta/Users/p-new", headers=auth).status_code == 204
    assert ("user", "create", {"username": "ada", "roles": [], "kind": "human"}) in (
        admin.calls
    )
    assert admin.calls.count(("session", "revoke_all", {"id": "p-new"})) == 2
    assert (
        client.post("/scim/v2/other/Users", json=USER, headers=auth).status_code == 403
    )
    assert client.post("/scim/v2/okta/Users", json=USER).status_code == 401


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.4")
def test_no_delivered_credential_mounts_no_scim_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invocation = _compose(monkeypatch, _Admin(), scim_store=_Store(None))
    assert invocation.scim_ports is None
    client = TestClient(invocation.http_application())
    assert client.post("/scim/v2/okta/Users", json=USER).status_code == 404
    assert scim_ports_from_store(_Store("not json"), object(), "idp") is None
    assert scim_ports_from_store(_Store("{}"), object(), "idp") is None


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.2")
def test_host_schedules_the_directory_sync_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_LDAP_HOST", "ldap.test")
    monkeypatch.setenv("ARBORA_LDAP_BIND_DN", "cn=svc")
    monkeypatch.setenv("ARBORA_LDAP_GROUP_ROLES", json.dumps({"cn=eng": ["engineer"]}))
    monkeypatch.setenv("ARBORA_LDAP_MAX_DEPROVISION_FRACTION", "0.6")
    monkeypatch.setenv("ARBORA_LDAP_SAME_NAMES_AS_PROVIDER", "true")
    monkeypatch.setenv("ARBORA_CURATOR_TICK_S", "0")
    admin = _Admin(existing=[_member("ann"), _member("eve")])
    directory = _Directory()
    invocation = _compose(
        monkeypatch,
        admin,
        scim_store=_Store(None),
        directory_factory=lambda: directory,
        scheduler_clock=_Clock(),
    )
    jobs = [
        s for s in invocation.background_services if isinstance(s, DirectorySyncService)
    ]
    assert [job.job_id for job in jobs] == [JOB_ID]

    async def scenario() -> None:
        assert await jobs[0].tick() is True
        assert directory.binds == 1
        runs = {"n": 0}

        def should_stop() -> bool:
            runs["n"] += 1
            return runs["n"] > 1

        await jobs[0].run(should_stop)

    asyncio.run(scenario())
    kinds = [(family, op) for family, op, _ in admin.calls]
    assert ("user", "create") not in kinds
    assert ("access", "change_user_role") in kinds and ("user", "set_status") in kinds
    assert ("session", "revoke_all") in kinds
    assert directory.binds == 2


@pytest.mark.spec("ARBORA-IDENTITY-R010.2.3.2")
def test_no_ldap_settings_schedule_no_job(monkeypatch: pytest.MonkeyPatch) -> None:
    invocation = _compose(monkeypatch, _Admin(), scim_store=_Store(None))
    assert not [
        s for s in invocation.background_services if isinstance(s, DirectorySyncService)
    ]


class _Engine:
    """The engine's answers to SCIM; ``linked`` is whom the provider's subject leads to."""

    def __init__(self, linked: str = "") -> None:
        self.calls: list[str] = []
        self.answers = {"resolve_link": {"principal_id": linked}}

    async def identity(self, _client, claims, family, op, request=None, *, expect):
        assert claims["scopes"] == ["identity:admin"] and claims["roles"] == []
        self.calls.append(f"{family}.{op}")
        answer = self.answers.get(op, {"principal_id": "usr:new"})
        if not answer["principal_id"]:
            raise IdentityRefused("IDENTITY_NOT_FOUND")
        return answer


def _provisioning(engine: _Engine, seen: list[Any]) -> ProvisioningPort:
    async def connect() -> object:
        return object()

    held = {"principal": "proc", "roles": ["kg:read"], "scopes": ["kg:read"]}
    return ProvisioningPort(engine, connect, lambda: held, emit=seen.append)


@pytest.mark.spec("ARBORA-IDENTITY-R060")
async def test_provisioning_makes_only_its_calls_and_writes_each_down() -> None:
    engine = _Engine()
    seen: list[Any] = []
    port = _provisioning(engine, seen)
    for family, op in (("access", "upsert_role"), ("token", "issue_admin_reset")):
        with pytest.raises(PermissionError):
            await port.identity(None, {}, family, op, {}, expect="done")
    with agent_run(), pytest.raises(PermissionError):
        await port.identity(None, {}, "user", "list", {}, expect="users")
    assert engine.calls == []
    await port.identity(None, {}, "user", "list", {}, expect="users")
    assert [event["outcome"] for event in seen] == [*["PermissionError"] * 3, "done"]
    assert seen[-1] == {"op": "provisioning", "call": "user.list", "outcome": "done"}


@pytest.mark.spec("ARBORA-IDENTITY-R060")
async def test_scim_and_the_sign_in_lead_to_one_account() -> None:
    ada = ScimUser("ada", external_id="subject-1")
    new = _Engine()
    scim = EngineScimIdentity(_provisioning(new, []), "idp")
    assert await scim.create_user(ada) == "usr:new"
    assert new.calls == ["idp.resolve_link", "user.create", "idp.link"]
    known = _Engine("usr:ada")
    scim = EngineScimIdentity(_provisioning(known, []), "idp")
    assert await scim.create_user(ada) == "usr:ada"
    assert "user.create" not in known.calls
    chief = EngineScimIdentity(_provisioning(_Engine("usr:bootstrap"), []), "idp")
    with pytest.raises(IdentityRefused, match="EMERGENCY_ACCOUNT"):
        await chief.create_user(ada)
