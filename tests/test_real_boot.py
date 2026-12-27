"""Boot a real ``arbora`` process against a real EG server (the deploy gate).

The unit suite builds the server without running its startup, so it cannot see
a process that refuses to serve. This test starts the ``medulla-server``
binary from the installed wheel on a temporary store, then the ``arbora``
console entry point as a subprocess configured through a temporary
``ARBORA_CONFIG_DIR``, and drives both served surfaces with a real bearer
credential:

* HTTP: ``POST /api/v1/ops/query.uql`` and one generated ``eg.*`` operation;
* MCP (streamable HTTP): list tools, ``find``, and ``ask`` an ``eg.*`` operation.

The wheel ships the server only for linux x86_64, so the test skips elsewhere.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import os
import platform
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.core.settings import RuntimeConfig
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.security.key_cache import JwksCache
from tests._boot_diagnostics import BootDiagnostics
from tests._test_time import within

#: Bounds of one native boot, each failing with its own reason. ``within`` ends each of
#: them before the test timeout, so the reason is told also when many come together.
HEAVY_SLOT_WAIT_S = 900.0
PROVISION_DEADLINE_S = 900.0
HEAVY_BOOT_TEST_TIMEOUT_S = 2400
#: The fixture renews the stack's served access tokens this often; a token's
#: own lifetime is at most the bearer profile's max_lifetime_seconds (300 s),
#: so a renewal every 120 s keeps every request-time read inside the lifetime.
_TOKEN_RENEWAL_S = 120

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.skipif(
        not (sys.platform == "linux" and platform.machine() in {"x86_64", "AMD64"}),
        reason="the medulla-server wheel ships linux x86_64 only",
    ),
    # A queued boot may wait behind the whole heavy-boot chain before its
    # own stack finishes, far beyond the suite-wide 120 s. The mark covers the
    # slot wait, the provision and the boot, so each of those carries its own
    # shorter bound below and fails with its reason before this one fires (the
    # thread method ends the worker with no reason at all).
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
]

TENANT = "boot"
ISSUER = "http://127.0.0.1/arbora-boot-test"
IDP_ID = "primary-oidc"
BROKER_SUBJECT = "svc-identity-broker"
#: The client of the page where people decide (AUTH_APPROVAL_CLIENTS).
PAGE_CLIENT = "boot-page"
AUDIENCE = "arbora-boot-test"
POLICY_VERSION = "boot-test-policy"
TENANT_GRAPH = f"tenant__{TENANT}____commons__"
BOOT_TIMEOUT_S = 180.0
CONNECTOR = "boot-echo"
INGEST_CONNECTOR = "boot-ingest"
#: The fixture connectors run as installed distributions: the harness builds one
#: wheel per script (script, module, distribution), unpacks it into the stack's
#: site directory and starts ``python -m <module>`` with that directory on
#: ``PYTHONPATH``, so each connector serves the release evidence of the wheel it
#: runs from at ``connector://release`` (ARBORA-HOST-R037.1). The distributions
#: are unpublished test fixtures, so the loopback index of ARBORA-HOST-R037.2 —
#: the one origin admitted beside https — serves their wheels for the recording
#: the onboarding pass verifies against.
FIXTURES: tuple[tuple[str, str, str], ...] = (
    ("_boot_connector.py", "boot_echo_mcp", "boot-echo-mcp"),
    ("_boot_ingest_connector.py", "boot_ingest_mcp", "boot-ingest-mcp"),
)
#: Further entries of the fleet file; a boot that wants some replaces this.
MORE_SERVERS: Mapping[str, Any] = {}
#: What starts arbora; a boot that needs another start script replaces this.
ARBORA_ENTRY: tuple[str, ...] = ()
#: What the operator declares about the boot model beside its address, for example its
#: ``capacity``. Without one it takes a single request at a time.
MODEL_ENTRY: Mapping[str, Any] = MappingProxyType({})
FIXTURE_WHEEL_VERSION = "0.1.0"
PROCESS_SUBJECT = "arbora-process"
#: Graph administration plus the exact capabilities Arbora needs to provision
#: its own semantic packs and reach the MCP fleet.
ROLES = PROCESS_IDENTITY_ROLES
#: The served-surface caller. The fresh engine admits exactly one identity
#: (the process principal), so the operator presents a separate credential for
#: that same admitted principal.
OPERATOR_SUBJECT = PROCESS_SUBJECT
#: The role at the provider that makes a person an operator, whatever else the token says.
ADMINISTRATORS = "administrators"


#: Process plumbing the boot subprocesses may inherit; nothing that configures Arbora.
_INHERITED_ENV = frozenset(
    {
        "PATH",
        "LANG",
        "LANGUAGE",
        "TZ",
        "TERM",
        "TMPDIR",
        "TEMP",
        "TMP",
        "USER",
        "LOGNAME",
        "SHELL",
        "VIRTUAL_ENV",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "LD_LIBRARY_PATH",
        "SYSTEMROOT",
        "CI",
    }
)
_INHERITED_ENV_PREFIXES = ("LC_", "PYTHON", "UV_", "COVERAGE_")


def _server_binary() -> str:
    """The engine of the installed medulla package; without it the test fails."""
    from medulla.server_binary import resolve_server_binary

    return resolve_server_binary()


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


#: Below the ports that the system gives to outgoing connections (32768 and up). One of
#: those could be taken by a connection before the fixture server listens on it.
_FIXTURE_PORTS = range(20000, 30000)
#: A port is chosen before its server starts, so nobody else of this test run gets it.
_given_ports: set[int] = set()


def _bound(taken: contextlib.ExitStack) -> int:
    """A port that nobody listens on; it stays bound until ``taken`` closes."""
    left = sorted({*_FIXTURE_PORTS} - _given_ports)
    for port in random.sample(left, len(left)):
        probe = taken.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        with contextlib.suppress(OSError):
            probe.bind(("127.0.0.1", port))
            _given_ports.add(port)
            return port
    raise RuntimeError("no port is free")


def _free_ports(count: int) -> tuple[int, ...]:
    """Choose distinct fixture ports while all allocation sockets remain bound."""
    with contextlib.ExitStack() as stack:
        return tuple(_bound(stack) for _ in range(count))


def _free_port() -> int:
    return _free_ports(1)[0]


def tree_under_test() -> Path:
    """The arbora beside these tests, else the installed one that they came with."""
    import arbora

    beside = Path(__file__).resolve().parents[1] / "arbora"
    installed = Path(arbora.__file__).resolve().parent
    return beside if (beside / "__init__.py").is_file() else installed


def require_this_arbora(log: str, starts: int = 1) -> None:
    """Each start of the server names the folder it runs from: the tree under test.

    An environment that two trees share starts the other tree's server, and the test
    then says nothing about this one.
    """
    folders = re.findall(r"arbora runs from (.+)", log)
    assert folders == [str(tree_under_test())] * starts, folders


def _is_serving(url: str, process: subprocess.Popen[Any]) -> bool:
    import httpx

    assert process.poll() is None, "arbora exited during its start"
    try:
        return httpx.get(f"{url}/health/ready", timeout=5).status_code == 200
    except httpx.HTTPError:
        return False


def _arbora_entry(bindir: str) -> tuple[str, ...]:
    entry = shutil.which("arbora", path=bindir)
    installed = (entry,) if entry else (sys.executable, "-m", "arbora.mcp_server")
    return ARBORA_ENTRY or installed


def _build_fixture_wheels(
    root: Path, fixtures: tuple[tuple[str, str, str], ...] = FIXTURES
) -> dict[str, Path]:
    """One real wheel per fixture script: the module, its metadata and a RECORD.

    The RECORD carries every file's sha256, so the connector SDK computes one
    content digest for the wheel (the release job's side) and the same one from
    the installed files (the running connector's side). The METADATA names the
    wheel's source commit (``Commit`` Project-URL, ARBORA-HOST-R037.1), so the
    recorder can index it and ``RecordRelease`` can name it as ``changeset_head``.
    """
    directory = root / "wheels"
    directory.mkdir()
    wheels: dict[str, Path] = {}
    for script, module, distribution in fixtures:
        info = f"{module}-{FIXTURE_WHEEL_VERSION}.dist-info"
        commit = hashlib.sha256(
            f"{distribution}-{FIXTURE_WHEEL_VERSION}".encode()
        ).hexdigest()
        files = {
            f"{module}.py": Path(__file__).with_name(script).read_bytes(),
            f"{info}/METADATA": (
                "Metadata-Version: 2.1\n"
                f"Name: {distribution}\n"
                f"Version: {FIXTURE_WHEEL_VERSION}\n"
                "Project-URL: Source, https://github.com/acme/fixture-mcp\n"
                f"Project-URL: Commit, https://github.com/acme/fixture-mcp/commit/{commit}\n"
            ).encode(),
            f"{info}/WHEEL": (
                b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
            ),
        }
        record = "".join(
            f"{name},sha256="
            f"{base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()},{len(data)}\n"
            for name, data in files.items()
        )
        files[f"{info}/RECORD"] = (record + f"{info}/RECORD,,\n").encode()
        wheel = directory / f"{distribution}-{FIXTURE_WHEEL_VERSION}-py3-none-any.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        wheels[distribution] = wheel
    return wheels


def _wheel_digests(wheels: dict[str, Path]) -> dict[str, str]:
    """The sha256 of each fixture wheel, as the package index publishes it."""
    return {
        distribution: hashlib.sha256(path.read_bytes()).hexdigest()
        for distribution, path in wheels.items()
    }


def _install_fixture_wheels(wheels: dict[str, Path], site: Path) -> None:
    """Unpack every fixture wheel into the stack's site directory."""
    for wheel in wheels.values():
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(site)


def _fixture_index_handler(
    wheels: dict[str, Path], digests: dict[str, str], origin: Callable[[], str]
) -> type[http.server.BaseHTTPRequestHandler]:
    """The loopback index's request handler, bound to one wheel set.

    Two routes: the PyPI-style version metadata ``PackageIndex`` reads
    (``/pypi/<distribution>/<version>/json``) and the wheel files it names.
    Anything else 404s -- these unpublished fixtures get the loopback origin
    admitted beside https (ARBORA-HOST-R037.2), and nothing else is served.
    """

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            found = re.fullmatch(r"/pypi/([^/]+)/([^/]+)/json", self.path)
            if found is not None:
                distribution, version = found.groups()
                if distribution not in digests or (
                    f"-{version}-" not in wheels[distribution].name
                ):
                    self.send_error(404)
                    return
                body = json.dumps(
                    {
                        "urls": [
                            {
                                "packagetype": "bdist_wheel",
                                "url": f"{origin()}/files/{wheels[distribution].name}",
                                "digests": {"sha256": digests[distribution]},
                                "upload_time_iso_8601": "2026-12-08T00:00:00.000000Z",
                            }
                        ]
                    }
                ).encode()
            elif self.path.startswith("/files/"):
                name = self.path.removeprefix("/files/")
                wheel = next(
                    (path for path in wheels.values() if path.name == name),
                    None,
                )
                if wheel is None:
                    self.send_error(404)
                    return
                body = wheel.read_bytes()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    return Handler


class _FixtureIndex:
    """A loopback package index serving the fixture wheels and their metadata."""

    def __init__(self, wheels: dict[str, Path]) -> None:
        self._wheels = dict(wheels)
        self._digests = _wheel_digests(self._wheels)
        self.server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0),
            _fixture_index_handler(self._wheels, self._digests, lambda: self.origin),
        )

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def url(self) -> str:
        return f"{self.origin}/pypi"

    @contextlib.contextmanager
    def serving(self) -> Iterator[_FixtureIndex]:
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.server.shutdown()
            self.server.server_close()


