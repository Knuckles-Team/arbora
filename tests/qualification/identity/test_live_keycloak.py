"""Sign-in with a real Keycloak and a program that renews its tokens (level L6).

The test makes a realm of its own in a throwaway Keycloak and removes it again. Its variables
are ``ARBORA_QUAL_KEYCLOAK_URL``, an address on this machine such as
``http://127.0.0.1:18099``, and ``ARBORA_QUAL_KEYCLOAK_ADMIN_PASSWORD``. Never point it at an
installation that people use.
"""

from __future__ import annotations

import html
import json
import re
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from _identity_live import require

from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from tests._boot_model import REPLY
from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_provider_sign_in_real_boot import (
    CLIENT,
    _api,
    _ask,
    _is_out,
    call,
    installation,
)
from tests.test_real_boot import (
    AUDIENCE,
    BROKER_SUBJECT,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    PROCESS_SUBJECT,
    TENANT,
    _Issuer,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]
_BACK = "http://127.0.0.1:9/back"
#: The life of the realm's access tokens, so short that every program has to renew.
_LIFE_S = 60


def _mapper(kind: str, claim: str, **config: str) -> dict[str, Any]:
    shown = {"access.token.claim": "true", "claim.name": claim, **config}
    return {
        "name": f"{kind}-{claim}",
        "protocol": "openid-connect",
        "protocolMapper": kind,
        "config": shown,
    }


def _client(name: str, secret: str = "", **more: Any) -> dict[str, Any]:
    fixed = "oidc-hardcoded-claim-mapper"
    text = {"jsonType.label": "String"}
    return {
        "clientId": name,
        "publicClient": not secret,
        **({"secret": secret} if secret else {}),
        "redirectUris": ["*"],
        "protocolMappers": [
            _mapper(
                "oidc-audience-mapper", "aud", **{"included.custom.audience": AUDIENCE}
            ),
            _mapper(fixed, "tenant_id", **{"claim.value": TENANT, **text}),
            _mapper("oidc-group-membership-mapper", "groups", **{"full.path": "false"}),
        ],
        **more,
    }


def _service(name: str, secret: str, roles: tuple[str, ...]) -> dict[str, Any]:
    """A client that signs in as itself; its token names its roles."""
    held = _client(
        name,
        secret,
        serviceAccountsEnabled=True,
        standardFlowEnabled=False,
        attributes={"access.token.lifespan": "300"},
    )
    stated = {"claim.value": json.dumps(roles), "jsonType.label": "JSON"}
    held["protocolMappers"].append(
        _mapper("oidc-hardcoded-claim-mapper", "roles", **stated)
    )
    return held


