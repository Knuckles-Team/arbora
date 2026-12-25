"""The mounted SCIM Users routes (ARBORA-IDENTITY-R011.2.4, R011.3)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from arbora.identity.engine import IdentityUnavailable
from arbora.identity.engine_admin import IdentityRefused
from arbora.identity.scim import SCIM_PATCH_SCHEMA, SCIM_USER_SCHEMA
from arbora.identity.scim_people import ScimPeople
from arbora.identity.scim_routes import ERROR_SCHEMA, scim_app
from tests.identity._scim_engine import Engine, disable_by_arbora, scim
from tests.identity._two_calls import time_flies as time_flies

ONLY_HERE = pytest.mark.spec("ARBORA-IDENTITY-R011.3")


def _user(name: str = "ada", subject: str = "s-ada", **more: Any) -> dict[str, Any]:
    schemas = [SCIM_USER_SCHEMA]
    return {"schemas": schemas, "userName": name, "externalId": subject, **more}


def _active(value: Any) -> dict[str, Any]:
    change = {"op": "replace", "path": "active", "value": value}
    return {"schemas": [SCIM_PATCH_SCHEMA], "Operations": [change]}


class _Directory:
    """One provider that calls arbora."""

    def __init__(self, client: TestClient, provider: str) -> None:
        self._client, self._provider = client, provider
        self._auth = {"Authorization": f"Bearer tok-{provider}"}

    def __call__(self, method: str, path: str = "", body: Any = None) -> Any:
        url = f"/{self._provider}/Users{path}"
        return self._client.request(method, url, json=body, headers=self._auth)

    def finds(self, name: str, field: str = "userName") -> list[str]:
        answer = self._client.get(
            f"/{self._provider}/Users",
            params={"filter": f'{field} eq "{name}"'},
            headers=self._auth,
        )
        assert answer.status_code == 200
        found = answer.json()
        assert found["totalResults"] == len(found["Resources"])
        return [one["id"] for one in found["Resources"]]


def _two(engine: Any) -> tuple[_Directory, _Directory, TestClient, list[Any]]:
    ports, events = scim(engine, "one", "two")
    client = TestClient(scim_app(ports))
    return _Directory(client, "one"), _Directory(client, "two"), client, events


@pytest.mark.spec("ARBORA-IDENTITY-R011.2.4")
def test_create_update_patch_deactivate_and_foreign_token() -> None:
    engine = Engine()
    one, _two_, client, events = _two(engine)
    made = one("POST", body=_user())
    assert made.status_code == 201
    ada = made.json()["id"]
    assert made.headers["Location"].endswith(f"/one/Users/{ada}")
    assert one("PUT", f"/{ada}", _user(name="ada.b")).json()["userName"] == "ada.b"
    assert one("PATCH", f"/{ada}", _active(False)).json()["active"] is False
    assert engine.status[ada] == "disabled"
    assert one("DELETE", f"/{ada}").status_code == 204
    known = len(engine.calls)
    # A token for another provider answers 403; no or an unknown token answers 401.
    foreign = {"Authorization": "Bearer tok-two"}
    refused = client.post("/one/Users", json=_user(), headers=foreign)
    assert refused.status_code == 403
    assert refused.json()["schemas"] == [ERROR_SCHEMA]
    assert client.post("/one/Users", json=_user()).status_code == 401
    assert one("POST", body={}).status_code == 400
    assert len(engine.calls) == known  # the refusals wrote nothing
    assert all("tok-" not in repr(event) for event in events)
    assert any(event.get("outcome") == "SCIM_PROVIDER_MISMATCH" for event in events)


@ONLY_HERE
def test_a_provider_sees_only_its_own_people() -> None:
    """An account of another provider answers like one that does not exist."""
    engine = Engine(**{"s-bob": "usr:bob"})
    one, two, _client, _events = _two(engine)
    ada = one("POST", body=_user(displayName="Ada", title="Chief")).json()
    assert set(ada) == {"schemas", "id", "userName", "externalId", "active", "meta"}
    assert one.finds("ADA") == one.finds("s-ada", "externalId") == [ada["id"]]
    assert two.finds("ada") == two.finds("s-ada", "externalId") == []
    # Bob signed in, but no directory named him.
    assert one.finds("s-bob", "externalId") == []
    unknown = one("GET", "/usr:nobody")
    calls = (("GET", None), ("PUT", _user()), ("PATCH", _active(False)))
    for method, body in (*calls, ("DELETE", None)):
        for provider, who in ((two, ada["id"]), (one, "usr:bob"), (one, "usr:nobody")):
            answer = provider(method, f"/{who}", body)
            assert (answer.status_code, answer.json()) == (404, unknown.json())
    assert engine.status == {ada["id"]: "active"}
    assert one.finds("ada") == [ada["id"]]


@ONLY_HERE
@pytest.mark.parametrize(("mine", "other"), [("one", "two"), ("two", "one")])
@pytest.mark.parametrize("active", [True, False])
def test_a_directory_changes_nobody_of_another(
    mine: str, other: str, active: bool
) -> None:
    """The same subject at another provider is another person, in both directions."""
    engine = Engine()
    engine.linked[mine, "s-ada"] = "usr:ada"
    engine.accounts["usr:ada"] = {
        "username": "a",
        "kind": "human",
        "is_bootstrap": False,
    }
    engine.status["usr:ada"] = "disabled" if active else "active"
    before = dict(engine.status)
    one, two, _client, _events = _two(engine)
    of = {"one": one, "two": two}
    made = of[other]("POST", body=_user(name="zz", active=active))
    assert (made.status_code, made.json()["id"] == "usr:ada") == (201, False)
    assert engine.linked[other, "s-ada"] == made.json()["id"]
    for method, body in (
        ("GET", None),
        ("PUT", _user(active=active)),
        ("PATCH", _active(active)),
        ("DELETE", None),
    ):
        assert of[other](method, "/usr:ada", body).status_code == 404
        assert of[mine](method, f"/{made.json()['id']}", body).status_code == 404
    assert of[mine].finds("s-ada", "externalId") == []
    assert of[other].finds("s-ada", "externalId") == [made.json()["id"]]
    assert engine.status["usr:ada"] == before["usr:ada"]


@ONLY_HERE
@pytest.mark.parametrize(
    "account",
    [
        {"username": "x", "kind": "human", "is_bootstrap": True},
        {"username": "x", "kind": "service", "is_bootstrap": False},
        {"username": "x", "kind": "agent", "is_bootstrap": False},
    ],
)
def test_no_directory_reaches_an_account_that_is_no_persons(account: Any) -> None:
    """Not even when the account is linked at the directory's own provider."""
    engine = Engine(**{"s-ada": "usr:x"})
    one, _other, _client, _events = _two(engine)
    assert one("POST", body=_user(active=False)).status_code == 201  # still a person's
    engine.accounts["usr:x"], engine.status = account, {}
    calls = (("GET", None), ("PUT", _user(active=False)), ("PATCH", _active(False)))
    for method, body in (*calls, ("DELETE", None)):
        assert one(method, "/usr:x", body).status_code == 404
    assert one("POST", body=_user(active=False)).status_code == 404
    assert one.finds("ada") == []
    assert engine.status == {}


