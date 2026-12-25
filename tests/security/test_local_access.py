"""In the mode without sign-in only the secret or arbora's own page is the person."""

from __future__ import annotations

import ast
import contextlib
import json
import os
import pty
import re
import stat
import subprocess
import sys
import time
from argparse import Namespace
from pathlib import Path

import pytest

from arbora.api.errors import _approval_details
from arbora.api.refusal_shapes import SENTENCE
from arbora.mcp_server.backing import server_parser
from arbora.security import anonymous, local_exchange, local_open
from arbora.security.local_access import (
    CODE_TTL_S,
    LocalAccess,
    LocalSecretRequired,
    issue_code,
    secret_for,
    served_pages,
)
from arbora.security.run_rights import without_approvals

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R004.1")

PORT = 8000
HOST = "127.0.0.1:8000"
ORIGIN = "http://127.0.0.1:8000"
ARBORA = Path(anonymous.__file__).parents[1]


@pytest.fixture
def access(monkeypatch, tmp_path):
    holder = LocalAccess(PORT, tmp_path / "access")
    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "none")
    monkeypatch.setattr(anonymous, "_ACCESS", holder)
    return holder


def _scope(method="POST", path="/mcp", **headers):
    pairs = {"host": HOST} | {k.replace("_", "-"): v for k, v in headers.items()}
    return {
        "type": "http",
        "scheme": "http",
        "method": method,
        "path": path,
        "client": ("127.0.0.1", 50000),
        "headers": [(k.encode(), v.encode()) for k, v in pairs.items()],
    }


def _bearer(holder):
    return f"Bearer {holder.secret_path.read_text()}"


@pytest.mark.parametrize(
    "headers", [{}, {"authorization": "Bearer wrong"}, {"x_arbora_page_session": "no"}]
)
def test_a_loopback_address_alone_is_nobody(access, headers):
    scope = _scope(**headers)
    scope[anonymous.ADMISSION_KEY] = "page"

    with pytest.raises(LocalSecretRequired):
        anonymous.validate_request(scope)

    assert anonymous.ADMISSION_KEY not in scope


def test_the_secret_admits_and_says_how(access):
    scope = _scope(authorization=_bearer(access))
    scope[anonymous.ADMISSION_KEY] = "page"

    assert anonymous.validate_request(scope) == "secret"
    assert scope[anonymous.ADMISSION_KEY] == "secret"


def test_liveness_needs_no_secret(access):
    for path in ("/health", "/health/ready"):
        assert anonymous.validate_request(_scope("GET", path)) == "open"
    with pytest.raises(LocalSecretRequired):
        anonymous.validate_request(_scope("GET", "/health/subsystems"))
    with pytest.raises(LocalSecretRequired):
        anonymous.validate_request(_scope("POST", "/health"))


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "http://127.0.0.1:9999"},
        {"origin": "null"},
        {"sec_fetch_site": "cross-site"},
        {"sec_fetch_site": "same-site"},
        {"host": "evil.example"},
    ],
)
def test_another_site_is_refused_even_with_the_secret(access, headers):
    with pytest.raises(PermissionError) as refused:
        anonymous.validate_request(_scope(authorization=_bearer(access), **headers))

    assert not isinstance(refused.value, LocalSecretRequired)


def test_a_code_works_once_and_only_for_a_while(access, tmp_path):
    code = issue_code(PORT, tmp_path / "access")
    session = access.redeem(code)
    scope = _scope(origin=ORIGIN, x_arbora_page_session=session)

    assert anonymous.validate_request(scope) == "page"
    with pytest.raises(LocalSecretRequired):
        access.redeem(code)

    late = issue_code(PORT, tmp_path / "access")
    for entry in (tmp_path / "access" / f"codes-{PORT}").iterdir():
        past = time.time() - CODE_TTL_S - 1
        os.utime(entry, (past, past))
    with pytest.raises(LocalSecretRequired, match="expired"):
        access.redeem(late)


def test_only_a_few_unused_codes_exist(access, tmp_path):
    for _ in range(6):
        issue_code(PORT, tmp_path / "access")

    assert len(list((tmp_path / "access" / f"codes-{PORT}").iterdir())) == 3