async def _send_release_request(client: Any, request: dict[str, Any]) -> Any:
    """Mirror the production ``FleetOnboarding._send_release``: an engine
    refusal is a *recorded* failure (ReleaseRecordRefused -> the recorder's
    not_recorded report), never a raised one (ARBORA-HOST-R037.1)."""
    from medulla import EngineResponseError

    from arbora.api.ops.engine_calls import refusal_code
    from arbora.fleet.release_record import ReleaseRecordRefused

    try:
        return await client.record_release(request)
    except EngineResponseError as exc:
        raise ReleaseRecordRefused(refusal_code(exc.code, exc.detail)) from exc


async def _index_source_commit(client: Any, source: Any, graph: str) -> None:
    """Mirror the production ``FleetOnboarding._index_source_commit``: index the
    source commit one wheel's METADATA names before ``RecordRelease`` names it
    (ARBORA-HOST-R037.1). An engine refusal is a *recorded* failure, never raised."""
    import msgpack
    from medulla import EngineResponseError
    from medulla.generated import send_by_id
    from medulla.generated.index_repository import IndexCommit, IndexRepositoryScope

    from arbora.api.ops.engine_calls import refusal_code
    from arbora.fleet.release_record import ReleaseRecordRefused

    commit = IndexCommit(
        author=source.repository,
        changes=[],
        digest=source.digest,
        parents=[],
        timestamp_ms=source.timestamp_ms,
    )
    scope = IndexRepositoryScope(
        repository_id=source.repository, refs=[], commits=[commit]
    )
    try:
        await send_by_id(
            client,
            "IndexRepository",
            {
                "files_msgpack": msgpack.packb([], use_bin_type=True),
                "scope": scope.model_dump(mode="json"),
            },
            graph,
        )
    except EngineResponseError as exc:
        raise ReleaseRecordRefused(refusal_code(exc.code, exc.detail)) from exc


def _process_connection(socket_path: Path | str, secret: str) -> dict[str, Any]:
    """How the process principal connects to the tenant graph of the stack's engine."""
    roles = [*ROLES, "lifecycle:write"]
    return {
        "socket_path": str(socket_path),
        "auth_secret": secret,
        "graph_name": TENANT_GRAPH,
        "verified_context": {
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": roles,
            "scopes": roles,
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    }


async def _record_fixture_releases(
    socket_path: Path, secret: str, wheels: dict[str, Path], index_url: str
) -> None:
    """Record each fixture release through the production recorder and the engine.

    The recorder fetches the wheel from ``index_url``, checks it against the
    index sha256, computes its content digest with the connector SDK, indexes
    the source commit the wheel's METADATA names through the real engine and
    seals one engine ``Release`` record naming it as ``changeset_head`` — the
    chain of ARBORA-HOST-R037.1 from its own code. The onboarding pass then
    verifies the connectors' served evidence against these records like every
    other connector.
    """
    from medulla import MedullaClient
    from scion_sdk.manifest.release_digest import wheel_release_evidence

    from arbora.fleet.release_record import PackageIndex, ReleaseRecorder

    client = await MedullaClient.connect(**_process_connection(socket_path, secret))

    async def send(request: dict[str, Any]) -> Any:
        return await _send_release_request(client, request)

    async def source_index(source: Any) -> None:
        await _index_source_commit(client, source, TENANT_GRAPH)

    try:
        recorder = ReleaseRecorder(PackageIndex(index_url))
        for distribution, wheel in wheels.items():
            report = await recorder.record(
                wheel_release_evidence(wheel), send, source_index
            )
            assert report["state"] == "recorded", (
                f"the engine did not record the {distribution} release ({report}); "
                "ARBORA-HOST-R037.1 names the release against the source commit "
                "the fixture wheel's METADATA names, indexed through the real "
                "engine before RecordRelease, so the record must exist"
            )
    finally:
        await client.close()


def _claims_given(**claims: str | None) -> dict[str, str]:
    return {name: value for name, value in claims.items() if value is not None}


class _Issuer:
    """A loopback JWKS endpoint and the RSA key that signs test credentials."""

    def __init__(self) -> None:
        from joserfc.jwk import RSAKey

        self._key = RSAKey.generate_key(2048, parameters={"kid": "boot-test"})
        keys = {"keys": [self._key.as_dict(is_private=False)]}
        self._jwks = json.dumps(keys).encode()

        #: Service clients of the token endpoint: id -> (secret, subject, roles).
        self.clients: dict[str, tuple[str, str, tuple[str, ...]]] = {}
        issuer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self._answer(*issuer.page(self.path))

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                form = self.rfile.read(int(self.headers["Content-Length"]))
                proof = self.headers.get("Authorization", "")
                self._answer(*issuer.exchange(form, proof))

            def _answer(self, status: int, content: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *_args: Any) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.jwks_uri = f"{self.origin}/jwks"
        self.token_url = f"{self.origin}/token"
        #: What its tokens name.
        self.name = ISSUER
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def token(
        self,
        subject: str,
        *,
        ttl: int = 300,
        email: bool = True,
        roles: tuple[str, ...] | None = None,
        tenant: str = TENANT,
        client: str = PAGE_CLIENT,
        session_ref: str | None = None,
    ) -> str:
        """One fixture-issued token. The default lifetime is the served
        surfaces' bearer cap: a served surface refuses an access token whose
        lifetime exceeds the bearer profile's ``max_lifetime_seconds`` (300 s,
        ARBORA-IDENTITY-R017.3/R017.4), so tokens a request presents must
        stay within it. The process token is the exception: its consumer never
        consults the bearer profile, so it keeps its own longer lifetime.
        """
        from joserfc import jwt

        now = int(time.time())
        effective_roles = tuple(ROLES if roles is None else roles)
        # A Keycloak client-credentials token carries no email: arbora mints it
        # as an automated_service (service) principal. A token of arbora's own sign-in
        # names the session it was issued in.
        identity = _claims_given(
            email=f"{subject}@boot.example" if email else None, session_ref=session_ref
        )
        return jwt.encode(
            {"alg": "RS256", "typ": "at+jwt", "kid": "boot-test"},
            {
                "iss": self.name,
                "aud": AUDIENCE,
                "sub": subject,
                "azp": client,
                **identity,
                "tenant_id": tenant,
                "roles": list(effective_roles),
                "scope": " ".join(effective_roles),
                "iat": now,
                "nbf": now - 5,
                "exp": now + ttl,
                "jti": uuid.uuid4().hex,
            },
            self._key,
        )

    def grant(self, authorization: str) -> tuple[int, bytes]:
        """One client-credentials answer: the client's service token, or a refusal."""
        for client_id, (secret, subject, roles) in self.clients.items():
            basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
            if hmac.compare_digest(authorization, f"Basic {basic}"):
                token = self.token(subject, roles=roles, email=False, client=client_id)
                answer = {
                    "access_token": token,
                    "token_type": "Bearer",
                    "expires_in": 300,
                }
                return 200, json.dumps(answer).encode()
        return 401, b'{"error": "invalid_client"}'

    def page(self, _path: str) -> tuple[int, bytes]:
        """The answer to a read: its public keys, at every address."""
        return 200, self._jwks

    def exchange(self, _form: bytes, proof: str) -> tuple[int, bytes]:
        """The answer to a request for a token; only services sign in here."""
        return self.grant(proof)

    def fresh_tokens(self, stack: dict[str, Any]) -> None:
        """Replace the stack's served tokens with freshly minted ones (the
        fixture's renewal point: boot outlives one access token's lifetime)."""
        stack["token"] = self.token(OPERATOR_SUBJECT, roles=stack["token_roles"])
        stack["service_token"] = self.token(
            PROCESS_SUBJECT, email=False, client=PROCESS_SUBJECT
        )
        stack["foreign_token"] = self.token(
            OPERATOR_SUBJECT, roles=stack["token_roles"], tenant="foreign-boot"
        )

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


async def _admit_process_only(socket_path: Path, secret: str, signer_key: str) -> None:
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=str(socket_path),
        auth_secret=secret,
        graph_name="__commons__",
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": [],
            "scopes": ["security:bootstrap"],
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        await client.consensus.bootstrap_system_identity(
            agent_id=PROCESS_SUBJECT, signer_id=PROCESS_SUBJECT, signer_key=signer_key
        )
    finally:
        await client.close()


async def _admit_process_identity(
    socket_path: Path, secret: str, signer_key: str
) -> None:
    """Admit the process and claim the tenant's identity store for it."""
    await _admit_process_only(socket_path, secret, signer_key)
    await _initialize_tenant_identity(socket_path, secret)


def _rights_of_an_operator() -> list[str]:
    """Every right that the store lets a role give to a person.

    It refuses a right that only services hold and one that only an approver group confers.
    """
    from arbora.security.scope_registry import scope_classes

    refused = {"service-only", "approver"}
    return sorted(name for name, kind in scope_classes().items() if kind not in refused)


def _rights_of_everybody() -> list[str]:
    """What an ordinary person of an installation may do (ARBORA-IDENTITY-R009.3)."""
    from arbora.api.ops.registry_factory import get_registry
    from arbora.security.role_rights import EDITOR, role_rights
    from arbora.security.scope_registry import scope_classes

    return sorted(role_rights(list(get_registry()), scope_classes())[EDITOR])


def _role_rule(
    rule_id: str, value: str, target: str, claim: str = "roles"
) -> dict[str, Any]:
    """A person whose token has ``value`` gets the role ``target`` of the tenant."""
    return {
        "rule_id": rule_id,
        "claim_path": claim,
        "match_kind": "equals",
        "value": value,
        "target": f"role:{target}",
        # Both hold the rights of an administrator.
        "privileged": target in ("operator", "administrator"),
    }


def _rules_of_an_administrator(rule_id: str, value: str) -> list[dict[str, Any]]:
    """An administrator approves too, as the setup of an installation has it."""
    return [
        _role_rule(f"{rule_id}-{role}", value, role)
        for role in ("operator", "administrator")
    ]


async def _add_administrating_roles(send: Any) -> None:
    """The setup of an installation names the second one, and a list of readers too."""
    from arbora.identity.installation import ROLE_GRANTS

    grants = list(map(dict, ROLE_GRANTS["administrator"]))
    for role in ("operator", "administrator"):
        given = {"scopes": _rights_of_an_operator(), "graph_grants": grants}
        request = {"role_id": role, "name": role, **given}
        await send("access", "upsert_role", request, "done")


async def _initialize_tenant_identity(socket_path: Path, secret: str) -> None:
    """Claim the tenant's engine identity store, as an operator does on a new deployment.

    An agent run records its delegation in that store, and the engine refuses the
    record with ``IDENTITY_NOT_INITIALIZED`` while it is unclaimed. The store is
    external, as in production: the deployment's OIDC provider is registered under
    ``IDP_ID`` with the create policy, so the first sign-in provisions the delegating
    user.

    A token opens no more than the store lets its person do (ARBORA-IDENTITY-R009.3). The
    store gives everybody what an ordinary person has, and an operator everything that a
    person can hold, so the token of a test says what its caller may do.
    """
    from medulla import MedullaClient

    from arbora.identity.engine_admin import EngineIdentityAdmin
    from arbora.identity.installation import (
        BOOTSTRAP_PRINCIPAL,
        tenant_role,
    )

    claims = {
        "principal": PROCESS_SUBJECT,
        "tenant": TENANT,
        "audience": AUDIENCE,
        "agent_id": PROCESS_SUBJECT,
        "roles": ["identity:admin"],
        "scopes": ["identity:admin"],
        "policy_version": POLICY_VERSION,
        "delegation": [],
    }
    client = await MedullaClient.connect(
        socket_path=str(socket_path),
        auth_secret=secret,
        graph_name=TENANT_GRAPH,
        verified_context=claims,
    )
    try:
        admin = EngineIdentityAdmin(graph=TENANT_GRAPH)

        async def send(family: str, op: str, request: Any, expect: str) -> Any:
            return await admin.identity(
                client, claims, family, op, request, expect=expect
            )

        await send(
            "config",
            "initialize",
            {
                "mode": "local",
                "admin_username": "root",
                # minted per boot and never kept: first boot needs the break-glass
                # account to exist, not to be signed in to
                "admin_password": secrets.token_urlsafe(24),
            },
            "principal",
        )
        await send(
            "access",
            "upsert_role",
            {
                "role_id": "caller",
                "name": "caller",
                "scopes": _rights_of_everybody(),
                "graph_grants": [],
            },
            "done",
        )
        await _add_administrating_roles(send)
        # The engine makes the role of a tenant when it binds the first person to it.
        await send(
            "access",
            "change_user_role",
            {
                "principal_id": BOOTSTRAP_PRINCIPAL,
                "role_id": tenant_role(TENANT),
                "change": "add",
            },
            "done",
        )
        await send(
            "idp",
            "upsert",
            {
                "idp_id": IDP_ID,
                "kind": "oidc",
                "display_name": IDP_ID,
                "enabled": True,
                "config_json": json.dumps({"issuer": ISSUER}),
                "secret_ref": None,
                "email_domains": [],
                "jit_policy": "create",
                "order": 0,
                "rules": [
                    *_rules_of_an_administrator("operators", ROLES[0]),
                    # The provider's group of administrators; its name is no right.
                    *_rules_of_an_administrator("administrators", ADMINISTRATORS),
                    _role_rule("everybody", TENANT, "caller", "tenant"),
                    # Whoever signs in for the tenant works with its shared graph.
                    _role_rule("tenant", TENANT, tenant_role(TENANT), "tenant"),
                ],
            },
            "done",
        )
        await send(
            "idp",
            "link",
            {
                "idp_id": IDP_ID,
                "principal_id": "usr:bootstrap",
                "subject": "break-glass-admin",
            },
            "done",
        )
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        public = (
            Ed25519PrivateKey.generate()
            .public_key()
            .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        )
        keys = await send(
            "token",
            "rotate_issuer_key",
            {"algorithm": "EdDSA", "kid": "iss-boot", "public_key_hex": public.hex()},
            "issuer_keys",
        )
        active = next((k["kid"] for k in keys if k.get("state") == "active"), None)
        assert active, keys
        await send(
            "config",
            "transition",
            {"expected_epoch": 1, "issuer_kid": active, "to": "external"},
            "config",
        )
    finally:
        await client.close()


#: By ``claim_tenant``: how a booted stack admits its process.
_ADMIT = {True: _admit_process_identity, False: _admit_process_only}


def _register_broker(bindir: str, env: dict[str, str]) -> None:
    """Give the broker its entry with the command that an installation runs."""
    command = [str(Path(bindir) / "arbora-identity"), "register-broker"]
    done = subprocess.run(
        command, env=env, capture_output=True, text=True, timeout=within(300)
    )
    assert done.returncode == 0, done.stdout + done.stderr[-4000:]


def _leave_the_broker(_bindir: str, _env: dict[str, str]) -> None:
    """A caller that claims the store itself registers the broker with it."""


_BROKER = {True: _register_broker, False: _leave_the_broker}
#: The client people sign in with: only its tokens set the roles of a person. A caller
#: that claims the store itself names its own client.
_SIGN_IN = {True: {"ARBORA_SIGN_IN_CLIENTS": PAGE_CLIENT}, False: {}}


def _wait(predicate: Any, *, timeout: float, what: str, logs: Any = None) -> None:
    deadline = time.monotonic() + within(timeout)
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.25)
    detail = logs() if callable(logs) else ""
    raise AssertionError(f"timed out waiting for {what}\n{detail}")