@ONLY_HERE
def test_an_account_that_lost_its_link_is_out_of_reach() -> None:
    engine = Engine()
    one, _other, _client, _events = _two(engine)
    ada = one("POST", body=_user()).json()["id"]
    del engine.linked["one", "s-ada"]
    assert one("DELETE", f"/{ada}").status_code == 404
    assert (one.finds("ada"), engine.status) == ([], {ada: "active"})


@ONLY_HERE
@pytest.mark.parametrize(
    "fails", ["create", "set_status", "revoke_all", "link", "keep"]
)
@pytest.mark.parametrize("before", [True, False])
@pytest.mark.usefixtures("time_flies")
def test_a_creation_that_stopped_is_finished_by_the_repeat(
    monkeypatch: pytest.MonkeyPatch, fails: str, before: bool
) -> None:
    """Wherever it stops: one account, disabled as asked, and linked to the subject."""
    engine = Engine()
    ports, _events = scim(engine, "one")
    one = _Directory(TestClient(scim_app(ports)), "one")
    holder: Any = ScimPeople if fails == "keep" else Engine
    works = getattr(holder, fails)

    def stops(*args: Any, **said: Any) -> None:
        if not before:
            works(*args, **said)
        raise IdentityUnavailable("away")

    async def stops_writing(*args: Any, **new: Any) -> None:
        if not before:
            await works(*args, **new)
        raise IdentityUnavailable("away")

    with monkeypatch.context() as patch:
        patch.setattr(holder, fails, stops_writing if fails == "keep" else stops)
        assert one("POST", body=_user(active=False)).status_code == 503
    made = one("POST", body=_user(active=False))
    assert (made.status_code, made.json()["active"]) == (201, False)
    assert engine.status == {made.json()["id"]: "disabled"}
    assert engine.linked == {("one", "s-ada"): made.json()["id"]}