async def _exchange(headers, body):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body}

    async def send(message):
        sent.append(message)

    scope = _scope(path=anonymous.EXCHANGE_PATH, **headers)
    assert await local_exchange.answer_exchange(scope, receive, send)
    return sent[0]["status"], json.loads(sent[1]["body"])


async def test_the_page_exchanges_its_code(access, tmp_path):
    body = json.dumps({"code": issue_code(PORT, tmp_path / "access")}).encode()

    assert (await _exchange({}, body))[0] == 403
    status, answer = await _exchange({"origin": ORIGIN}, body)
    assert (
        status == 200
        and access.admit({"x-arbora-page-session": answer["session"]}) == "page"
    )
    status, answer = await _exchange({"origin": ORIGIN}, body)
    assert (status, answer["code"]) == (401, "LOCAL_SECRET_REQUIRED")


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_the_secret_is_private_and_each_instance_keeps_its_own(tmp_path):
    first = LocalAccess(PORT, tmp_path / "access")
    second = LocalAccess(PORT + 1, tmp_path / "access")

    assert stat.S_IMODE(first.secret_path.stat().st_mode) == 0o600
    first.close()
    assert second.secret_path.is_file() and first.secret_path.is_file()

    wide = tmp_path / "wide"
    wide.mkdir(mode=0o755)
    wide.chmod(0o755)
    with pytest.raises(PermissionError, match="0700"):
        LocalAccess(PORT, wide)


@pytest.mark.parametrize("admission", ["secret", "page"])
def test_the_local_person_holds_every_scope(access, admission):
    from arbora.security.scope_registry import scope_classes

    session = anonymous.person_session(admission)

    assert session.scopes == frozenset(scope_classes())
    assert session.actor.authenticated is False
    anonymous.validate_session(session)


def test_no_other_session_of_the_mode_decides_approvals(access):
    """Process, stdio, background and run sessions hold no approver scope."""
    from arbora.security.scope_registry import scope_classes
    from arbora.security.system_session import mint_local_process_session

    approving = {n for n, kind in scope_classes().items() if kind == "approver"}
    person = anonymous.person_session("page")
    others = (
        anonymous.session(),
        anonymous.person_session("open"),
        without_approvals(person),
        mint_local_process_session(),
    )

    assert approving <= person.scopes
    assert all(not approving & value.scopes for value in others)


def test_clients_get_the_secret_only_for_its_own_loopback_port(access, tmp_path):
    directory = tmp_path / "access"

    assert secret_for("http://127.0.0.1:8000", directory)
    for url in (
        "http://127.0.0.1:8001",
        "http://10.0.0.5:8000",
        "http://localhost:8000",
        "http://127.0.0.1",
    ):
        assert secret_for(url, directory) == ""


def test_a_second_start_on_a_port_keeps_the_first_secret(access, tmp_path):
    first = access.secret_path.read_text()

    with pytest.raises(PermissionError, match="already serves"):
        LocalAccess(PORT, tmp_path / "access")

    assert access.secret_path.read_text() == first


@pytest.fixture
def wide(access, monkeypatch):
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", frozenset())
    monkeypatch.setenv(anonymous.HOSTS_KEY, "localhost:8000")
    anonymous._validate_transport(Namespace(host="0.0.0.0", auth_type="none"))
    return access


def test_a_wide_bind_still_asks_every_caller_for_the_secret(wide):
    def bridge(**headers):
        scope = _scope(host="localhost:8000", **headers)
        return scope | {"client": ("172.20.0.3", 4000)}

    with pytest.raises(LocalSecretRequired):
        anonymous.validate_request(bridge())
    assert anonymous.validate_request(bridge(authorization=_bearer(wide))) == "secret"
    with pytest.raises(PermissionError, match="not listed"):
        anonymous.validate_request(_scope(authorization=_bearer(wide)))


@pytest.mark.parametrize("hosts", ["", "*"])
def test_a_wide_bind_needs_a_host_list(monkeypatch, hosts):
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", frozenset())
    monkeypatch.setenv(anonymous.HOSTS_KEY, hosts)

    with pytest.raises(ValueError, match=anonymous.HOSTS_KEY):
        anonymous._validate_transport(Namespace(host="0.0.0.0", auth_type="none"))