class Keycloak:
    """The administration of one throwaway realm."""

    def __init__(self, base: str, password: str) -> None:
        self.base, self._password = base, password
        self.realm = f"boot-{secrets.token_hex(4)}"
        self.issuer = f"{base}/realms/{self.realm}"
        self.secrets = {
            name: secrets.token_hex(16)
            for name in (CLIENT, PROCESS_SUBJECT, BROKER_SUBJECT)
        }
        self.passwords: dict[str, str] = {}

    def _admin(self, method: str, path: str, body: Any = None) -> None:
        form = {
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "admin",
            "password": self._password,
        }
        url = f"{self.base}/realms/master/protocol/openid-connect/token"
        token = httpx.post(url, data=form, timeout=30).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        answer = httpx.request(
            method, f"{self.base}{path}", json=body, headers=headers, timeout=60
        )
        assert answer.status_code < 300, answer.text

    def _person(self, name: str, *groups: str) -> dict[str, Any]:
        self.passwords[name] = secrets.token_urlsafe(16)
        return {
            "username": name,
            "enabled": True,
            "email": f"{name}@boot.example",
            "emailVerified": True,
            "firstName": name,
            "lastName": "Boot",
            "groups": list(groups),
            "credentials": [{"type": "password", "value": self.passwords[name]}],
        }

    def make(self) -> None:
        services = {
            PROCESS_SUBJECT: tuple(PROCESS_IDENTITY_ROLES),
            BROKER_SUBJECT: ("identity:authenticate",),
        }
        accounts = [
            {
                "id": name,
                "username": f"service-account-{name}",
                "enabled": True,
                "serviceAccountClientId": name,
            }
            for name in services
        ]
        realm = {
            "realm": self.realm,
            "enabled": True,
            "sslRequired": "none",
            "accessTokenLifespan": _LIFE_S,
            "groups": [{"name": "staff"}, {"name": "it"}],
            "clients": [
                _client(CLIENT, self.secrets[CLIENT]),
                _client("tool"),
                *(_service(n, self.secrets[n], r) for n, r in services.items()),
            ],
            "users": [
                self._person("ada", "/staff"),
                self._person("root", "/staff", "/it"),
                *accounts,
            ],
        }
        self._admin("POST", "/admin/realms", realm)

    def remove(self) -> None:
        self._admin("DELETE", f"/admin/realms/{self.realm}")

    def token(self, **form: str) -> dict[str, Any]:
        url = f"{self.issuer}/protocol/openid-connect/token"
        answer = httpx.post(url, data=form, timeout=30)
        assert answer.status_code == 200, answer.text
        return dict(answer.json())

    def log_in(self, address: str, who: str) -> str:
        """Fill in Keycloak's own page; the address it sends the browser back to."""
        page = httpx.get(address, timeout=30)
        assert page.status_code == 200, page.text[-2000:]
        found = re.search(r'<form[^>]*action="([^"]+)"', page.text)
        assert found, page.text[-2000:]
        held = [v.split(";")[0] for v in page.headers.get_list("set-cookie")]
        answer = httpx.post(
            html.unescape(found[1]),
            data={"username": who, "password": self.passwords[who]},
            headers={"Cookie": "; ".join(held)},
            timeout=30,
        )
        assert answer.status_code == 302, answer.text[-2000:]
        return answer.headers["location"]

    def enter(self, person: Any, who: str) -> Any:
        """A click in arbora's page, the provider's page, and back."""
        started = person.send("GET", "/auth/login?next=/")
        assert started.status_code == 302, started.text
        back = urlsplit(self.log_in(started.headers["location"], who))
        answer = person.send("GET", f"{back.path}?{back.query}")
        assert answer.status_code == 302, answer.text
        assert person.session()["authenticated"] is True, person.session()
        return person

    def program(self, who: str) -> dict[str, Any]:
        """A program on another device signs the person in; it can renew its token."""
        asked = {
            "client_id": "tool",
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": _BACK,
        }
        page = f"{self.issuer}/protocol/openid-connect/auth?{urlencode(asked)}"
        code = parse_qs(urlsplit(self.log_in(page, who)).query)["code"][0]
        return self.token(
            grant_type="authorization_code",
            client_id="tool",
            code=code,
            redirect_uri=_BACK,
        )

    def renewed(self, held: dict[str, Any]) -> dict[str, Any]:
        return self.token(
            grant_type="refresh_token",
            client_id="tool",
            refresh_token=held["refresh_token"],
        )


def _issuer_of(keycloak: Keycloak) -> type[_Issuer]:
    class Realm(_Issuer):
        """The realm in the place of the fixture's own issuer."""

        def __init__(self) -> None:
            super().__init__()
            self.name = self.origin = keycloak.issuer
            self.jwks_uri = f"{keycloak.issuer}/protocol/openid-connect/certs"
            self.token_url = f"{keycloak.issuer}/protocol/openid-connect/token"

        def token(self, _subject: str, **_stated: Any) -> str:
            """Only arbora's process needs one; people sign in at the realm."""
            secret = keycloak.secrets[PROCESS_SUBJECT]
            asked = {"client_id": PROCESS_SUBJECT, "client_secret": secret}
            return str(
                keycloak.token(grant_type="client_credentials", **asked)["access_token"]
            )

    return Realm