_BACK = (
    ("PUT", _user()),
    ("PUT", _user(active=True)),
    ("PATCH", _active(True)),
    ("POST", _user()),
    ("POST", _user(active=True)),
)


@ONLY_HERE
@pytest.mark.parametrize(("method", "body"), _BACK)
@pytest.mark.parametrize("past_arbora", [True, False])
@pytest.mark.parametrize("directory_first", [True, False])
def test_whom_arbora_disabled_no_directory_brings_back(
    method: str, body: Any, past_arbora: bool, directory_first: bool
) -> None:
    """Also when the directory disabled them before, or does so later."""
    engine = Engine()
    one, _other, _client, _events = _two(engine)
    ada = one("POST", body=_user()).json()["id"]
    path = "" if method == "POST" else f"/{ada}"
    if past_arbora:
        # Somebody asked the engine itself; an earlier word of the directory hides that.
        engine.status[ada] = "disabled"
    else:
        if directory_first:
            one("PATCH", f"/{ada}", _active(False))
        disable_by_arbora(engine, ada)
    for _ in range(2):
        answer = one(method, path, body)
        assert (answer.is_success, answer.json()["active"]) == (True, False)
        assert one("GET", f"/{ada}").json()["active"] is False
        assert one("GET").json()["Resources"][0]["active"] is False
        assert engine.status[ada] == "disabled"
        assert one("PATCH", f"/{ada}", _active(False)).status_code == 200


@ONLY_HERE
@pytest.mark.parametrize(("method", "body"), _BACK)
def test_whom_the_directory_disabled_it_brings_back(method: str, body: Any) -> None:
    engine = Engine()
    one, _other, _client, _events = _two(engine)
    ada = one("POST", body=_user()).json()["id"]
    for _ in range(2):  # A directory sends a call again when it got no answer.
        one("PATCH", f"/{ada}", _active(False))
    asked = body.get("active") is True or method == "PATCH"
    answer = one(method, "" if method == "POST" else f"/{ada}", body)
    assert answer.json()["active"] is asked
    assert engine.status[ada] == ("active" if asked else "disabled")


@ONLY_HERE
def test_a_person_who_was_disabled_before_the_directory_named_them_stays_so() -> None:
    engine = Engine(**{"s-ada": "usr:ada"})
    engine.status["usr:ada"] = "disabled"
    one, _other, _client, _events = _two(engine)
    made = one("POST", body=_user(active=True))
    assert (made.status_code, made.json()["active"]) == (201, False)
    assert engine.status["usr:ada"] == "disabled"