def _wait_for_model(process: subprocess.Popen[Any], port: int, log_path: Path) -> None:
    def ready() -> bool:
        if process.poll() is not None:
            raise AssertionError(
                "model fixture exited during startup\n"
                + log_path.read_text(errors="replace")[-4000:]
            )
        return _listening(port)

    _wait(
        ready,
        timeout=10,
        what="the model fixture",
        logs=lambda: log_path.read_text(errors="replace")[-4000:],
    )


def _kill(process: subprocess.Popen[Any]) -> None:
    """End the process with SIGKILL: no shutdown code runs."""
    process.kill()
    process.wait(timeout=10)


def _terminate(process: subprocess.Popen[Any]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


_HEAVY_SLOT = threading.local()


_SLOT_WAIT_EXPIRED = False


def _mark_slot_wait_expired() -> None:
    global _SLOT_WAIT_EXPIRED
    _SLOT_WAIT_EXPIRED = True


def _acquire_heavy_slot(fd: int, path: Path) -> None:
    """Wait for the host-wide slot, bounded: name the holder instead of hanging."""
    from arbora.deployment import file_lock

    # A slot another run holds for the whole wait is still held for the next
    # module: after one expiry this worker waits no more, so a busy host costs
    # one bound per worker and not one per module.
    deadline = time.monotonic() + (
        0.0 if _SLOT_WAIT_EXPIRED else within(HEAVY_SLOT_WAIT_S)
    )
    while not file_lock.lock_exclusive(fd, blocking=False):
        if time.monotonic() >= deadline:
            _mark_slot_wait_expired()
            holder = path.read_text(errors="replace").strip() or "unknown"
            pytest.fail(
                f"the heavy-engine slot stayed held for {HEAVY_SLOT_WAIT_S:.0f} s "
                f"(holder: {holder}); another worker's native boot did not finish"
            )
        time.sleep(1.0)


@contextlib.contextmanager
def _heavy_engine_slot() -> Iterator[None]:
    """Serialize full-stack engine boots across the host's test workers.

    A booted stack peaks at several GB of engine RSS (the built-in content
    packs load into the engine's memory), and the module-scoped ``stack``
    fixture holds that engine for its whole test module. The six-worker
    suite distribution hands module boots to different workers; the
    parallel stacks OOM-killed the CI runner (2026-11-23 gates, medulla
    3.3.5). One exclusive host-wide slot keeps the suite peak at a single
    stack. The flock drops with the holder's death, so a crashed worker
    never wedges the rest of the suite; within one worker the slot is
    reentrant, so a test that boots its own stack alongside the module
    stack still runs.
    """
    from arbora.deployment import engine_lock, file_lock

    depth = getattr(_HEAVY_SLOT, "depth", 0)
    if depth:
        _HEAVY_SLOT.depth = depth + 1
        try:
            yield
        finally:
            _HEAVY_SLOT.depth -= 1
        return

    path = engine_lock._runtime_base() / "real-boot-engine.slot"
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        _acquire_heavy_slot(fd, path)
        _HEAVY_SLOT.depth = 1  # nested boots on this thread skip the wait
        with contextlib.suppress(OSError):  # diagnostics only, never fatal
            os.ftruncate(fd, 0)
            os.write(fd, f"pid={os.getpid()} ts={time.time():.0f}\n".encode())
        yield
    finally:
        _HEAVY_SLOT.depth = 0
        with contextlib.suppress(OSError):
            os.ftruncate(fd, 0)
        file_lock.unlock(fd)
        os.close(fd)


def _no_wait(*_args: Any, **_kwargs: Any) -> None:
    """The caller of an empty store times the start itself."""


def _wait_for_fixture(fixture_up: Callable[[], None], **_unused: Any) -> None:
    """An empty store: nothing is provisioned, recorded or onboarded before the start."""
    fixture_up()


def _production_op(
    name: str, *, bindir: str, served_url: str, env: Any, timeout: float
) -> Any:
    tool = shutil.which("arbora-production-ops", path=bindir) or "arbora-production-ops"
    return subprocess.run(
        [tool, name, "--served-url", served_url],
        env=env,
        capture_output=True,
        text=True,
        timeout=within(timeout),
        check=False,
    )


def _record_from_index(socket_path: Path, secret: str, wheels: Any) -> None:
    index = _FixtureIndex(wheels)
    with index.serving():
        asyncio.run(_record_fixture_releases(socket_path, secret, wheels, index.url))


def _provision_and_onboard(
    fixture_up: Callable[[], None],
    *,
    stage: Callable[[str], None],
    bindir: str,
    served_url: str,
    env: Any,
    record: Callable[[], None],
) -> None:
    """The operator's two documented steps on a fresh store, before the first serve.

    Provision arbora's semantic packs under its own process identity, then onboard
    the connectors. The fixture distributions are unpublished, so their releases are
    recorded from the loopback index serving the very wheels the connectors run from
    (ARBORA-HOST-R037.1/.2). The onboarding pass verifies the connectors' served
    evidence against these engine records through the production gate.
    """
    run = partial(_production_op, bindir=bindir, served_url=served_url, env=env)
    stage("semantic_provisioning")
    try:
        provision = run("provision-semantic-content", timeout=PROVISION_DEADLINE_S)
    except subprocess.TimeoutExpired as exc:
        raw: str | bytes = exc.stderr or ""
        tail = raw.decode(errors="replace") if isinstance(raw, bytes) else raw
        pytest.fail(
            f"semantic provisioning did not finish in {PROVISION_DEADLINE_S:.0f} s: "
            "the engine's pack projection and schema attach are CPU-bound "
            f"(about 25 s and 2 GB per pack on an idle host)\n{tail[-2000:]}"
        )
    assert provision.returncode == 0, (
        f"semantic provisioning failed\n{provision.stdout}\n{provision.stderr}"
    )
    fixture_up()
    record()
    stage("connector_onboarding")
    onboard = run("onboard-fleet", timeout=300)
    assert onboard.returncode == 0, (
        f"fleet onboarding failed\n{onboard.stdout}\n{onboard.stderr}"
    )


@contextlib.contextmanager
def _booted_stack(
    extra_config: dict[str, str] | None = None,
    extra_env: dict[str, str] | None = None,
    engine_env: Mapping[str, str] = MappingProxyType({}),
    extra_token_roles: tuple[str, ...] = (),
    process_token_roles: tuple[str, ...] | None = None,
    process_token_email: bool = True,
    private_root: Path | None = None,
    before_serve: Any = None,
    boot_stage: Any = None,
    empty_store: bool = False,
    claim_tenant: bool = True,
    signer_grants: tuple[str, ...] = (),
    issuer_type: type[_Issuer] = _Issuer,
) -> Iterator[dict[str, Any]]:
    """Boot a native stack while holding the single heavy-engine slot.

    ``empty_store`` skips both provisioning steps and does not wait for readiness: the
    first start of a deployment, timed by the caller.
    ``claim_tenant=False`` leaves the tenant's identity store unclaimed, for a caller
    that claims it itself with local accounts: the engine takes one first administrator.
    """
    with _heavy_engine_slot():
        yield from _do_booted_stack(
            extra_config=extra_config,
            extra_env=extra_env,
            engine_env=engine_env,
            extra_token_roles=extra_token_roles,
            process_token_roles=process_token_roles,
            process_token_email=process_token_email,
            private_root=private_root,
            before_serve=before_serve,
            boot_stage=boot_stage,
            empty_store=empty_store,
            claim_tenant=claim_tenant,
            signer_grants=signer_grants,
            issuer_type=issuer_type,
        )


def _finished_pack() -> None:
    """Build the pack of the checkout's content, as a release does, when it is not current."""
    from scion_sdk.artifacts.delivered_pack import DeliveredPackError
    from scion_sdk.testing.pack_cli import main

    from arbora.semantic_content import default_content_providers, read_own_pack

    (own,) = (
        c for each in default_content_providers() if (c := each()).connector == "arbora"
    )
    try:
        asyncio.run(read_own_pack(own))
    except DeliveredPackError:
        assert main([str(own.package_root.parent), "--content"]) == 0


def _do_booted_stack(
    extra_config: dict[str, str] | None = None,
    extra_env: dict[str, str] | None = None,
    engine_env: Mapping[str, str] = MappingProxyType({}),
    extra_token_roles: tuple[str, ...] = (),
    process_token_roles: tuple[str, ...] | None = None,
    process_token_email: bool = True,
    private_root: Path | None = None,
    before_serve: Any = None,
    boot_stage: Any = None,
    empty_store: bool = False,
    claim_tenant: bool = True,
    signer_grants: tuple[str, ...] = (),
    issuer_type: type[_Issuer] = _Issuer,
) -> Iterator[dict[str, Any]]:
    _finished_pack()
    root = Path(tempfile.mkdtemp(prefix="gos-boot-", dir=private_root or "/tmp"))
    issuer = issuer_type()
    processes: list[subprocess.Popen[Any]] = []
    diagnostics = BootDiagnostics(root, processes)
    secret = uuid.uuid4().hex
    signer_key = uuid.uuid4().hex
    # AF_UNIX paths are capped at 107 bytes; a deep private root (a pytest
    # basetemp under a CI runner) overflows it, so the socket gets its own
    # short private directory.
    socket_dir = Path(tempfile.mkdtemp(prefix="eg-", dir="/tmp"))
    socket_path = socket_dir / "eg.sock"
    store = root / "store"
    store.mkdir()
    eg_log = (root / "eg.log").open("wb")
    gos_log_path = root / "arbora.log"
    gos_log = gos_log_path.open("wb")
    try:
        # Only process plumbing is inherited. Any Arbora setting in the parent
        # environment (for example one an earlier test projected into
        # os.environ) would override this stack's config.json, so none is.
        base_env = {
            key: value
            for key, value in os.environ.items()
            if key in _INHERITED_ENV or key.startswith(_INHERITED_ENV_PREFIXES)
        }
        # The interpreter's own scripts come first, so a console script the stack
        # starts (``ingest-worker``) is the one of the installed distribution, never
        # a stale copy elsewhere on the inherited PATH.
        base_env["PATH"] = os.pathsep.join(
            (str(Path(sys.executable).parent), base_env.get("PATH", ""))
        )
        eg_env = {
            **base_env,
            "GRAPH_SERVICE_AUTH_SECRET": secret,
            "MEDULLA_AUDIENCE": AUDIENCE,
            "MEDULLA_TENANT": TENANT,
            "MEDULLA_POLICY_VERSION": POLICY_VERSION,
            "MEDULLA_REQUIRE_OIDC": "false",
            "MEDULLA_SECURITY_STATE_DIR": str(root / "security"),
            # Arbora imports its own semantic packs as its process principal.
            "MEDULLA_CONNECTOR_PACK_IMPORTERS": f"*={PROCESS_SUBJECT}",
            "MEDULLA_SIGNER_KEYS_JSON": json.dumps(
                {
                    PROCESS_SUBJECT: {
                        "key": signer_key,
                        "allowed_roles": list(signer_grants),
                        "may_grant_system": True,
                    },
                }
            ),
            **engine_env,
        }
        processes.append(
            subprocess.Popen(
                [
                    _server_binary(),
                    "--socket-path",
                    str(socket_path),
                    "--persist-dir",
                    str(store),
                ],
                env=eg_env,
                stdout=eg_log,
                stderr=subprocess.STDOUT,
            )
        )

        def eg_up() -> bool:
            if processes[0].poll() is not None:
                raise AssertionError(
                    "medulla-server exited during startup\n"
                    + (root / "eg.log").read_text(errors="replace")[-4000:]
                )
            return socket_path.exists()

        with diagnostics.phase("engine_socket"):
            _wait(
                eg_up,
                timeout=BOOT_TIMEOUT_S,
                what="the medulla socket",
                logs=lambda: (root / "eg.log").read_text(errors="replace"),
            )

        # The operator's one provisioning step on a fresh engine: admit the
        # arbora process principal as the system identity, signing as itself.
        if boot_stage is not None:
            boot_stage("native_system_bootstrap")
        asyncio.run(_ADMIT[claim_tenant](socket_path, secret, signer_key))

        model_port = _free_port()
        model_requests = root / "model-requests.jsonl"
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("_boot_model.py")),
                    str(model_port),
                ],
                env={**base_env, "BOOT_MODEL_REQUESTS": str(model_requests)},
                stdout=eg_log,
                stderr=subprocess.STDOUT,
            )
        )
        _wait_for_model(processes[-1], model_port, root / "eg.log")
        config_dir = root / "config"
        config_dir.mkdir()
        (config_dir / "config.json").write_text(
            json.dumps(
                {
                    "GRAPH_SERVICE_ENDPOINTS": f"unix://{socket_path}",
                    "DEPLOYMENT_PROFILE": "single-node-prod",
                    "KG_AUTH_TOKEN_REF": "env://ARBORA_BOOT_PROCESS_TOKEN",
                    "AUTH_JWT_JWKS_URI": issuer.jwks_uri,
                    "AUTH_JWT_ISSUER": issuer.name,
                    "AUTH_JWT_AUDIENCE": AUDIENCE,
                    "KG_POLICY_VERSION": POLICY_VERSION,
                    "ENABLE_WEB_UI": "false",
                    "MESSAGING_INTAKE_ENABLED": "false",
                    "ACTION_POLICY_PATH": str(config_dir / "action_policy.json"),
                    # The connector and model fixtures listen on loopback.
                    "MCP_HTTP_ALLOWED_PRIVATE_HOSTS": "127.0.0.1",
                    "MODEL_HTTP_ALLOWED_PRIVATE_HOSTS": "127.0.0.1",
                    "CHAT_MODELS": json.dumps(
                        [
                            {
                                "id": "boot-model",
                                "base_url": f"http://127.0.0.1:{model_port}/v1",
                                "api_key_env": "ARBORA_BOOT_MODEL_KEY",
                                **MODEL_ENTRY,
                            }
                        ]
                    ),
                    **(extra_config or {}),
                }
            )
        )
        # The operator admits the fleet connector's pack import by policy; the
        # shipped default holds an unknown connector's import for approval.
        from arbora.access.action_policy import DEFAULT_POLICY, TIER_AUTO_NOTIFY
        from arbora.api.task_plan_schema import COMPONENT_ID, PURPOSE_ID

        policy = {
            **DEFAULT_POLICY,
            "rules": [
                # It also admits the one digest-bound task-plan schema
                # publication that start-up runs under the process authority.
                {"kind": PURPOSE_ID, "target": COMPONENT_ID, "tier": TIER_AUTO_NOTIFY},
                *(
                    {
                        "kind": "connector_pack_import",
                        "target": target,
                        "tier": TIER_AUTO_NOTIFY,
                    }
                    for target in (CONNECTOR, INGEST_CONNECTOR)
                ),
                *DEFAULT_POLICY["rules"],
            ],
        }
        policy_path = config_dir / "action_policy.json"
        policy_path.write_text(json.dumps(policy))
        port, connector_port, ingest_port = _free_ports(3)
        # The fixture connectors run as installed distributions (ARBORA-HOST-R037.1):
        # their wheels are built from the fixture scripts, unpacked into the stack's
        # site directory, and each connector starts from that site as its module.
        site = root / "site"
        site.mkdir()
        wheels = _build_fixture_wheels(root, FIXTURES)
        _install_fixture_wheels(wheels, site)
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "boot_echo_mcp",
                    str(connector_port),
                ],
                env={**base_env, "PYTHONPATH": str(site)},
                stdout=gos_log,
                stderr=subprocess.STDOUT,
            )
        )
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "boot_ingest_mcp",
                    str(ingest_port),
                ],
                env={**base_env, "PYTHONPATH": str(site)},
                stdout=gos_log,
                stderr=subprocess.STDOUT,
            )
        )
        connector_url = f"http://127.0.0.1:{connector_port}/mcp"
        (config_dir / "mcp_config.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        CONNECTOR: {
                            "url": connector_url,
                            "transport": "streamable-http",
                            # Arbora uses one login there; the tests sign in as many.
                            "readers": ["everybody"],
                            "writers": ["everybody"],
                        },
                        INGEST_CONNECTOR: {
                            "url": f"http://127.0.0.1:{ingest_port}/mcp",
                            "transport": "streamable-http",
                        },
                        **MORE_SERVERS,
                    }
                }
            )
        )
        token_roles = tuple(dict.fromkeys((*ROLES, *extra_token_roles)))
        process_token = issuer.token(
            PROCESS_SUBJECT,
            ttl=7200,
            roles=process_token_roles,
            email=process_token_email,
        )
        # The one identity broker: a client of a service principal distinct from the
        # process, holding exactly identity:authenticate. Arbora fetches its token.
        broker_secret = uuid.uuid4().hex
        issuer.clients[BROKER_SUBJECT] = (
            broker_secret,
            BROKER_SUBJECT,
            ("identity:authenticate",),
        )
        gos_env = {
            **base_env,
            "ARBORA_CONFIG_DIR": str(config_dir),
            "GRAPH_SERVICE_AUTH_SECRET": secret,
            "ARBORA_BOOT_PROCESS_TOKEN": process_token,
            "ARBORA_BOOT_BROKER_SECRET": broker_secret,
            "AUTH_APPROVAL_CLIENTS": json.dumps([PAGE_CLIENT]),
            "AUTH_PERSON_CLIENTS": json.dumps([PAGE_CLIENT]),
            **_SIGN_IN[claim_tenant],
            "IDENTITY_BROKER_CLIENT_ID": BROKER_SUBJECT,
            "IDENTITY_BROKER_CLIENT_SECRET_REF": "env://ARBORA_BOOT_BROKER_SECRET",
            "IDENTITY_BROKER_TOKEN_URL": issuer.token_url,
            "ARBORA_BOOT_MODEL_KEY": "boot-model-key",  # sanitizer:ignore - synthetic
            # The pack import is a non-heavy engine RPC (60 s client default);
            # on the shared CI pod, six workers contend for the engine's CPU
            # and the import can outrun that. Give the provision step its own
            # budget, still inside the 300 s subprocess cap below.
            "GRAPH_SERVICE_RPC_TIMEOUT": "240",
            "XDG_CONFIG_HOME": str(root / "xdg-config"),
            "XDG_DATA_HOME": str(root / "xdg-data"),
            "XDG_STATE_HOME": str(root / "xdg-state"),
            "XDG_CACHE_HOME": str(root / "xdg-cache"),
            "HOME": str(root),
            **(extra_env or {}),
        }
        bindir = str(Path(sys.executable).parent)
        served_url = f"http://127.0.0.1:{port}/mcp"
        fixture_up = partial(
            _wait,
            lambda: _listening(connector_port) and _listening(ingest_port),
            timeout=60,
            what="the connector fixture",
            logs=lambda: gos_log_path.read_text(errors="replace"),
        )
        prepare = {False: _provision_and_onboard, True: _wait_for_fixture}[empty_store]
        prepare(
            fixture_up,
            stage=boot_stage or (lambda _name: None),
            bindir=bindir,
            served_url=served_url,
            env=gos_env,
            record=lambda: _record_from_index(socket_path, secret, wheels),
        )
        _BROKER[claim_tenant](bindir, gos_env)
        wait_served = {False: _wait, True: _no_wait}[empty_store]
        if before_serve is not None:
            # Test-only private setup seam: no production authority override.
            before_serve(
                {
                    "socket_path": str(socket_path),
                    "secret": secret,
                    "signer_key": signer_key,
                    "issuer": issuer,
                    "process_token": process_token,
                    "root": root,
                    "config_dir": config_dir,
                    "env": gos_env,
                    "base_url": f"http://127.0.0.1:{port}",
                }
            )
        arbora_command = [
            *_arbora_entry(bindir),
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--auth-type",
            "jwt",
            "--token-jwks-uri",
            issuer.jwks_uri,
            "--token-issuer",
            issuer.name,
            "--token-audience",
            AUDIENCE,
        ]
        started = {"at": time.time()}
        processes.append(
            subprocess.Popen(
                arbora_command,
                env=gos_env,
                stdout=gos_log,
                stderr=subprocess.STDOUT,
            )
        )
        base_url = f"http://127.0.0.1:{port}"

        def gos_logs() -> str:
            engine = (root / "eg.log").read_text(errors="replace")
            engine_errors = "\n".join(
                line
                for line in engine.splitlines()
                if "ERROR" in line or "WARN" in line
            )
            return (
                gos_log_path.read_text(errors="replace")[-20000:]
                + "\n--- engine warnings ---\n"
                + engine_errors[-8000:]
            )

        def ready() -> bool:
            import httpx

            if processes[-1].poll() is not None:
                raise AssertionError(f"arbora exited during startup\n{gos_logs()}")
            try:
                return httpx.get(f"{base_url}/health", timeout=2).status_code == 200
            except httpx.HTTPError:
                return False

        wait_served(
            ready, timeout=BOOT_TIMEOUT_S, what="arbora readiness", logs=gos_logs
        )

        def serving() -> bool:
            """Liveness is not service: the fleet gateway binds once the catalog warms."""
            import httpx

            try:
                return (
                    httpx.get(f"{base_url}/health/ready", timeout=5).status_code == 200
                )
            except httpx.HTTPError:
                return False

        wait_served(
            serving, timeout=BOOT_TIMEOUT_S, what="arbora serving", logs=gos_logs
        )

        starts = [base_url]

        def require_these_starts() -> None:
            """A test that measures the start asks before arbora says anything."""

            def log() -> str:
                return gos_log_path.read_text(errors="replace")

            _wait(
                lambda: log().count("arbora runs from") >= len(starts),
                timeout=BOOT_TIMEOUT_S,
                what="the first line of arbora",
                logs=gos_logs,
            )
            require_this_arbora(log(), len(starts))

        require_these_starts()

        def restart_engine() -> None:
            """Reopen this fixture's same durable store, without re-enrollment."""
            command = processes[0].args
            _terminate(processes[0])
            processes[0] = subprocess.Popen(
                command, env=eg_env, stdout=eg_log, stderr=subprocess.STDOUT
            )

            def reopened() -> bool:
                if not eg_up():
                    return False
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    try:
                        probe.connect(str(socket_path))
                    except OSError:
                        return False
                    return True

            with diagnostics.phase("engine_restart_socket"):
                _wait(
                    reopened,
                    timeout=60,
                    what="the restarted medulla socket",
                    logs=lambda: (root / "eg.log").read_text(errors="replace"),
                )

        def restart_arbora(stop: Callable[[Any], None] = _terminate) -> None:
            """Stop and start the arbora process on the same engine and port."""
            stop(processes[-1])
            started["at"] = time.time()
            processes[-1] = subprocess.Popen(
                arbora_command,
                env=gos_env,
                stdout=gos_log,
                stderr=subprocess.STDOUT,
            )
            wait_served(
                ready,
                timeout=BOOT_TIMEOUT_S,
                what="arbora readiness after restart",
                logs=gos_logs,
            )
            starts.append(base_url)
            require_these_starts()

        def second_arbora(**changed: str) -> str:
            """Another arbora process on the same engine, as a second replica; its address."""
            other = _free_port()
            log_path = root / f"arbora-{other}.log"
            url = f"http://127.0.0.1:{other}"
            command = [
                str(other) if one == str(port) else one for one in arbora_command
            ]
            home = root / f"second-{other}"
            folders = ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "HOME")
            own = {name: str(home / name.lower()) for name in folders}
            for folder in own.values():
                Path(folder).mkdir(parents=True, mode=0o700)
            with log_path.open("wb") as log:
                second = subprocess.Popen(
                    command, env={**gos_env, **own, **changed}, stdout=log, stderr=log
                )
            # Not the last one: that is the process which ``restart_arbora`` replaces.
            processes.insert(1, second)
            _wait(
                partial(_is_serving, url, second),
                timeout=BOOT_TIMEOUT_S,
                what="the second arbora",
                logs=lambda: log_path.read_text(errors="replace")[-8000:],
            )
            require_this_arbora(log_path.read_text(errors="replace"))
            return url

        booted = {
            "second_arbora": second_arbora,
            "diagnostics": diagnostics,
            "model_requests": model_requests,
            "restart_engine": restart_engine,
            "restart_arbora": restart_arbora,
            "socket_path": str(socket_path),
            "secret": secret,
            "base_url": base_url,
            "config_dir": config_dir,
            "token": issuer.token(OPERATOR_SUBJECT, roles=token_roles),
            "foreign_token": issuer.token(
                OPERATOR_SUBJECT, roles=token_roles, tenant="foreign-boot"
            ),
            "service_token": issuer.token(
                PROCESS_SUBJECT, email=False, client=PROCESS_SUBJECT
            ),
            "token_roles": token_roles,
            "mint": issuer.token,
            "issuer_jwks_uri": issuer.jwks_uri,
            "logs": gos_logs,
            "log_path": gos_log_path,
            "arbora_exit": lambda: processes[-1].poll(),
            "arbora_started_at": lambda: started["at"],
        }
        # A served surface refuses an access token whose lifetime exceeds the
        # bearer profile's cap (ARBORA-IDENTITY-R017.3), and a module's tests
        # outlive one such token. This renewal point mints a fresh token every
        # _TOKEN_RENEWAL_S while the stack is up, so every request-time read
        # of stack["token"]/stack["foreign_token"] finds one inside its
        # lifetime.
        stop_renewal = threading.Event()

        def renew_tokens() -> None:
            while not stop_renewal.wait(_TOKEN_RENEWAL_S):
                issuer.fresh_tokens(booted)

        renewal = threading.Thread(
            target=renew_tokens, name="boot-token-renewal", daemon=True
        )
        renewal.start()
        try:
            yield booted
        finally:
            stop_renewal.set()
            renewal.join(timeout=5)
    finally:
        for process in reversed(processes):
            _terminate(process)
        eg_log.close()
        gos_log.close()
        issuer.close()
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(socket_dir, ignore_errors=True)


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _booted_stack() as booted:
        yield booted