@pytest.mark.parametrize(
    ("deployment", "app", "admitted"),
    [("tiny", "", True), ("single-node-prod", "", False), ("tiny", "prod", False)],
)
def test_a_wide_bind_is_for_the_local_shape_only(
    monkeypatch, deployment, app, admitted
):
    from types import SimpleNamespace

    monkeypatch.setenv("APP_PROFILE", app)
    monkeypatch.setattr(anonymous, "_WIDE_HOSTS", frozenset({"localhost:8000"}))
    runtime = SimpleNamespace(deployment_profile=deployment)

    if admitted:
        anonymous._require_local_profile(runtime)
        return
    with pytest.raises(ValueError, match="production"):
        anonymous._require_local_profile(runtime)


def test_the_page_listener_takes_the_same_codes(access, tmp_path):
    anonymous.serve_page(8080)

    session = access.redeem(issue_code(8080, tmp_path / "access"))

    assert access.admit({"x-arbora-page-session": session}) == "page"
    access.close()
    assert not secret_for("http://127.0.0.1:8000", tmp_path / "access")


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        ("GET", "/", 200),
        ("GET", "/assets/app.js", 200),
        ("GET", "/auth/session", 200),
        ("GET", "/api/sessions", 401),
        ("GET", "/metrics", 401),
        ("POST", "/", 401),
    ],
)
async def test_the_page_loads_before_a_session_and_the_api_does_not(
    access, method, path, status
):
    from functools import partial

    import httpx
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    from arbora.core.settings import RuntimeConfig
    from arbora.security.key_cache import JwksCache
    from arbora.security.request_identity import ActorIdentityMiddleware
    from arbora.security.signed_ingress import SignedIngressSlot

    async def answer(request):
        return PlainTextResponse("ok")

    routes = [Route("/{path:path}", answer, methods=["GET", "POST"])]
    app = partial(ActorIdentityMiddleware, public_pages=True)(
        Starlette(routes=routes), JwksCache(RuntimeConfig()), SignedIngressSlot()
    )
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1234))

    async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
        assert (await client.request(method, path)).status_code == status


_NETWORK = Namespace(transport="streamable-http", host="0.0.0.0", auth_type="none")


@pytest.mark.parametrize(
    ("part", "value"),
    [("_WIDE_HOSTS", frozenset()), ("_ACCESS", None), ("_ACTIVE_MODE", "local")],
)
def test_a_listener_leaves_loopback_only_with_mode_list_and_secret(
    wide, monkeypatch, caplog, part, value
):
    server_parser._validate_network_exposure(_NETWORK)

    monkeypatch.setattr(anonymous, part, value)

    with pytest.raises(SystemExit):
        server_parser._validate_network_exposure(_NETWORK)
    assert anonymous.HOSTS_KEY in caplog.text


def test_the_network_listener_takes_the_operators_host_list(wide):
    args = Namespace(host="0.0.0.0", auth_type="none", allowed_hosts="")

    anonymous._validate_transport(args)

    assert args.allowed_hosts == "localhost:8000"