@ONLY_HERE
@pytest.mark.parametrize("elsewhere", [True, False])
def test_an_account_whose_link_was_taken_away_is_not_taken_back(
    elsewhere: bool,
) -> None:
    engine = Engine()
    one, _other, _client, _events = _two(engine)
    ada = one("POST", body=_user()).json()["id"]
    engine.status[ada] = "disabled"
    engine.linked = {("two", "s-new"): ada} if elsewhere else {}
    before = dict(engine.linked)
    assert one("POST", body=_user(active=True)).status_code == 409
    assert (engine.linked, engine.status[ada]) == (before, "disabled")


async def _at_once(engine: Any, *calls: tuple[str, str, str, Any]) -> list[Any]:
    """What the directories get whose calls (provider, method, path, body) meet."""
    app = scim_app(scim(engine, "one", "two")[0])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://arbora"
    ) as client:
        return await asyncio.gather(
            *(
                client.request(
                    method,
                    f"/{provider}/Users{path}",
                    json=body,
                    headers={"Authorization": f"Bearer tok-{provider}"},
                )
                for provider, method, path, body in calls
            )
        )


@ONLY_HERE
@pytest.mark.parametrize("active", [True, False])
async def test_a_creation_that_is_sent_twice_at_once_makes_one_person(
    active: bool,
) -> None:
    engine, call = Engine(), ("one", "POST", "", _user(active=active))
    answers = await _at_once(engine, call, call)
    assert [answer.status_code for answer in answers] == [201, 201]
    (ada,) = {answer.json()["id"] for answer in answers}
    assert engine.linked == {("one", "s-ada"): ada}
    assert engine.status == {ada: "active" if active else "disabled"}


@ONLY_HERE
async def test_of_two_directories_at_once_one_gets_the_person() -> None:
    engine = Engine(**{"s-ada": "usr:ada"})
    engine.linked["two", "s-ada"] = "usr:ada"
    answers = await _at_once(
        engine,
        ("one", "POST", "", _user(active=True)),
        ("two", "POST", "", _user(active=False)),
    )
    assert sorted(answer.status_code for answer in answers) == [201, 409]
    (won,) = (answer for answer in answers if answer.status_code == 201)
    status = engine.status.get("usr:ada", "active")
    assert (status == "active") is won.json()["active"]


@ONLY_HERE
def test_a_creation_takes_over_no_account_of_the_same_name() -> None:
    engine = Engine(**{"s-other": "ada"})
    one, _other, _client, _events = _two(engine)
    for _ in range(2):
        assert one("POST", body=_user(active=False)).status_code == 409
    assert engine.status == {}


@ONLY_HERE
@pytest.mark.parametrize("kind", [None, "scim"])
def test_a_directory_that_is_no_sign_in_provider_creates_nobody(kind: Any) -> None:
    engine = Engine()
    engine.providers = {"one": "oidc", **({"two": kind} if kind else {})}
    _one, two, _client, _events = _two(engine)
    refused = two("POST", body=_user())
    assert refused.status_code == 403
    assert refused.json()["detail"].startswith("SCIM_PROVIDER_UNKNOWN: ")
    assert (engine.accounts, engine.linked) == ({}, {})


@ONLY_HERE
def test_an_old_name_and_a_removed_person_are_not_found() -> None:
    engine = Engine()
    one, _other, _client, _events = _two(engine)
    ada = one("POST", body=_user()).json()["id"]
    one("PUT", f"/{ada}", _user(name="ada.b"))
    assert (one.finds("ada"), one.finds("ada.b")) == ([], [ada])
    assert one("PUT", f"/{ada}", _user(subject="s-eve")).json()["scimType"] == (
        "mutability"
    )
    one("DELETE", f"/{ada}")
    assert one.finds("ada.b") == []
    assert one("GET", f"/{ada}").status_code == 404
    again = one("POST", body=_user())
    assert (again.status_code, again.json()["id"]) == (201, ada)
    assert engine.status[ada] == "disabled"
    again = one("POST", body=_user(active=True))
    assert (again.status_code, again.json()["id"]) == (201, ada)
    assert engine.status[ada] == "active"