def _post_op(
    stack: dict[str, Any], op_id: str, params: dict[str, Any], timeout: float = 30
) -> Any:
    import httpx

    with stack["diagnostics"].phase("http_operation"):
        response = httpx.post(
            f"{stack['base_url']}/api/v1/ops/{op_id}",
            json=params,
            headers={"Authorization": f"Bearer {stack['token']}"},
            timeout=timeout,
        )
    assert response.status_code == 200, (
        f"{op_id} answered {response.status_code}: {response.text}\n{stack['logs']()}"
    )
    return response.json()


def test_readiness_passes_against_the_real_engine(stack: dict[str, Any]) -> None:
    """/health/ready reaches 200: the engine probe is valid engine Cypher and
    the authorities this release does not serve do not gate it."""
    import httpx

    deadline = time.monotonic() + 90
    body: Any = None
    while time.monotonic() < deadline:
        response = httpx.get(f"{stack['base_url']}/health/ready", timeout=10)
        body = response.json()
        if response.status_code == 200:
            break
        time.sleep(2)
    assert body["status"] == "ready", f"{body}\n{stack['logs']()}"


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
def test_the_seeded_approval_rules_land_in_the_real_engine(
    stack: dict[str, Any],
) -> None:
    """Every declared gated rule and marker is in the engine, and readiness says so."""
    import re

    import httpx

    from arbora.api.invoke.approval_rules import _marker_id, default_rules
    from arbora.api.ops.registry_factory import get_registry

    declared = default_rules(TENANT, list(get_registry()))
    want_rules = {node_id for node_id, _ in declared}
    want_markers = {
        _marker_id(TENANT, props["approvalActionKind"]) for _, props in declared
    }
    assert want_rules, "the registry declares no gated operation"

    def _ids(label: str, prefix: str) -> set[str]:
        answer = asyncio.run(_process_rows(stack, label, len(want_rules) + 50))
        return set(re.findall(re.escape(prefix) + r"[A-Za-z0-9_.:\-]+", str(answer)))

    rules = _ids("ApprovalRule", "approval-rule:default:")
    markers = _ids("ApprovalRuleSeed", _marker_id(TENANT, ""))
    assert rules >= want_rules, sorted(want_rules - rules)[:10]
    assert markers >= want_markers, sorted(want_markers - markers)[:10]

    body = httpx.get(f"{stack['base_url']}/health/ready", timeout=10).json()
    assert body.get("approval_seed") == "seeded", body