def _administers(person: Any, operation: str, body: dict[str, Any]) -> None:
    """A write of an administrator, previewed first when arbora asks for that."""
    status, answer = call(person, operation, body)
    if status == 428:
        headers = {
            "Idempotency-Key": secrets.token_hex(8),
            "Arbora-Plan-Ref": answer["error"]["details"]["plan_ref"],
        }
        done = person.send(
            "POST", f"/api/v1/ops/{operation}", json=body, headers=headers
        )
        status, answer = done.status_code, done.text
    assert status == 200, answer


@pytest.mark.spec("ARBORA-IDENTITY-R024")
def test_people_of_a_real_keycloak_sign_in_renew_and_are_locked_out() -> None:
    given = require("ARBORA_QUAL_KEYCLOAK_URL", "ARBORA_QUAL_KEYCLOAK_ADMIN_PASSWORD")
    keycloak = Keycloak(*given.values())
    keycloak.make()
    try:
        _whole_way(keycloak)
    finally:
        keycloak.remove()


def _whole_way(keycloak: Keycloak) -> None:
    def prepare(value: dict[str, Any]) -> None:
        value["env"]["ARBORA_BOOT_BROKER_SECRET"] = keycloak.secrets[BROKER_SUBJECT]

    settings = {
        "ARBORA_REQUIRED_CLAIM": "groups=staff",
        "WEBUI_OIDC_CLIENT_SECRET": keycloak.secrets[CLIENT],
    }
    booted = installation(prepare, issuer_type=_issuer_of(keycloak), **settings)
    with booted as (stack, env, _provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        ada = keycloak.enter(browser(), "ada")
        status, text = _ask(ada, "Hello.")
        assert REPLY in text, f"{status} {text[-2000:]}\n{stack['logs']()[-9000:]}"
        assert call(ada, "preferences.set", {"value": {"theme": "dark"}})[0] == 200
        # The page renews its token by itself, and so does a program.
        tool = keycloak.program("ada")
        assert _api(stack, tool["access_token"]).status_code == 200
        time.sleep(_LIFE_S + 35)
        assert _api(stack, tool["access_token"]).status_code == 401
        assert call(ada, "agents.tasks.list", {})[0] == 200
        tool = keycloak.renewed(tool)
        assert _api(stack, tool["access_token"]).status_code == 200
        # A sign-out in the page: the program's token ends, and it fetches a new one.
        time.sleep(32)
        assert ada.sign_out().status_code in (200, 204)
        assert call(ada, "agents.tasks.list", {})[0] == 401
        _is_out(stack, tool["access_token"], 401, "TOKEN_SUPERSEDED")
        tool = keycloak.renewed(tool)
        assert _api(stack, tool["access_token"]).status_code == 200
        assert call(keycloak.enter(ada, "ada"), "agents.tasks.list", {})[0] == 200
        # The end of all sessions: the renewed token is of the same old sign-in.
        root = keycloak.enter(browser(), "root")
        known = json.dumps(call(ada, "identity.self.get", {})[1])
        person = re.search(r'"(usr:[^"]+)"', known)
        assert person, known
        _administers(root, "identity.users.force_logout", {"user_id": person[1]})
        ended = time.time()
        assert call(ada, "agents.tasks.list", {})[0] == 401
        time.sleep(32)
        tool = keycloak.renewed(tool)
        _is_out(stack, tool["access_token"], 401, "TOKEN_SUPERSEDED")
        assert time.time() > ended + 31
        assert call(keycloak.enter(ada, "ada"), "agents.tasks.list", {})[0] == 200
        tool = keycloak.program("ada")
        assert _api(stack, tool["access_token"]).status_code == 200
        # Locked out in arbora only: Keycloak still renews, and arbora still refuses.
        code, out = run_command(env, "disable", "--person", "ada")
        assert code == 0, out
        time.sleep(32)
        tool = keycloak.renewed(tool)
        assert _api(stack, tool["access_token"]).status_code in (401, 403)
        assert call(ada, "agents.tasks.list", {})[0] in (401, 403)
