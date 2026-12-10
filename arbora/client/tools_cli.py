"""The ``arbora tools`` console surface (ARBORA-CATALOG-PROJECTION-R004).

One command family under the existing ``arbora`` console root:
``arbora tools list|search|describe|run``. The surface is a thin client over
arbora's served operations: it holds no catalog state, computes no ranking and
opens no second invocation path. It is cross-platform pure Python over HTTPS
(Windows included) through :class:`~arbora.client.http.HttpTransport`, the
existing client transport with its bearer auth and typed
:class:`~arbora.client.http.OperationError`, and it adds no kernel surface.

Exit codes (R004.1): ``0`` success; ``1`` a served refusal, printing the
typed code; ``2`` a usage error; ``3`` an authentication failure; ``4``
unavailable or a registry-digest mismatch. ``--json`` prints the served
envelope unchanged after the digest check (ARBORA-OPS-R025.1).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import httpx

from arbora.client.http import HttpTransport, OperationError

__all__ = ["main"]

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_UNAVAILABLE = 4

#: The served codes that mean the caller's credential failed: exit 3 with the
#: served code (R004.2). A missing or expired token never opens a second
#: credential path.
_AUTH_CODES = frozenset({"UNAUTHENTICATED", "SCOPE_REQUIRED"})
#: The served codes that mean the surface is unreachable: exit 4.
_UNAVAILABLE_CODES = frozenset({"UNAVAILABLE"})

#: The kinds ``describe`` resolves to a served detail read (R004.1): a tool
#: prints its input schema and fingerprint, a resource reads through
#: ``fleet.resources.read``, a prompt through ``fleet.prompts.get``, a skill
#: through the resource read of its ``skill://`` URI.
_DETAIL_KINDS = frozenset({"tool", "prompt", "resource", "skill"})

#: The run seam's client timeout bounds (R005): the transport default is
#: 330 s and ``--timeout`` stays within [1, 330]; the served side cancels a
#: child under its own contract.
TIMEOUT_MIN_S = 1.0
TIMEOUT_MAX_S = 330.0

#: The skill resource URI a projected skill file is read by; the same grammar
#: the served catalog read answers (``resource_uri`` in the fleet surface).
_SKILL_SCHEME = "skill://"
_SKILL_MAIN = "/SKILL.md"


class _IdentityRefused(Exception):
    """The existing identity path answers nothing usable; exit with a code."""

    def __init__(self, code: str, exit_code: int) -> None:
        self.code = code
        self.exit_code = exit_code
        super().__init__(code)


class _PathRefused(Exception):
    """A namespace path is not ``<member>/<kind>/<name>``: a usage error."""


class _RegistryDigestMismatch(Exception):
    """The served envelope's digest is not this client's registry (R025.1)."""


class _SearchRefusal(Exception):
    """The R003 seam refused a query search: typed code, bounded details."""

    def __init__(self, code: str, details: Mapping[str, Any]) -> None:
        self.code = code
        self.details = dict(details)
        super().__init__(code)


def _served_page_param(field: str, value: Any) -> Any:
    """``value`` as the served catalog params accept ``field`` (R007.1).

    The console keeps no copy of a page bound: the served
    ``FleetCatalogParams`` model validates the value, so an out-of-bound
    ``--limit`` or ``--cursor`` is the usage error the served read would refuse.
    """
    from pydantic import ValidationError

    from arbora.api.ops.fleet import FleetCatalogParams

    try:
        return getattr(FleetCatalogParams.model_validate({field: value}), field)
    except ValidationError as error:
        reason = error.errors()[0]["msg"]
        raise argparse.ArgumentTypeError(f"{field}: {reason}") from None


def _limit(text: str) -> int:
    """A page limit within the served bounds (R007.1)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("limit must be an integer") from None
    limit: int = _served_page_param("limit", value)
    return limit


def _cursor(text: str) -> str:
    """A page continuation within the served bound (R007.1)."""
    cursor: str = _served_page_param("cursor", text)
    return cursor