def test_a_service_principal_token_is_a_verified_caller(
    stack: dict[str, Any],
) -> None:
    """A no-email (client-credentials) token is a service caller, not refused."""
    import httpx

    response = httpx.post(
        f"{stack['base_url']}/api/v1/ops/query.uql",
        json={"text": "MATCH (:BootProbe) |> LIMIT 1"},
        headers={"Authorization": f"Bearer {stack['service_token']}"},
        timeout=30,
    )
    assert response.status_code == 200, f"{response.text}\n{stack['logs']()}"
    assert response.json()["ok"] is True


@pytest.mark.spec("ARBORA-HOST-R024")
def test_http_serves_uql_and_an_eg_operation(stack: dict[str, Any]) -> None:
    uql = _post_op(stack, "query.uql", {"text": "MATCH (:BootProbe) |> LIMIT 5"})
    assert uql["ok"] is True, uql

    nodes = _post_op(
        stack, "eg.graph.GetNodesByLabel", {"label": "BootProbe", "limit": 5}
    )
    assert nodes["ok"] is True, nodes


async def _mcp_session(stack: dict[str, Any]) -> Any:
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    return Client(
        StreamableHttpTransport(
            f"{stack['base_url']}/mcp",
            headers={"Authorization": f"Bearer {stack['token']}"},
        )
    )


