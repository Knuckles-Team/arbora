"""The readers of a connected source (ARBORA-OPS-R020.6.10).

The served sync runs over the real SDK runner; the engine edges and the connector are the
doubles of ``test_connector_sources``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.ingest import ChangeSet, Document, Entity

from arbora.api.domain.ingest import source_readers
from arbora.api.domain.ingest.source_readers import (
    SourceReaders,
    checked_readers,
    default_readers,
    with_readers,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.ingest.connector_sources import ConnectorIngestRunner
from tests.ingest.test_connector_sources import _Engine, _Fleet, _Ingest

pytestmark = pytest.mark.spec("ARBORA-OPS-R020.6.10")

OWN_LIST = {
    "classification": "confidential",
    "access_public": False,
    "access_read_roles": ["group:hr"],
    "access_markings": [],
}


def _member(**properties: Any) -> Any:
    entity = Entity("1", "FixtureItem", {"name": "a", **properties})
    done = with_readers(ChangeSet(entities=(entity,)), ("idm:administrator",))
    assert done.entities[0].properties["name"] == "a"
    return done.entities[0].properties["_governance"]


def test_a_record_without_a_list_gets_the_readers_and_stays_internal() -> None:
    assert _member() == {
        "classification": "internal",
        "access_public": False,
        "access_read_roles": ["idm:administrator"],
        "access_markings": [],
    }


def test_a_list_of_the_source_is_passed_on_unchanged() -> None:
    assert _member(_governance=OWN_LIST) == OWN_LIST
    # The engine judges a list that says something else; arbora never repairs it.
    assert _member(_governance={"access_public": "maybe"}) == {"access_public": "maybe"}


@pytest.mark.parametrize(
    "properties",
    [
        {"_governance": None},
        {"_governance": "group:hr"},
        {"_governance": ["group:hr"]},
        {"classification": "restricted"},
        {"classification": " Confidential "},
    ],
)
def test_an_unreadable_list_or_a_closed_record_never_gets_the_default(
    properties: dict[str, Any],
) -> None:
    member = _member(**properties)
    assert member["access_read_roles"] == [] and not member["access_public"]
    assert member["classification"] == "restricted"
    assert member["access_markings"] == ["connector-unconfigured-acl"]


def test_everybody_is_everybody_who_signs_in_and_never_public() -> None:
    document = Document("d", "text")
    done = with_readers(ChangeSet(documents=(document,)), ("everybody",))
    member = done.documents[0].properties["_governance"]
    assert member["access_read_roles"] == ["idm:person"]
    assert member["access_public"] is False and member["classification"] == "internal"


@pytest.mark.parametrize(
    "readers",
    [[], [""], ["idm:editor", " "], ["everybody", "idm:editor"]]
    + [[f"usr:{number}" for number in range(257)]],
)
def test_a_list_that_means_nothing_is_refused(readers: list[str]) -> None:
    with pytest.raises(ValueError):
        checked_readers(readers)


def test_a_personal_credential_belongs_to_its_owner_and_the_rest_to_administrators() -> (
    None
):
    readers = SourceReaders()
    with pytest.raises(OperationRefused):
        readers("not known to the fleet")
    readers.bind({"mail": {"credential_owner": "usr:one"}, "crm": {}}.get)
    assert readers("mail") == ("usr:one",)
    assert readers("crm") == ("idm:administrator",)
    with pytest.raises(OperationRefused):
        readers("unknown")
    assert default_readers({"credential_owner": " "}) == ("idm:administrator",)
    with pytest.raises(OperationRefused):
        default_readers({"credential_owner": "person:owner"})


def test_the_local_user_reads_everything_when_there_is_no_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(source_readers.anonymous, "enabled", lambda: True)
    assert _member()["access_read_roles"] == ["idm:administrator", "anonymous"]


@pytest.mark.asyncio
async def test_the_served_sync_names_the_readers_once_for_all_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scion_sdk.ingest.model import ContractSource

    session = SimpleNamespace(
        tenant="tenant-a",
        policy_version="p",
        engine_verified_context=lambda: {"tenant_id": "tenant-a"},
    )
    monkeypatch.setattr("arbora.work_items._session", lambda: session)
    engine, ingest, asked = _Engine(), _Ingest(), []

    async def client(_tenant: str) -> Any:
        return engine

    async def accepted(_client: Any, _tenant: str, _connector: str) -> Any:
        return ContractSource(digest="accepted-pack-digest", revision="1")

    def readers_of(server: str) -> tuple[str, ...]:
        asked.append(server)
        return ("usr:one",)

    runner = ConnectorIngestRunner(
        fleet=_Fleet(),
        data_client=client,
        control_client=client,
        ingest_for=lambda _client, _tenant: ingest,
        contract_for=accepted,
        readers_of=readers_of,
    )
    receipt = await runner.sync_source(
        tenant="tenant-a", source_id="fixture/items", mode="full", idempotency_key="k"
    )
    assert receipt.status == "completed"
    entities = [e for _binding, changes in ingest.batches for e in changes.entities]
    assert len(entities) == 3 and asked == ["fixture"]
    assert {
        tuple(e.properties[source_readers._MEMBER]["access_read_roles"])
        for e in entities
    } == {("usr:one",)}