def _default_limit() -> int:
    """The served default page size."""
    from arbora.api.ops.fleet import FleetCatalogParams

    default: int = FleetCatalogParams.model_fields["limit"].default
    return default


def _timeout(text: str) -> float:
    """A run timeout within [1, 330] seconds (R005)."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("timeout must be seconds") from None
    if not TIMEOUT_MIN_S <= value <= TIMEOUT_MAX_S:
        raise argparse.ArgumentTypeError(
            f"timeout must be within {TIMEOUT_MIN_S:g}..{TIMEOUT_MAX_S:g} seconds"
        )
    return value


def _parser() -> argparse.ArgumentParser:
    """The grammar of R004.1, one subcommand per served surface verb."""
    parser = argparse.ArgumentParser(
        prog="arbora tools",
        description=(
            "Discover, describe and run the served fleet catalog through "
            "arbora's served operations."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list", help="List the live catalog namespace")
    listing.add_argument(
        "--json",
        action="store_true",
        help="print the served envelope unchanged after the digest check",
    )
    listing.add_argument("--limit", type=_limit, default=_default_limit())
    listing.add_argument(
        "--cursor", type=_cursor, default=None, help="read the page after this one"
    )
    listing.add_argument("--member")

    search = commands.add_parser(
        "search", help="Search the catalog by capability, in engine order"
    )
    search.add_argument("query")
    search.add_argument(
        "--json",
        action="store_true",
        help="print the served envelope unchanged after the digest check",
    )
    search.add_argument("--limit", type=_limit, default=_default_limit())

    describe = commands.add_parser(
        "describe", help="Describe one catalog item by its namespace path"
    )
    describe.add_argument("path")
    describe.add_argument(
        "--json",
        action="store_true",
        help="print the served envelope unchanged after the digest check",
    )

    run = commands.add_parser(
        "run", help="Run one catalog tool through the served invocation operation"
    )
    run.add_argument("path")
    run.add_argument(
        "--json",
        dest="arguments",
        required=True,
        metavar="<arguments>",
        help="the tool arguments as a JSON object",
    )
    run.add_argument("--timeout", type=_timeout, default=TIMEOUT_MAX_S)
    run.add_argument("--idempotency-key", dest="idempotency_key", default=None)
    return parser


#: The reader of one declared environment name: ``read(name, fallback)``.
EnvReader = Callable[[str, Any], Any]


def _read_declared(name: str, fallback: Any) -> Any:
    """One name through the declared environment accessor, looked up at call time."""
    from arbora.core import environment

    return environment.read_env(name, fallback)


def _identity(read: EnvReader = _read_declared) -> tuple[str, str]:
    """The base URL and bearer from the existing identity path (R004.2).

    The bearer comes from client enrollment — ``arbora token`` is its
    enrollment command and ``ARBORA_TOKEN`` its environment handoff — and
    the base URL from the existing runtime configuration (``ARBORA_URL``).
    No new credential store, no new token type, no secret file of its own:
    the CLI never opens a second credential path. A missing token exits 3
    with the served code ``UNAUTHENTICATED``; the CLI makes no transport
    call on an auth failure. ``read`` is the declared environment accessor
    unless a caller passes its own reader of the same two names.
    """
    base_url = str(read("ARBORA_URL", "") or "")
    if not base_url.startswith(("http://", "https://")):
        raise _IdentityRefused("ARBORA_URL_UNCONFIGURED", EXIT_USAGE)
    token = str(read("ARBORA_TOKEN", "") or "")
    if not token:
        raise _IdentityRefused("UNAUTHENTICATED", EXIT_AUTH)
    return base_url, token


async def _invoke(
    transport: HttpTransport,
    op_id: str,
    params: Mapping[str, Any],
    headers: Mapping[str, str] | None = None,
) -> Mapping[str, Any]:
    """The registry-digest-checked invoke path (ARBORA-OPS-R025.1).

    The same digest check as :func:`arbora.client.invoke.invoke`: an envelope
    whose ``meta.registry_digest`` is not this client's registry never answers
    (exit 4). ``headers`` carry the idempotency key of the run seam (R005).
    """
    from arbora.client._models import registry_digest, schema_for

    schema_for(op_id)
    response = (
        await transport.invoke(op_id, params, headers)
        if headers
        else await transport.invoke(op_id, params)
    )
    meta = response.get("meta")
    if (
        not isinstance(meta, Mapping)
        or meta.get("registry_digest") != registry_digest()
    ):
        raise _RegistryDigestMismatch()
    return response


def _value(response: Mapping[str, Any]) -> Any:
    """The served value of a successful envelope."""
    result = response.get("result")
    if isinstance(result, Mapping) and "value" in result:
        return result["value"]
    return result


def _require_engine_ranking(value: Any) -> None:
    """The R003 seam predicate: refuse a query search with no engine ranking.

    The served ``fleet.catalog.search`` orders a query search by the engine
    ranking and names that ranking on the result (ARBORA-FLEET-R037: arbora
    computes no ranking). A query search whose result carries no engine
    ranking refuses here with ``UNAVAILABLE``, reason ``tool_ranking_unavailable``
    — the same refusal the served engine-ranked path answers. It never returns
    an unranked list as if ranked, and a ranking outage never answers
    silent-empty.
    """
    ranking = value.get("ranking") if isinstance(value, Mapping) else None
    if not isinstance(ranking, Mapping) or ranking.get("source") != "engine":
        raise _SearchRefusal("UNAVAILABLE", {"reason": "tool_ranking_unavailable"})


def _parse_path(path: str) -> tuple[str, str, str]:
    """The ``<member>/<kind>/<name>`` namespace path (R001.1).

    The member and the kind are single segments; the name is everything after
    them, so a resource name that carries slashes stays one name.
    """
    parts = path.split("/")
    if len(parts) < 3 or not parts[0] or not parts[1]:
        raise _PathRefused(f"not a namespace path: {path}")
    name = "/".join(parts[2:])
    if not name:
        raise _PathRefused(f"namespace path carries no name: {path}")
    return parts[0], parts[1], name


def _print_envelope(response: Mapping[str, Any]) -> None:
    """``--json``: the served envelope, unchanged after the digest check."""
    print(json.dumps(response))


def _answer_refusal(error: Exception) -> tuple[str, int]:
    """The stderr line and exit code every failure answers with (R004.1).

    A client failure answers a code, never a trace: each failure family
    maps to its served code and exit code in this one named place. The
    families are the concrete failures the client surface can see — a
    served refusal, the ranking seam, a digest mismatch, a usage refusal,
    or a transport/decode failure.
    """
    if isinstance(error, OperationError):
        return (
            json.dumps({"code": error.code, "details": error.details}),
            _refusal_exit(error),
        )
    if isinstance(error, _SearchRefusal):
        exit_code = (
            EXIT_UNAVAILABLE if error.code in _UNAVAILABLE_CODES else EXIT_REFUSED
        )
        return json.dumps({"code": error.code, "details": error.details}), exit_code
    if isinstance(error, _RegistryDigestMismatch):
        return json.dumps({"code": "REGISTRY_DIGEST_MISMATCH"}), EXIT_UNAVAILABLE
    if isinstance(error, _PathRefused):
        return str(error), EXIT_USAGE
    return json.dumps({"code": "UNAVAILABLE", "cause": type(error).__name__}), (
        EXIT_UNAVAILABLE
    )


def _refusal_exit(refused: OperationError) -> int:
    code = refused.code
    if code in _AUTH_CODES:
        return EXIT_AUTH
    if code in _UNAVAILABLE_CODES:
        return EXIT_UNAVAILABLE
    return EXIT_REFUSED


async def _list(args: argparse.Namespace, transport: HttpTransport) -> int:
    """One page of the served catalog list, projected to namespace paths (R002).

    The listing reads the served ``fleet.catalog.list`` at query time and
    projects the page's items client-side; there is no projection operation.
    A page with more items behind it names its continuation on stderr
    (R007.1): the listing is never silently truncated.
    """
    response = await _invoke(transport, "fleet.catalog.list", _list_params(args))
    if args.json:
        _print_envelope(response)
        return EXIT_OK
    _print_page(_value(response))
    return EXIT_OK


def _list_params(args: argparse.Namespace) -> dict[str, Any]:
    """The served ``fleet.catalog.list`` params for one console listing."""
    params: dict[str, Any] = {"limit": args.limit}
    if args.cursor is not None:
        params["cursor"] = args.cursor
    if args.member:
        params["servers"] = [args.member]
    return params


def _print_page(page: Any) -> None:
    """Print one served page as namespace rows, then its continuation (R007.1)."""
    from arbora.client.catalog_namespace import project_namespace

    if not isinstance(page, Mapping) or not isinstance(page.get("items"), list):
        raise OperationError("UNAVAILABLE", {"reason": "catalog read answered no page"})
    for entry in project_namespace(page["items"]):
        print(f"{entry.path}\t{entry.kind}\t{entry.name}")
    next_cursor = page.get("next_cursor")
    if next_cursor:
        print(f"next_cursor: {next_cursor}", file=sys.stderr)


def _search_hit_path(item: Mapping[str, Any]) -> str:
    """The namespace path a search hit projects to, when the item names one."""
    member = item.get("server")
    kind = item.get("kind")
    name = item.get("name")
    if isinstance(member, str) and member and isinstance(kind, str) and name:
        return f"{member}/{kind}/{name}"
    return str(item.get("id") or "")


async def _search(args: argparse.Namespace, transport: HttpTransport) -> int:
    response = await _invoke(
        transport, "fleet.catalog.search", {"query": args.query, "limit": args.limit}
    )
    value = _value(response)
    _require_engine_ranking(value)
    if args.json:
        _print_envelope(response)
        return EXIT_OK
    items = value.get("items", ()) if isinstance(value, Mapping) else ()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        line = f"{_search_hit_path(item)}\t{item.get('kind')}\t{item.get('name')}"
        description = str(item.get("description") or "").strip()
        if description:
            line = f"{line}\t{description}"
        print(line)
    return EXIT_OK


async def _describe_tool(
    member: str, name: str, transport: HttpTransport
) -> tuple[Mapping[str, Any] | None, Any]:
    """The served detail read of one tool: its primed catalog item.

    A catalog read scoped to the member carries the tool's served input
    schema and schema fingerprint. The read pages through the member's tools
    until the name matches or the pages end, so a tool past the first page is
    never answered ``NOT_FOUND``; a continuation that repeats refuses
    ``UNAVAILABLE`` rather than looping.
    """
    params: dict[str, Any] = {"servers": [member], "kinds": ["tool"], "browse": True}
    seen: set[str] = set()
    while True:
        response = await _invoke(transport, "fleet.catalog.search", params)
        page = _value(response)
        item = _named_item(page, name)
        if item is not None:
            return item, response
        cursor = _unseen_cursor(page, seen)
        if cursor is None:
            return None, response
        params = {**params, "cursor": cursor}


def _named_item(page: Any, name: str) -> Mapping[str, Any] | None:
    """The item of a served page whose name is ``name``, if the page holds it."""
    items = page.get("items", ()) if isinstance(page, Mapping) else ()
    return next(
        (row for row in items if isinstance(row, Mapping) and row.get("name") == name),
        None,
    )


def _unseen_cursor(page: Any, seen: set[str]) -> str | None:
    """The page's continuation, or ``None`` at the end; a repeat refuses."""
    cursor = page.get("next_cursor") if isinstance(page, Mapping) else None
    if not cursor:
        return None
    if cursor in seen:
        raise OperationError("UNAVAILABLE", {"reason": "catalog cursor repeated"})
    seen.add(cursor)
    return str(cursor)