def _structured(result: Any) -> dict[str, Any]:
    data = getattr(result, "structured_content", None)
    if data is None:
        data = json.loads(result.content[0].text)
    return data


@pytest.mark.spec("ARBORA-HOST-R024")
async def test_mcp_lists_finds_and_asks_an_eg_operation(
    stack: dict[str, Any],
) -> None:
    async with await _mcp_session(stack) as client:
        names = {tool.name for tool in await client.list_tools()}
        assert {"ask", "find", "act", "manage", "write", "why"} <= names, names

        found = _structured(
            await client.call_tool("find", {"intent": "GetNodesByLabel graph"})
        )
        assert found["ok"] is True, found
        listed = json.dumps(found["result"])
        assert "eg.graph.GetNodesByLabel" in listed, listed[:2000]

        asked = _structured(
            await client.call_tool(
                "ask",
                {
                    "op": "eg.graph.GetNodesByLabel",
                    "params": {"label": "BootProbe", "limit": 5},
                },
            )
        )
        assert asked["ok"] is True, f"{asked}\n{stack['logs']()}"


async def test_mcp_find_returns_the_connector_tool(stack: dict[str, Any]) -> None:
    """An onboarded connector's tool is discoverable through ``find``."""
    async with await _mcp_session(stack) as client:
        found = _structured(
            await client.call_tool("find", {"intent": "echo the given text"})
        )
        assert found["ok"] is True, found
        tools = [
            item
            for item in found["result"]["items"]
            if item.get("kind") == "fleet" and item.get("server") == CONNECTOR
        ]
        assert [item["name"] for item in tools] == ["echo", "send_message"], (
            f"{found}\n{stack['logs']()}"
        )


def _person_id(stack: dict[str, Any], subject: str) -> str:
    """The id that the directory gave to ``subject``; records and audit entries use it."""
    return asyncio.run(_linked_person(stack, subject))


async def _linked_person(stack: dict[str, Any], subject: str) -> str:
    from arbora.identity.engine_admin import EngineIdentityAdmin

    request = {"idp_id": IDP_ID, "subject": subject}
    async with _process_client(stack, ("identity:admin",)) as (client, claims):
        found = await EngineIdentityAdmin(graph=TENANT_GRAPH).identity(
            client, claims, "idp", "resolve_link", request, expect="linked_principal"
        )
    assert found.get("principal_id"), f"{subject} never signed in"
    return str(found["principal_id"])


def _as_process(stack: dict[str, Any]) -> dict[str, Any]:
    """The stack for a caller that is the process itself, a service with its own name."""
    token = stack["mint"](
        PROCESS_SUBJECT,
        roles=stack["token_roles"],
        email=False,
        client=PROCESS_SUBJECT,
    )
    return {**stack, "token": token}


@contextlib.asynccontextmanager
async def _process_client(
    stack: dict[str, Any], scopes: Iterable[str]
) -> AsyncIterator[tuple[Any, dict[str, Any]]]:
    """A connection to the engine as the process, with its claims."""
    from medulla import MedullaClient

    claims = {
        "principal": PROCESS_SUBJECT,
        "tenant": TENANT,
        "audience": AUDIENCE,
        "agent_id": PROCESS_SUBJECT,
        "roles": list(scopes),
        "scopes": list(scopes),
        "policy_version": POLICY_VERSION,
        "delegation": [],
    }
    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context=claims,
    )
    try:
        yield client, claims
    finally:
        await client.close()


async def _process_rows(stack: dict[str, Any], label: str, limit: int) -> Any:
    """The rows of ``label`` in the tenant graph as the engine shows them to the process.

    Nobody owns what the host writes for itself, or what a connector brings in without
    saying who may read it, and the engine shows such rows to no person.
    """
    async with _process_client(stack, ROLES) as (client, _claims):
        return await client.call("GetNodesByLabel", {"label": label, "limit": limit})


async def _effect_items(stack: dict[str, Any]) -> list[dict[str, Any]]:
    """The governed effects EG holds on the control graph, read from EG itself."""
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name="__control__",
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": list(ROLES),
            "scopes": list(ROLES),
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        page = await client.work_items.list(tenant=TENANT, kind="arbora.effect")
    finally:
        await client.close()
    return list(page["items"])


async def test_mcp_act_calls_the_connector_tool(stack: dict[str, Any]) -> None:
    """``act(op='fleet.call')`` reaches the connector through the gateway."""
    async with await _mcp_session(stack) as client:
        called = _structured(
            await client.call_tool(
                "act",
                {
                    "op": "fleet.call",
                    "params": {
                        "server": CONNECTOR,
                        "tool": "echo",
                        "arguments": {"text": "boot"},
                    },
                    "execute": True,
                    "idempotency_key": f"boot-echo-{uuid.uuid4().hex[:8]}",
                },
            )
        )
        assert called["ok"] is True, f"{called}\n{stack['logs']()}"
        assert "echo:boot" in json.dumps(called["result"]), called

    # The effect is recorded in EG: one terminal WorkItem says that the call ran. A
    # connector can answer with a secret, so its answer is not kept (ARBORA-OPS-R918.28).
    effect = await _effect_items(stack)
    assert [item["status"] for item in effect] == ["succeeded"], effect
    kept = json.loads(effect[0]["metadata"]["outcome"])
    answer = (kept["code"], kept["value"]["already_done"], "echo:boot" in str(effect))
    assert answer == ("OK", True, False), effect