@ONLY_HERE
def test_a_directory_reads_its_own_people_in_pages() -> None:
    """The set-up of a directory reads people and groups before it saves anything."""
    engine = Engine(**{"s-bob": "usr:bob"})
    one, two, client, _events = _two(engine)
    ids = {
        one("POST", body=_user(name=f"n{at}", subject=f"s{at}")).json()["id"]
        for at in range(5)
    }
    two("POST", body=_user())
    one("DELETE", f"/{ids.pop()}")

    def page(query: str, what: str = "Users") -> tuple[int, int, set[str]]:
        auth = {"Authorization": "Bearer tok-one"}
        answer = client.get(f"/one/{what}{query}", headers=auth)
        assert answer.status_code == 200
        read = answer.json()
        assert read["itemsPerPage"] == len(read["Resources"])
        people = {person["id"] for person in read["Resources"]}
        return read["totalResults"], read["startIndex"], people

    assert page("") == (4, 1, ids)
    first, second = page("?startIndex=1&count=3"), page("?startIndex=4&count=3")
    assert (first[:2], second[:2]) == ((4, 1), (4, 4))
    assert (len(first[2]), first[2] | second[2]) == (3, ids)
    assert page("?startIndex=1&count=0") == (4, 1, set())
    assert page("?startIndex=9&count=2") == (4, 9, set())
    assert page("?startIndex=1&count=100", "Groups") == (0, 1, set())
    assert page('?filter=displayName eq "x"', "Groups") == (0, 1, set())


@ONLY_HERE
def test_what_is_not_supported_is_said_and_not_done() -> None:
    engine = Engine()
    one, _other, client, _events = _two(engine)
    auth = {"Authorization": "Bearer tok-one"}
    for method, path in (
        ("POST", "/one/Groups"),
        ("DELETE", "/one/Users"),
        ("POST", "/one/Bulk"),
        ("GET", "/one/ServiceProviderConfig"),
    ):
        answer = client.request(method, path, headers=auth)
        assert (answer.status_code, answer.json()["status"]) == (501, "501"), path
        assert client.request(method, path).status_code == 401
    assert client.get("/one/Groups/g1", headers=auth).status_code == 404
    assert client.get("/one/Users?count=many", headers=auth).status_code == 400
    odd = client.get('/one/Users?filter=title eq "x"', headers=auth)
    assert (odd.status_code, odd.json()["scimType"]) == (400, "invalidFilter")
    without = {key: value for key, value in _user().items() if key != "externalId"}
    assert (
        one("POST", body=without)
        .json()["detail"]
        .startswith("SCIM_USER_INVALID: externalId is missing")
    )
    assert engine.calls == []


@pytest.mark.spec("ARBORA-IDENTITY-R060")
@pytest.mark.parametrize(
    ("fault", "status", "code"),
    [
        (IdentityUnavailable("away"), 503, "SCIM_TRY_AGAIN"),
        (TimeoutError(), 503, "SCIM_TRY_AGAIN"),
        (IdentityRefused("ACCESS_DENIED"), 503, "SCIM_TRY_AGAIN"),
        (IdentityRefused("IDENTITY_NOT_FOUND"), 404, "SCIM_USER_UNKNOWN"),
        (IdentityRefused("IDENTITY_COLLISION"), 409, "SCIM_USER_EXISTS"),
        (IdentityRefused("IDENTITY_INVALID"), 400, "SCIM_USER_INVALID"),
    ],
)
def test_a_directory_learns_whether_to_send_a_call_again(
    monkeypatch: pytest.MonkeyPatch, fault: Exception, status: int, code: str
) -> None:
    engine = Engine()
    one, _other, _client, _events = _two(engine)
    ada = one("POST", body=_user()).json()["id"]

    def fails(**_request: Any) -> None:
        raise fault

    monkeypatch.setattr(engine, "set_status", fails)
    answer = one("DELETE", f"/{ada}")
    assert answer.status_code == status
    assert answer.json()["detail"].startswith(f"{code}: ")