async def _describe(args: argparse.Namespace, transport: HttpTransport) -> int:
    member, kind, name = _parse_path(args.path)
    if kind not in _DETAIL_KINDS:
        raise _PathRefused(f"describe cannot resolve kind {kind!r} of {args.path}")
    if kind == "tool":
        item, response = await _describe_tool(member, name, transport)
        if item is None:
            raise OperationError("NOT_FOUND", {"path": f"{member}/tool/{name}"})
        if args.json:
            _print_envelope(response)
            return EXIT_OK
        print(f"{member}/tool/{name}")
        fingerprint = item.get("schema_fingerprint")
        print(f"schema_fingerprint: {fingerprint if fingerprint else '(none)'}")
        schema = item.get("input_schema")
        print(
            json.dumps(schema, indent=2)
            if schema
            else "no input schema served for this tool"
        )
        return EXIT_OK
    if kind == "prompt":
        op_id, params = "fleet.prompts.get", {"server": member, "name": name}
    elif kind == "resource":
        op_id, params = "fleet.resources.read", {"server": member, "uri": name}
    else:
        op_id, params = (
            "fleet.resources.read",
            {"server": member, "uri": f"{_SKILL_SCHEME}{name}{_SKILL_MAIN}"},
        )
    response = await _invoke(transport, op_id, params)
    if args.json:
        _print_envelope(response)
        return EXIT_OK
    print(json.dumps(_value(response), indent=2))
    return EXIT_OK