@pytest.mark.spec(
    "ARBORA-OPS-R021.4.5.1.2", "ARBORA-OPS-R021.4.7", "ARBORA-OPS-R021.4.8.1"
)
def test_native_current_plan_lifecycle_uses_installed_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The released EG lifecycle carries one native submit/claim into the
    admitted publication and reads it through the real HTTP/MCP serving root.
    Replayed events below are controlled durable fixtures, not an AU run.

    The extra work scopes belong only to this ephemeral issuer/token. The
    production process role declaration remains the least privilege fixture
    used by the rest of the boot suite.
    """
    from types import SimpleNamespace

    from medulla import MedullaClient
    from scion_sdk.current_plan import PlanItem

    from arbora import current_plan_publication, work_items
    from arbora.a2a.authority import WorkItemA2AAuthority
    from arbora.api.invoke.pipeline import invoke
    from arbora.api.mcp.caller import caller_from_session
    from arbora.api.registry import Surface
    from arbora.epistemic import ConnectClient, EpistemicClientPool
    from arbora.mcp_server.current_plan_reader import NativeCurrentPlanReader
    from arbora.mcp_server.served_engine import ServedEngine
    from arbora.mcp_server.served_invocation import (
        compose_served_invocation,
        refused_fleet_effect,
    )
    from arbora.security.operation_result import OpResult
    from arbora.security.request_identity import (
        actor_from_bearer_token,
        mint_graph_session,
    )
    from arbora.security.session import use_session
    from arbora.semantic_provisioning import CONTROL_GRAPH

    with _booted_stack(
        extra_token_roles=("work:read", "work:write"),
    ) as stack:
        monkeypatch.setenv("AUTH_JWT_JWKS_URI", str(stack["issuer_jwks_uri"]))
        monkeypatch.setenv("AUTH_JWT_ISSUER", str(ISSUER))
        monkeypatch.setenv("AUTH_JWT_AUDIENCE", str(AUDIENCE))
        monkeypatch.setenv("KG_POLICY_VERSION", str(POLICY_VERSION))
        actor = asyncio.run(
            actor_from_bearer_token(stack["token"], keys=JwksCache(RuntimeConfig()))
        )
        session = mint_graph_session(actor, RuntimeConfig()).with_graph(CONTROL_GRAPH)
        pool = EpistemicClientPool(
            cast(ConnectClient, MedullaClient.connect),
            socket_path=stack["socket_path"],
            auth_secret=stack["secret"],
        )
        engine = ServedEngine(pool, door_session=lambda: session)
        invocation = compose_served_invocation(
            config=RuntimeConfig(),
            keys=JwksCache(RuntimeConfig()),
            pool=pool,
            graph=CONTROL_GRAPH,
            process_session=lambda: session,
            action_policies=ActionPolicies(),
            bindings={"current_plan_reader": NativeCurrentPlanReader()},
            fleet_effect=refused_fleet_effect,
        )
        run_id = f"native-current-plan-{uuid.uuid4().hex}"

        async def exercise() -> None:
            with use_session(session):
                item_id, created = work_items.submit_work_item_atomic(
                    engine,
                    kind="orchestrator_task",
                    queue="orchestrator_task",
                    resource_class="agent_dispatch",
                    tenant=TENANT,
                    run_id=run_id,
                    idempotency_key=run_id,
                    payload_ref=run_id,
                    description="installed current-plan lifecycle acceptance",
                    created_by=PROCESS_SUBJECT,
                    metadata={
                        "a2a_schema": "arbora-a2a-unary-v1",
                        "a2a_owner_ref": WorkItemA2AAuthority._owner_ref(session),
                        "a2a_run_id": run_id,
                    },
                )
                assert created is True
                claim = work_items.claim_specific(
                    engine,
                    item_id,
                    token=f"native-current-plan-worker:{run_id}",
                    lease_ttl_s=600,
                )
                assert claim is not None
                request = SimpleNamespace(
                    run_id=run_id,
                    metadata={"session": session},
                )
                with current_plan_publication.bind_admitted_claim(
                    engine,
                    session=session,
                    run_id=run_id,
                    work_item_id=item_id,
                    claim=claim,
                    hosted_invocation=invocation,
                    owner_graph=CONTROL_GRAPH,
                ):
                    async with current_plan_publication.publication_scope(
                        request
                    ) as publisher:
                        assert publisher is not None
                        await publisher.publish(0, ())
                        await publisher.publish(
                            1,
                            (PlanItem(text="inspect", status="in_progress"),),
                        )

                caller = caller_from_session(
                    session,
                    credential_kind="session",
                    request_id=f"current-plan-read:{run_id}",
                )
                result = await invoke(
                    "runs.current_plan",
                    {"run_id": run_id},
                    caller,
                    Surface.HTTP,
                    services=invocation.services,
                )
                assert isinstance(result, OpResult), result
                assert result.code == "OK", result
                value = result.value["value"]
                assert value["availability"] == "available"
                assert value["snapshot"]["run_id"] == run_id
                assert value["snapshot"]["items"] == [
                    {"text": "inspect", "status": "in_progress"}
                ]
                # Replay is stored on the caller graph, as in the served run.
                with use_session(session.with_graph(TENANT_GRAPH)):
                    _seed_native_read_events(engine, run_id)
                await _check_served_native_reads(_as_process(stack), run_id, item_id)
                assert (
                    work_items.commit_result(
                        engine,
                        item_id,
                        claim,
                        outcome="succeeded",
                        result_ref=f"run:{run_id}",
                    )
                    == "committed"
                )
                completed = await _read_native_surfaces(
                    _as_process(stack),
                    {"runs.get": {"run_id": run_id, "task_id": item_id}},
                )
                assert completed["runs.get"]["status"] == "completed", completed
            await pool.close()

        try:
            asyncio.run(exercise())
        except Exception as exc:
            raise AssertionError(
                "native current-plan lifecycle failed\n" + stack["logs"]()
            ) from exc


def _seed_native_read_events(engine: Any, run_id: str) -> None:
    """Records written as the served host writes them; no producer or plan claim."""
    for sequence, kind in enumerate(
        ("run_started", "public_summary", "graph_complete"), 1
    ):
        event_id = f"{run_id}:{sequence}"
        event = {
            "run_id": run_id,
            "event_id": event_id,
            "sequence": sequence,
            "type": kind,
            "summary": "Checked the installed read boundary",
            "reasoning": "PRIVATE READ FIXTURE",
        }
        assert engine.create_run_record(
            f"runevent:{event_id}",
            "RunEvent",
            {
                "run_id": run_id,
                "sequence": sequence,
                "event_id": event_id,
                "event_type": kind,
                "payload": json.dumps(event),
            },
        )


async def _paced_native_read(
    client: Any,
    operation: str,
    params: dict[str, Any],
    *,
    raise_on_error: bool = True,
) -> Any:
    # The installed MCP middleware allows 10 requests/s with a burst of 20,
    # including session handshakes. Keep this read journey at <=5 calls/s
    # without changing the production budget or retrying a refused request.
    await asyncio.sleep(0.2)
    return await client.call_tool(
        "ask", {"op": operation, "params": params}, raise_on_error=raise_on_error
    )


async def _read_native_surfaces(
    stack: dict[str, Any], requests: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Every call enters the installed process; no injected read bindings."""
    values = {}
    async with await _mcp_session(stack) as client:
        for operation, params in requests.items():
            http = await asyncio.to_thread(_post_op, stack, operation, params)
            mcp = _structured(await _paced_native_read(client, operation, params))
            assert http["ok"] is True and mcp["ok"] is True, (http, mcp)
            assert http["result"] == mcp["result"], (http, mcp)
            values[operation] = http["result"]["value"]
    return values


async def _check_served_native_reads(
    stack: dict[str, Any], run_id: str, item_id: str
) -> None:
    pair = {"run_id": run_id, "task_id": item_id}
    requests: dict[str, dict[str, Any]] = {
        "runs.current_plan": {"run_id": run_id},
        "runs.get": pair,
        "runs.events": {**pair, "limit": 2},
        "runs.execution_graph": {**pair, "schema_version": "arbora-execution-graph-v1"},
    }
    first = await _read_native_surfaces(stack, requests)
    assert first["runs.current_plan"]["availability"] == "available", first
    assert first["runs.current_plan"]["snapshot"]["items"] == [
        {"text": "inspect", "status": "in_progress"}
    ]
    assert first["runs.get"]["status"] == "running", first
    assert first["runs.get"]["public_summary"] == {"availability": "unavailable"}
    assert first["runs.get"]["task_plan"] == {"availability": "unavailable"}
    page = first["runs.events"]
    assert page["availability"] == "available" and page["has_more"] is True, page
    assert [event["sequence"] for event in page["events"]] == [1, 2]
    assert page["events"][1]["payload"] == {
        "summary": "Checked the installed read boundary"
    }
    assert "PRIVATE" not in json.dumps(first)
    assert first["runs.execution_graph"]["availability"] == "unavailable"
    # A fresh MCP session must return the identical persisted projection.
    assert await _read_native_surfaces(stack, requests) == first
    resumed = await _read_native_surfaces(
        stack, {"runs.events": {**pair, "after": page["next_after"]}}
    )
    tail = resumed["runs.events"]
    assert [event["sequence"] for event in tail["events"]] == [3]
    assert tail["terminal"] is True and tail["has_more"] is False
    await _check_foreign_native_reads(stack, requests)


def _assert_native_read_refusal(value: dict[str, Any]) -> None:
    """A broken backend or unknown operation is not isolation evidence."""
    if value.get("ok") is True:
        assert value["result"]["value"]["availability"] == "unavailable", value
    else:
        assert value.get("ok") is False, value
        assert value["error"]["code"] in {
            "UNAUTHENTICATED",
            "ACCESS_DENIED",
            "SUBJECT_ACCESS_DENIED",
            "PRINCIPAL_NOT_ALLOWED",
            "SCOPE_REQUIRED",
            "POLICY_DENIED",
            "TENANT_DENIED",
        }, value
    _assert_no_native_read_payload(json.dumps(value))


def _assert_no_native_read_payload(encoded: str) -> None:
    assert "Checked the installed read boundary" not in encoded
    assert '"text": "inspect"' not in encoded
    assert "PRIVATE" not in encoded


async def _check_foreign_native_reads(
    stack: dict[str, Any], requests: dict[str, dict[str, Any]]
) -> None:
    import httpx

    foreign = {**stack, "token": stack["foreign_token"]}
    async with httpx.AsyncClient() as http:
        for operation, params in requests.items():
            response = await http.post(
                f"{stack['base_url']}/api/v1/ops/{operation}",
                json=params,
                headers={"Authorization": f"Bearer {foreign['token']}"},
                timeout=30,
            )
            assert response.status_code in (200, 401, 403), response.text
            _assert_no_native_read_payload(response.text)
            value = response.json()
            # HTTP middleware may reject authentication before an op envelope.
            if response.status_code == 200 or "ok" in value:
                _assert_native_read_refusal(value)
    await _check_foreign_native_mcp(foreign, requests)


async def _check_foreign_read(
    client: Any, operation: str, params: dict[str, Any]
) -> None:
    from mcp.shared.exceptions import MCPError

    try:
        answer = await _paced_native_read(
            client, operation, params, raise_on_error=False
        )
    except MCPError as refused:
        # The door names a person before the call; it refuses the whole request.
        assert "another organisation" in str(refused), refused
        _assert_no_native_read_payload(str(refused))
        return
    _assert_native_read_refusal(_structured(answer))


async def _check_foreign_native_mcp(
    foreign: dict[str, Any], requests: dict[str, dict[str, Any]]
) -> None:
    import httpx2

    async with contextlib.AsyncExitStack() as contexts:
        try:
            client = await contexts.enter_async_context(await _mcp_session(foreign))
        except httpx2.HTTPStatusError as exc:
            # Locked FastMCP 4.1 passes httpx2.HTTPStatusError through its
            # _connection_failure boundary. Only handshake 401/403 qualifies;
            # timeouts, connection failures and server errors must fail this test.
            assert exc.response.status_code in (401, 403), exc.response
            await exc.response.aread()
            _assert_no_native_read_payload(exc.response.text)
            return
        for operation, params in requests.items():
            await _check_foreign_read(client, operation, params)


def _post_op_keyed(
    stack: dict[str, Any], op_id: str, params: dict[str, Any], **headers: str
) -> Any:
    """One write of a cold engine: preview, confirm with the plan, execute once.

    A fresh engine has no clean outcome of the action class, so its autonomy
    verdict requires confirmation (ARBORA-OPS-R867.2): the preview answers
    ``CONFIRMATION_REQUIRED`` with a ``plan_ref`` and the plan then executes.
    """
    import httpx

    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    auth = {"Authorization": f"Bearer {stack['token']}"}
    body = {**params, "require_plan": True}
    preview = httpx.post(url, json=body, headers=auth, timeout=120)
    assert preview.status_code == 428, (
        f"{op_id} preview answered {preview.status_code}: {preview.text}"
    )
    plan_ref = preview.json()["error"]["details"]["plan_ref"]
    response = httpx.post(
        url,
        json=body,
        headers={
            **auth,
            "Idempotency-Key": f"boot-{uuid.uuid4().hex[:12]}",
            "Arbora-Plan-Ref": plan_ref,
            **headers,
        },
        timeout=120,
    )
    assert response.status_code == 200, (
        f"{op_id} answered {response.status_code}: {response.text}\n{stack['logs']()}"
    )
    return response.json()