def _running(*ports, full):
    """One arbora: its listeners, of which the last one serves the page."""
    holder = LocalAccess(ports[0])
    for other in ports[1:]:
        holder.also_serve(other)
    holder.note_page(ports[-1], full=full)
    return holder


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
def test_open_finds_the_page_of_the_running_arbora(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert local_open.main([]) == 1
    assert "arbora[overstory]" in capsys.readouterr().err

    whole = _running(18765, 8080, full=True)
    stdio = _running(40001, full=False)
    for given in ([], ["--port", "18765"], ["--port", "8080"]):
        assert local_open.main([*given, "--print"]) == 0
        assert capsys.readouterr().out.startswith("http://127.0.0.1:8080/#code=")
    waits = ["--print", "--port", "40001", "--approval", "action_approval:x"]
    assert local_open.main(waits) == 0
    printed = capsys.readouterr().out
    page = "http://127.0.0.1:40001/console/approve/action_approval:x#code="
    assert printed.startswith(page)
    whole.close()

    assert local_open.main(["--print"]) == 0
    assert capsys.readouterr().out.startswith("http://127.0.0.1:40001/approvals#code=")
    other = _running(40002, full=False)
    assert local_open.main([]) == 1
    told = capsys.readouterr().err
    assert "--port 40001" in told and "--port 40002" in told
    stdio.close()
    other.close()


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
def test_nothing_is_kept_of_a_page_that_had_a_port_for_one_run(tmp_path):
    directory = tmp_path / "access"
    ended, killed = LocalAccess(40001, directory), LocalAccess(40002, directory)
    ended.note_page(40001, full=False)
    killed.note_page(40002, full=False)
    ended.close()
    for lock in killed._locks:  # what the system does when a process is killed
        lock.release()
    assert not served_pages(directory)

    after = LocalAccess(18765, directory)
    after.also_serve(8080)
    after.note_page(8080, full=True)
    after.close()
    kept = {path.name for path in directory.iterdir()}
    assert not [name for name in kept if "4000" in name]
    assert {"secret-18765", "secret-8080"} <= kept and "page-8080" not in kept


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
def test_a_page_that_nobody_uses_has_to_be_opened_again(access, monkeypatch, tmp_path):
    from arbora.security import local_access

    now = [1000.0]
    clock = Namespace(monotonic=lambda: now[0], time=time.time)
    monkeypatch.setattr(local_access, "time", clock)
    session = access.redeem(issue_code(PORT, tmp_path / "access"))
    page = {local_access.PAGE_HEADER: session}
    for _ in range(3):  # each use starts the time again
        now[0] += local_access.PAGE_IDLE_S - 1
        assert access.admit(page) == "page"
    now[0] += local_access.PAGE_IDLE_S
    for _ in range(2):
        with pytest.raises(LocalSecretRequired):
            access.admit(page)


def _opened(access, monkeypatch, tmp_path):
    """A page session at a clock that the test moves."""
    from arbora.security import local_access

    now = [1000.0]
    clock = Namespace(monotonic=lambda: now[0], time=time.time)
    monkeypatch.setattr(local_access, "time", clock)
    return now, access.redeem(issue_code(PORT, tmp_path / "access"))


def _page_request(session, method, path):
    scope = _scope(method, path, origin=ORIGIN)
    scope["headers"].append((b"x-arbora-page-session", session.encode()))
    return anonymous.validate_request(scope)


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
def test_what_the_page_reads_by_a_timer_does_not_keep_its_session(
    access, monkeypatch, tmp_path
):
    now, session = _opened(access, monkeypatch, tmp_path)
    timer = [
        ("POST", "/api/v1/ops/approvals.list"),
        ("GET", "/api/v1/ops/approvals.bypass.get"),
    ]
    for _ in range(6):  # the page stays open for an hour, and nobody is there
        for method, path in timer:
            assert _page_request(session, method, path) == "page"
        now[0] += 600
    with pytest.raises(LocalSecretRequired):
        _page_request(session, *timer[0])


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
def test_a_page_session_in_use_ends_after_its_absolute_time(
    access, monkeypatch, tmp_path
):
    from arbora.security import local_access

    now, session = _opened(access, monkeypatch, tmp_path)
    for each in range(24):  # another request is opened every half an hour
        path = f"/api/v1/console/approvals/action_approval:{each}"
        assert _page_request(session, "GET", path) == "page"
        now[0] += local_access.PAGE_ABSOLUTE_S / 24
    with pytest.raises(LocalSecretRequired):
        _page_request(session, "POST", "/chat")


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
@pytest.mark.parametrize(
    ("transport", "start"),
    [
        ("stdio", "arbora --transport stdio"),
        ("streamable-http", "--host 127.0.0.1 --port 18765 --auth-type none"),
    ],
)
def test_without_a_page_the_refusal_says_so_and_how_to_start_one(
    access, monkeypatch, transport, start
):
    given = Namespace(transport=transport, host="127.0.0.1", port=18765)
    monkeypatch.setattr(anonymous, "_COMMAND", anonymous._own_command(given))
    told = _approval_details(anonymous.how_to_decide("action_approval:x"))
    assert "no page of this arbora runs" in told["next_step"]
    assert start in told["start_command"] and "console_url" not in told
    assert "arbora[overstory]" in told["install_command"]

    with anonymous.page_served(40001, full=False):
        told = _approval_details(anonymous.how_to_decide("action_approval:x"))
        command = "arbora open --port 40001 --approval action_approval:x"
        assert told["open_command"] == command and "start_command" not in told
    assert "console_url" not in anonymous.how_to_decide("action_approval:x")


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
def test_the_page_for_decisions_is_on_loopback_beside_a_wide_listener(
    wide, access, monkeypatch
):
    monkeypatch.setattr(anonymous, "_ACCESS", access)
    scope = _scope(authorization=_bearer(access))
    scope["headers"][0] = (b"host", b"127.0.0.1:40001")
    with pytest.raises(PermissionError, match="not listed"):
        anonymous.validate_request(scope)
    with anonymous.page_served(40001, full=False):
        assert anonymous.validate_request(scope) == "secret"
        scope["client"] = ("192.0.2.7", 1)
        with pytest.raises(PermissionError, match="loopback peer"):
            anonymous.validate_request(scope)


def test_the_secret_stays_over_a_restart_and_deleting_it_renews_it(tmp_path):
    directory = tmp_path / "installation"
    first = LocalAccess(8000, directory)
    kept = first.secret_path.read_text()
    first.close()
    second = LocalAccess(8000, directory)
    assert second.secret_path.read_text() == kept
    second.close()
    second.secret_path.unlink()
    third = LocalAccess(8000, directory)
    assert third.secret_path.read_text() not in ("", kept)
    third.close()


@pytest.mark.parametrize("mode", [0o640, 0o604])
def test_a_secret_others_can_read_is_refused(tmp_path, mode):
    directory = tmp_path / "installation"
    holder = LocalAccess(8000, directory)
    holder.close()
    holder.secret_path.chmod(mode)
    with pytest.raises(PermissionError, match="0600"):
        LocalAccess(8000, directory)


def test_the_client_lines_are_stdio_first_then_http(tmp_path, monkeypatch, capsys):
    from arbora.security import local_access

    directory = tmp_path / "installation"
    holder = LocalAccess(8000, directory)
    monkeypatch.setattr(local_open, "access_dir", lambda: directory)
    monkeypatch.setattr(local_access, "access_dir", lambda: directory)
    assert local_open.main(["--client"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line[0] == "{"]
    stdio, http = (json.loads(line)["mcpServers"]["arbora"] for line in lines)
    secret = holder.secret_path.read_text()
    assert stdio["args"] == ["--transport", "stdio"] and secret not in lines[0]
    assert http["headers"]["Authorization"] == f"Bearer {secret}"
    assert http["url"] == "http://127.0.0.1:8000/mcp"
    holder.close()


def test_without_sign_in_the_listener_takes_its_own_origin_only(access):
    from arbora.mcp_server.backing import server_factory
    from arbora.security.http_boundary import normalize_origins

    args = Namespace(allowed_origins="", tls_certfile="")
    origins = server_factory._listener_origins(args, ["127.0.0.1:8000"])
    assert normalize_origins(origins) == normalize_origins(["http://127.0.0.1:8000"])
    with pytest.raises(PermissionError, match="another origin"):
        anonymous.check_ingress(_scope(origin="http://127.0.0.1:9000"))
    assert anonymous.check_ingress(_scope(origin=ORIGIN))["origin"] == ORIGIN


def test_with_sign_in_only_the_listed_origins_count(monkeypatch):
    from arbora.mcp_server.backing import server_factory

    monkeypatch.setattr(anonymous, "_ACTIVE_MODE", "local")
    args = Namespace(allowed_origins="https://app.example.test")
    assert server_factory._listener_origins(args, ["127.0.0.1:8000"]) == [
        "https://app.example.test"
    ]


def test_the_browser_is_never_given_the_code_as_an_argument(
    tmp_path, monkeypatch, capsys
):
    from arbora.security import local_access

    directory = tmp_path / "installation"
    holder = LocalAccess(8000, directory)
    holder.note_page(8000, full=True)
    for module in (local_open, local_access):
        monkeypatch.setattr(module, "access_dir", lambda: directory)
    seen = []

    def browser(address):
        page = directory / "open-8000.html"
        seen.append((address, page.read_text(), stat.S_IMODE(page.stat().st_mode)))
        return False

    monkeypatch.setattr(local_open.webbrowser, "open", browser)
    assert local_open.main(["--port", "8000"]) == 1
    ((address, page, mode),) = seen
    code = re.search(r"#code=([\w-]+)", page)[1]
    assert code not in address and address.startswith("file://")
    assert code not in "".join(capsys.readouterr()) and mode == 0o600
    assert not (directory / "open-8000.html").exists()
    holder.close()


_OPENS_IT = """#!{python}
import pathlib, re, sys, urllib.request
page = pathlib.Path(sys.argv[-1].removeprefix("file://")).read_text()
print(page)
print(page, file=sys.stderr)
code = re.search("#code=([\\w-]+)", page)[1]
(pathlib.Path(__file__).parent / "seen").write_text(code)
"""


def _run_open(words, holder, seen, *, terminal):
    """The command in a process of its own; what it said and its answer."""
    command = "import sys; from arbora.security.local_open import main; "
    line = [sys.executable, "-c", command + "sys.exit(main(sys.argv[1:]))", *words]
    ours, theirs = pty.openpty() if terminal else os.pipe()
    with subprocess.Popen(line, stdout=theirs, stderr=theirs, close_fds=True) as run:
        os.close(theirs)
        while run.poll() is None:  # the page uses the code that the browser gave it
            if seen.exists() and seen.read_text():
                holder.redeem(seen.read_text())
                seen.unlink()
            time.sleep(0.05)
    with contextlib.suppress(OSError):  # a terminal whose other end is closed
        return os.read(ours, 65536).decode(), run.returncode
    return "", run.returncode


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.parametrize("words", [[], ["--print"]])
def test_who_runs_the_command_gets_the_code_only_when_asked_for(
    tmp_path, monkeypatch, words, terminal
):
    """A real process, in a terminal too, and a browser that prints what it shows."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    browser = tmp_path / "browser"
    browser.write_text(_OPENS_IT.replace("{python}", sys.executable))
    browser.chmod(0o700)
    monkeypatch.setenv("BROWSER", f"{browser} %s")
    holder = LocalAccess(PORT)
    holder.note_page(PORT, full=True)
    told, answer = _run_open(words, holder, tmp_path / "seen", terminal=terminal)
    holder.close()
    assert answer == 0, told
    assert ("#code=" in told) is bool(words), told
    assert ("is open in the browser" in told) is not bool(words)


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
@pytest.mark.parametrize("terminal", [False, True])
def test_a_command_that_finds_no_browser_shows_no_code(tmp_path, monkeypatch, terminal):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    holder = LocalAccess(PORT)
    holder.note_page(PORT, full=True)
    told, answer = _run_open([], holder, tmp_path / "seen", terminal=terminal)
    holder.close()
    assert answer == 1 and "--print" in told and "#code=" not in told


@pytest.mark.spec("ARBORA-IDENTITY-R004.6.2")
def test_without_a_browser_a_program_is_told_that_the_person_runs_it(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    holder = LocalAccess(PORT)
    holder.note_page(PORT, full=True)
    monkeypatch.setattr(local_open.webbrowser, "open", lambda _address: False)
    assert local_open.main([]) == 1
    told = capsys.readouterr()
    assert "The person runs this command with --print" in told.err
    assert "#code=" not in told.out + told.err
    holder.close()
    named = anonymous._ON_THE_PAGE
    assert "the person runs the open_command" in named and SENTENCE.fullmatch(named)


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
async def test_the_secret_alone_opens_no_page_session(access):
    """Else a program could make itself the page, and the page would prove nothing."""
    secret = access.secret_path.read_text()
    headers = {"origin": ORIGIN, "authorization": f"Bearer {secret}"}
    for given in ({}, {"code": ""}, {"code": secret}, {"code": None}):
        status, answer = await _exchange(headers, json.dumps(given).encode())
        assert status in {401, 403} and "session" not in answer, given


@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
def test_only_the_command_of_this_computer_makes_a_code():
    """No operation, tool or route hands one out: only ``arbora open`` makes one."""
    texts = {
        path.relative_to(ARBORA).as_posix(): path.read_text(encoding="utf-8")
        for path in ARBORA.rglob("*.py")
    }
    users = {
        name
        for name, text in texts.items()
        if "issue_code" in text
        for node in ast.walk(ast.parse(text))
        if "issue_code" in {getattr(node, "id", ""), getattr(node, "attr", "")}
    }
    assert users == {"security/local_open.py"}
    # The table of environment names lists the module; the command line runs it.
    known = {"console.py", "core/environment_manifest.py"}
    assert {name for name, text in texts.items() if "local_open" in text} == known