async def _run(args: argparse.Namespace, transport: HttpTransport) -> int:
    try:
        arguments = json.loads(args.arguments)
    except ValueError:
        raise _PathRefused("run arguments must be a JSON object") from None
    if not isinstance(arguments, dict):
        raise _PathRefused("run arguments must be a JSON object")
    member, kind, name = _parse_path(args.path)
    if kind != "tool":
        # ``run`` invokes one tool through the served single-tool invocation
        # operation; a non-tool path has no served invocation seam here.
        raise _PathRefused(f"run invokes a tool, not a {kind}")
    headers = (
        {"idempotency-key": args.idempotency_key} if args.idempotency_key else None
    )
    response = await _invoke(
        transport,
        "fleet.call",
        {"server": member, "tool": name, "arguments": arguments},
        headers,
    )
    # The served result passes through unchanged: the CLI prints the value as
    # JSON and reshapes nothing (R005).
    print(json.dumps(_value(response)))
    return EXIT_OK


async def _dispatch_command(args: argparse.Namespace, transport: HttpTransport) -> int:
    if args.command == "list":
        return await _list(args, transport)
    if args.command == "search":
        return await _search(args, transport)
    if args.command == "describe":
        return await _describe(args, transport)
    return await _run(args, transport)


def main(
    argv: Sequence[str],
    *,
    transport: HttpTransport | None = None,
    read: EnvReader = _read_declared,
) -> int:
    """The console entry of ``arbora tools`` (joined at ``arbora/console.py``).

    ``transport`` overrides the transport for a test double and ``read`` the
    environment reader of the identity path; the console entry always builds
    the real :class:`~arbora.client.http.HttpTransport`, bounded by the run's
    ``--timeout`` (R005) and by the transport default otherwise.
    """
    parser = _parser()
    try:
        args = parser.parse_args(list(argv))
    except SystemExit as exit_:
        return EXIT_OK if exit_.code == 0 else EXIT_USAGE
    try:
        base_url, token = _identity(read)
    except _IdentityRefused as refusal:
        print(refusal.code, file=sys.stderr)
        return refusal.exit_code
    opened = (
        transport
        if transport is not None
        else HttpTransport(
            base_url, token, timeout_s=getattr(args, "timeout", TIMEOUT_MAX_S)
        )
    )
    try:
        return asyncio.run(_dispatch_command(args, opened))
    except (
        OperationError,
        _SearchRefusal,
        _RegistryDigestMismatch,
        _PathRefused,
        httpx.HTTPError,
        ValueError,
        OSError,
    ) as error:
        line, code = _answer_refusal(error)
        print(line, file=sys.stderr)
        return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