@pytest.mark.spec("ARBORA-A2A-R002.2.3.2")
def test_a_tool_task_put_into_the_queue_directly_is_never_run(
    stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine takes the item (``SubmitWorkItem``); no worker of arbora touches it.

    The item is complete and submitted under arbora's own principal, so a worker could
    read its request: only the missing worker keeps it as it is.
    """
    from arbora import work_items
    from arbora.a2a.tool_task import ToolTaskRequest, tool_task_work_item_id
    from arbora.a2a.tool_task_requests import EgToolTaskRequestStore
    from arbora.security.session import use_session

    session, engine = _process_engine(stack, monkeypatch)
    request = ToolTaskRequest(
        operation_id="query.uql",
        parameters_json='{"text":"MATCH (:BootProbe) |> LIMIT 1"}',
        principal=session.actor.actor_id,
        tenant=session.tenant,
        session_id="session-direct",
        authority_ref="delegation:none",
        policy_revision="p1",
        registry_digest="a" * 64,
    )
    job = f"direct-{uuid.uuid4().hex[:12]}"
    item_id = tool_task_work_item_id(job)
    with use_session(session):
        EgToolTaskRequestStore(engine).store(job, request)
        before = work_items.get_work_item(engine, item_id)
        # The worker would look every two seconds.
        time.sleep(8)
        after = work_items.get_work_item(engine, item_id)
    assert before is not None
    assert before["status"] == "ready"
    assert after == before


async def _pack_status(stack: dict[str, Any], connector: str) -> Any:
    """The engine's ConnectorPack status for ``connector`` (diagnostics)."""
    from medulla import MedullaClient
    from medulla.generated.connector_pack import ConnectorPackStatusRequest
    from medulla.generated.storage import send_connector_pack_status

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": list(ROLES),
            "scopes": list(ROLES),
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        return await send_connector_pack_status(
            client,
            ConnectorPackStatusRequest(connector=connector, tenant_id=TENANT),
            TENANT_GRAPH,
        )
    finally:
        await client.close()


async def _held_lease(stack: dict[str, Any], session: Any, lease_id: str) -> Any:
    """The item as the engine holds it, read with the process identity."""
    from medulla import MedullaClient

    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": list(ROLES),
            "scopes": list(ROLES),
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        return await client.control_leases.get(tenant=session.tenant, lease_id=lease_id)
    finally:
        await client.close()


def _process_engine(
    stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Any]:
    """The verified session of the serving process and its client of the real engine."""
    from medulla import MedullaClient

    from arbora.epistemic import ConnectClient, EpistemicClientPool
    from arbora.mcp_server.served_engine import ServedEngine
    from arbora.security.request_identity import (
        actor_from_bearer_token,
        mint_graph_session,
    )

    monkeypatch.setenv("AUTH_JWT_JWKS_URI", str(stack["issuer_jwks_uri"]))
    monkeypatch.setenv("AUTH_JWT_ISSUER", str(ISSUER))
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", str(AUDIENCE))
    monkeypatch.setenv("KG_POLICY_VERSION", str(POLICY_VERSION))
    monkeypatch.delenv("ACTION_POLICY_PATH", raising=False)
    session = mint_graph_session(
        asyncio.run(
            actor_from_bearer_token(stack["token"], keys=JwksCache(RuntimeConfig()))
        ),
        RuntimeConfig(),
    )
    engine = ServedEngine(
        EpistemicClientPool(
            cast(ConnectClient, MedullaClient.connect),
            socket_path=stack["socket_path"],
            auth_secret=stack["secret"],
        ),
        # Every host knows the session of its own process.
        door_session=lambda: session,
    )
    return session, engine


@pytest.mark.spec("ARBORA-IDENTITY-R019.8")
def test_a_held_pack_import_queues_an_approval_lease(
    stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A held connector-pack import waits for approval; it does not fail.

    The installed engine refuses a generic ``ActionApproval`` node write
    (native record authority), so the action policy must file the approval as
    an ``action.approval`` control lease under the process identity.
    """
    from arbora.access.action_policy import DECISION_QUEUE, ActionRequest
    from arbora.mcp_server.action_approval_binding import one_shot_action_policies
    from arbora.security.session import use_session

    session, engine = _process_engine(stack, monkeypatch)
    # Not in the shipped default's unattended list: the import is held.
    request = ActionRequest(
        kind="connector_pack_import",
        target=f"held-connector-{uuid.uuid4().hex[:8]}",
        params={"tenant_id": TENANT},
        source="arbora",
        reason="authorize semantic connector-pack provisioning",
        actor_id=PROCESS_SUBJECT,
    )
    with use_session(session):
        policies = one_shot_action_policies(session, engine.pool, RuntimeConfig())
        policy = policies.for_engine(engine)
        held = policy.decide(request)
        again = policy.decide(request)
        lease = asyncio.run(_held_lease(stack, session, str(held.approval_id)))

    assert held.decision == DECISION_QUEUE, (held.reason, stack["logs"]())
    assert str(held.approval_id).startswith("action_approval:"), held
    assert again.approval_id == held.approval_id
    assert lease is not None
    assert (lease["kind"], lease["status"]) == ("action.approval", "active")
    assert lease["grant"]["request_digest"] == request.digest()
    assert lease["grant"]["target"] == request.target
    assert lease["grant"]["kind"] == "connector_pack_import"


@pytest.mark.spec("ARBORA-OPS-R020.6.6")
def test_ingest_sources_list_sync_status(stack: dict[str, Any]) -> None:
    """A declared connector source lists, syncs as a WorkItem, and lands in EG."""
    source_id = f"{INGEST_CONNECTOR}/items"
    listed = _post_op(stack, "ingest.sources.list", {})
    assert listed["ok"] is True, listed
    sources = {s["source_id"]: s for s in listed["result"]["value"]["sources"]}
    assert sources[source_id]["record_type"] == "FixtureItem", listed

    synced = _post_op_keyed(
        stack, "ingest.sources.sync", {"source_id": source_id, "mode": "full"}
    )
    assert synced["ok"] is True, synced
    receipt = synced["result"]["value"]
    status = _post_op(stack, "ingest.sources.status", {"source_id": source_id})
    record = status["result"]["value"]
    if record.get("sync_reason") is not None:
        raise AssertionError(f"{record}\n{stack['logs']()}")
    assert record["last_job_id"] == receipt["job_id"], (status, stack["logs"]())
    assert receipt["status"] == "completed", (receipt, record, stack["logs"]())
    assert record["records"] == 3, record

    # Records land as the declared mapping's ontology class, each pointing
    # back at the connector's FixtureItem mapping.
    nodes = asyncio.run(_process_rows(stack, "Document", 10))
    # The pinned engine addresses node properties by their full core
    # namespace IRI, not a short name.
    core = "https://knuckles-team.github.io/ontology/core#"
    mapped = {
        props[f"{core}sourceRecordId"]
        for _node_id, props in nodes
        if props.get(f"{core}sourceMappingReference")
        == f"connector:{INGEST_CONNECTOR}#mappings/FixtureItem"
    }
    assert mapped == {"item-1", "item-2", "item-3"}, str(nodes)[:3000]


# ── A2A: the TUI's transport ─────────────────────────────────────────────────


def _a2a(stack: dict[str, Any], method: str, params: dict[str, Any], token: str):
    import httpx

    key = uuid.uuid4().hex
    return httpx.post(
        f"{stack['base_url']}/a2a",
        json={"jsonrpc": "2.0", "id": method, "method": method, "params": params},
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key},
        timeout=120,
    )


def _boot_message(text: str) -> dict[str, Any]:
    return {
        "kind": "message",
        "role": "user",
        "parts": [{"kind": "text", "text": text}],
        "messageId": uuid.uuid4().hex,
        "contextId": f"tui-{uuid.uuid4().hex}",
    }


@pytest.mark.spec("ARBORA-OPS-R001")
def test_a2a_answers_a_rejected_bearer_with_401(stack: dict[str, Any]) -> None:
    """0.1.5: an expired or wrongly signed bearer made /a2a and its card 500.

    The TUI then reported an empty "A2A stream failed" instead of the refusal.
    """
    import httpx

    # The card is public, so a broken token does not matter for it.
    card = httpx.get(
        f"{stack['base_url']}/.well-known/agent-card.json",
        headers={"Authorization": "Bearer not-a-valid-token"},
        timeout=30,
    )
    assert card.status_code == 200, card.text
    send = _a2a(
        stack, "message/send", {"message": _boot_message("hi")}, "not-a-valid-token"
    )
    assert send.status_code == 401, send.text
    assert send.json()["error"]["data"]["error"]["code"] == "UNAUTHENTICATED"


@pytest.mark.spec("ARBORA-A2A-R014", "ARBORA-A2A-R001.4.1")
def test_message_stream_serves_the_run_as_an_event_stream(
    stack: dict[str, Any],
) -> None:
    """The card advertises streaming because the event log is wired (A2A-R014)."""
    response = _a2a(
        stack, "message/stream", {"message": _boot_message("hi")}, stack["token"]
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert events, response.text
    assert events[0]["result"]["kind"] == "task"
    assert all("error" not in event for event in events), response.text


@pytest.mark.spec("ARBORA-A2A-R042.2")
def test_a_waiting_message_send_answers_with_the_reply(stack: dict[str, Any]) -> None:
    """Without a stream the same message gives the same task and its text."""
    token = stack["token"]
    prompt = f"waited-{uuid.uuid4().hex}"
    response = _a2a(stack, "message/send", {"message": _boot_message(prompt)}, token)
    assert response.status_code == 200, f"{response.text}\n{stack['logs']()}"
    task = response.json()["result"]
    assert task["status"]["state"] == "completed", stack["logs"]()
    assert "example.org/arbora-boot" in response.text, stack["logs"]()
    read = _a2a(stack, "tasks/get", {"id": task["id"]}, token).json()["result"]
    assert read["artifacts"] == task["artifacts"]


@pytest.mark.spec("ARBORA-OPS-R001")
def test_the_tui_headless_prompt_completes(stack: dict[str, Any]) -> None:
    """The installed test dependency completes its headless prompt end to end."""
    exe = shutil.which("tuig", path=str(Path(sys.executable).parent))
    assert exe is not None, "install the locked Tuig test extra for TUI acceptance"
    env = {
        **{k: v for k, v in os.environ.items() if k in _INHERITED_ENV},
        "AGENT_URL": stack["base_url"],
        "AGENT_BEARER_TOKEN": stack["token"],
        "HOME": tempfile.mkdtemp(prefix="tui-home-"),
    }
    done = subprocess.run(
        [exe, "--headless", "--prompt", "hello"],
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}\n{stack['logs']()}"
    assert "https://example.org/arbora-boot" in done.stdout
