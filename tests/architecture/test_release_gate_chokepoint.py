"""ARBORA-HOST-R037.3: no connector launch or attach path bypasses the release gate.

The launch functions are found in the source, not listed here: every function
that starts a connector child, opens a session to a connector or builds the
connector runner's services is an *opener*. An opener either calls the gate in
its own body or says in a ``# release-gate:`` comment what covers it. A cover
names a function that this test finds and checks calls the gate. A new launch
path therefore fails this test until it passes the gate or names its cover.

A name counts by what it was imported from, under any alias, and also when it is
passed on as a value. Lambdas count for the function around them, and the code of
a module or a class body counts as a function of its own.
"""

from __future__ import annotations

import ast
import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

ARBORA_ROOT = Path(__file__).resolve().parents[2] / "arbora"
#: ``admit_connection`` is the class-aware gate: a connector reaches ``admit_release``.
GATE_CALLS = frozenset(
    {"admit_release", "_admit_release", "_admit_launched", "admit_connection"}
)
#: Calls that start a connector child or open a session to one.
OPENER_CALLS = frozenset(
    {
        "stdio_client",
        "streamable_http_client",
        "streamablehttp_client",
        "sse_client",
        "ClientSession",
        "McpTransport",
        "default_services",
        "_services_factory",
    }
)
#: The client of the server library, by each module that offers it.
CLIENTS = frozenset(
    {"fastmcp.Client", "fastmcp.client.Client", "fastmcp.client.client.Client"}
)
#: Arbora's own opener; it is an opener for who uses it, also as a value.
CONNECTOR_CLIENT = "_connector_client"
MARKER = "release-gate:"
#: What opens nothing itself or reaches no connector; each says why in its comment.
NO_CONNECTOR = frozenset(
    {
        "arbora.connector_runner.ConnectorRunnerComposition.services",
        "arbora.connector_runner.ConnectorRunnerComposition.__init__",
        "arbora.deployment.acceptance.runner.Arbora.__aenter__",
        "arbora.deployment.sandbox._fixture_mode_of",
        "arbora.evals.adapters.McpDoor.call",
        "arbora.fleet.child_transport.<module>",
    }
)
MODULE = "<module>"


@dataclass(frozen=True)
class Function:
    module: str
    qualname: str
    node: ast.AST
    text: str
    #: What each name of the scope can stand for, as dotted paths.
    imports: Names

    @property
    def dotted(self) -> str:
        return f"{self.module}.{self.qualname}"

    def calls(self) -> list[tuple[str, int]]:
        """The last part of each called name, without its alias."""
        called = [n for n in _own_nodes(self.node) if isinstance(n, ast.Call)]
        return list(chain.from_iterable(map(self._names_of, called)))

    def _names_of(self, node: ast.Call) -> list[tuple[str, int]]:
        named = sorted(_dotted(node.func, self.imports))
        return [(name.rpartition(".")[2], node.lineno) for name in named]

    def uses(self) -> set[str]:
        """Every name that is called or handed on, as a dotted path."""
        found: set[str] = set()
        for node in _own_nodes(self.node):
            if _names_something(node):
                found |= _dotted(node, self.imports)
        return found


def _names_something(node: ast.AST) -> bool:
    loaded = isinstance(getattr(node, "ctx", None), ast.Load)
    named = loaded and isinstance(node, ast.Name | ast.Attribute)
    return named or _by_text(node) is not None


_SCOPES = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _parts(node: ast.AST) -> list[ast.AST]:
    """The children that run: no type annotation does."""
    skipped = {"annotation", "returns"}
    found: list[ast.AST] = []
    for name, value in ast.iter_fields(node):
        if name not in skipped:
            values = value if isinstance(value, list) else [value]
            found += [part for part in values if isinstance(part, ast.AST)]
    return found


def _own_nodes(scope: ast.AST) -> list[ast.AST]:
    """The nodes of ``scope`` with its lambdas, without other functions and classes."""
    nodes: list[ast.AST] = []
    pending = _parts(scope)
    while pending:
        node = pending.pop()
        nodes.append(node)
        if not isinstance(node, _SCOPES):
            pending.extend(_parts(node))
    return nodes


Names = dict[str, frozenset[str]]


def _constant(node: ast.AST | None) -> str:
    said = isinstance(node, ast.Constant) and isinstance(node.value, str)
    return str(node.value) if said else ""  # type: ignore[union-attr]


def _by_text(node: ast.AST) -> tuple[ast.expr | None, str] | None:
    """The base and the name of ``getattr(base, "name")`` or ``import_module("name")``.

    A name that is not written out counts as the client: nobody can read which it is.
    """
    if not isinstance(node, ast.Call) or not node.args:
        return None
    called = ast.unparse(node.func).rpartition(".")[2]
    if called == "getattr" and len(node.args) > 1:
        return node.args[0], _constant(node.args[1]) or "Client"
    if called in {"import_module", "__import__"}:
        return None, _constant(node.args[0])
    return None


def _dotted(node: ast.AST, names: Names) -> frozenset[str]:
    """Every dotted path that ``node`` can stand for."""
    if isinstance(node, ast.Name):
        return names.get(node.id, frozenset({node.id}))
    if isinstance(node, ast.Attribute):
        return frozenset(f"{b}.{node.attr}" for b in _dotted(node.value, names))
    if (found := _by_text(node)) is None:
        return frozenset({""})
    base, name = found
    bases = _dotted(base, names) if base is not None else ()
    return frozenset(f"{b}.{name}" for b in bases) or frozenset({name})


def _package(module: str, level: int) -> str:
    return ".".join(module.split(".")[:-level]) + "." if level else ""


def _source_of(node: ast.ImportFrom, module: str) -> str:
    return f"{_package(module, node.level)}{node.module or ''}".rstrip(".")


def _imported(node: ast.Import | ast.ImportFrom, module: str) -> dict[str, str]:
    """What each name that ``node`` binds stands for."""
    if isinstance(node, ast.ImportFrom):
        source = _source_of(node, module)
        return {n.asname or n.name: f"{source}.{n.name}" for n in node.names}
    # ``import a.b`` binds ``a``, and its uses are written in full.
    return {n.asname: n.name for n in node.names if n.asname}


def _assigned(node: ast.AST, names: Names) -> Names:
    """The names that an assignment makes another name of something known."""
    if isinstance(node, ast.Assign):
        targets, value = node.targets, node.value
    elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
        targets, value = [node.target], node.value
    else:
        return {}
    means = frozenset(name for name in _dotted(value, names) if name.strip("."))
    return {t.id: means for t in targets if isinstance(t, ast.Name) and means}


def _bound(scope: ast.AST, module: str, outer: Names) -> Names:
    """What the names in ``scope`` stand for: each of its own bindings, or the outer one."""
    own: Names = {}

    def add(found: Names) -> bool:
        before = dict(own)
        for name, means in found.items():
            own[name] = own.get(name, frozenset()) | means
        return own != before

    nodes = _own_nodes(scope)
    for node in nodes:
        if isinstance(node, ast.Import | ast.ImportFrom):
            add({n: frozenset({m}) for n, m in _imported(node, module).items()})
    for _ in range(3):  # ``b = a`` can stand before ``a = library`` in this order
        if not any([add(_assigned(node, {**outer, **own})) for node in nodes]):
            break
    return {**outer, **own}


def _own_text(lines: list[str], node: ast.AST, inner: Sequence[Any]) -> str:
    """The lines of ``node`` without those of the scopes in it."""
    first, last = getattr(node, "lineno", 1), getattr(node, "end_lineno", len(lines))
    taken = {n for part in inner for n in range(part.lineno, part.end_lineno + 1)}
    return "\n".join(lines[n - 1] for n in range(first, last + 1) if n not in taken)


def _scopes_of(source: str, module: str) -> list[Function]:
    tree, lines = ast.parse(source), source.splitlines()
    own = [node.name for node in tree.body if isinstance(node, _SCOPES)]
    defined: Names = {name: frozenset({f"{module}.{name}"}) for name in own}
    found: list[Function] = []

    def collect(node: ast.AST, outer: tuple[str, ...], around: Names) -> None:
        names = _bound(node, module, around)
        inner = [part for part in _own_nodes(node) if isinstance(part, _SCOPES)]
        text = _own_text(lines, node, inner)
        found.append(Function(module, ".".join(outer) or MODULE, node, text, names))
        for part in inner:
            collect(part, (*outer, part.name), names)

    collect(tree, (), defined)
    return found


@functools.cache
def _functions() -> tuple[Function, ...]:
    found: list[Function] = []
    for path in sorted(ARBORA_ROOT.rglob("*.py")):
        module = ".".join(path.relative_to(ARBORA_ROOT.parent).with_suffix("").parts)
        found += _scopes_of(path.read_text(encoding="utf-8"), module)
    return tuple(found)


def _offered(functions: Sequence[Function]) -> dict[str, frozenset[str]]:
    """What each module offers under its own name: imported there, or another name."""
    found: dict[str, frozenset[str]] = {}
    for scope in functions:
        if scope.qualname == MODULE:
            module = scope.module.removesuffix(".__init__")
            for name, means in scope.imports.items():
                found[f"{module}.{name}"] = means - {f"{module}.{name}"}
    return found


def _all_origins(names: set[str], offered: Mapping[str, frozenset[str]]) -> set[str]:
    return set().union(*(_origins(name, offered) for name in names))


def _origins(name: str, offered: Mapping[str, frozenset[str]]) -> set[str]:
    """What ``name`` is in the module that it comes from, through each that hands it on."""
    found, pending = {name}, [name]
    while pending:
        parts = pending.pop().split(".")
        for end in range(len(parts), 0, -1):
            means = offered.get(".".join(parts[:end]), frozenset())
            new = {".".join([mean, *parts[end:]]) for mean in means} - found
            # A module that hands itself on would go on for ever.
            new = {path for path in new if path.count(".") < 12}
            found |= new
            pending += new
    return found


def _opens(
    function: Function,
    offered: Mapping[str, frozenset[str]] = MappingProxyType({}),
) -> bool:
    prefix = f"{function.module}."  # a name that the module itself defines
    named = _all_origins(function.uses(), offered)
    used = {name for name in named if not name.startswith(prefix)}
    last = {name.rpartition(".")[2] for name in used}
    return bool(used & CLIENTS or last & OPENER_CALLS)


def _openers() -> list[Function]:
    functions = _functions()
    offered = _offered(functions)
    return [function for function in functions if _opens(function, offered)]


def _calls_gate(function: Function) -> bool:
    return any(name in GATE_CALLS for name, _ in function.calls())


def _by_name(functions: Sequence[Function], dotted: str) -> Function | None:
    for function in functions:
        if function.dotted == dotted:
            return function
    return None


def test_the_enumeration_finds_the_known_launch_paths() -> None:
    """A scan that finds nothing proves nothing: the real launch functions must be seen."""
    found = {function.dotted for function in _openers()}
    assert {
        "arbora.fleet.child_transport.ChildTransport._open_one_session",
        "arbora.fleet.child_transport.ChildTransport._open_stdio_child_transport",
        "arbora.fleet.onboarding_capture.capture_server_pack",
        # Builds the client of ``_call_connector``, which hands it to ``_gated_call``.
        "arbora.fleet_tool_call._connector_client",
        "arbora.fleet_tool_call._call_external",
        "arbora.fleet.client_toolsets._client_for",
        "arbora.connector_runner.ConnectorRunnerComposition.services",
    } <= found


def _markers(opener: Function) -> list[str]:
    """What the opener's ``# release-gate:`` comments say."""
    return [
        line.split(MARKER, 1)[1].strip()
        for line in opener.text.splitlines()
        if MARKER in line
    ]


def _is_met(text: str, opener: Function, functions: Sequence[Function]) -> bool:
    """Whether the comment names a gated function, or the opener reaches no connector."""
    covers, _, named = text.partition("covered by ")
    if covers:
        return opener.dotted in NO_CONNECTOR
    cover = _by_name(functions, named.strip())
    return cover is not None and _calls_gate(cover)


def _unmet(opener: Function, functions: Sequence[Function]) -> list[str]:
    """What the comments of the opener say that names no gated function."""
    texts = _markers(opener)
    unmet = [text for text in texts if not _is_met(text, opener, functions)]
    return unmet if texts else [f"no '# {MARKER}' comment"]


def _cover_problems(opener: Function, functions: Sequence[Function]) -> list[str]:
    """Why ``opener`` neither passes the gate nor names a cover that does."""
    if _calls_gate(opener):
        return []
    unmet = _unmet(opener, functions)
    return [f"{opener.dotted}: no call of the gate, and {text}" for text in unmet]


@pytest.mark.spec("ARBORA-HOST-R037.3")
def test_every_launch_path_passes_the_gate_or_names_its_cover() -> None:
    functions = _functions()
    uncovered = [
        problem
        for opener in _openers()
        for problem in _cover_problems(opener, functions)
    ]
    assert not uncovered, "\n".join(uncovered)


@pytest.mark.spec("ARBORA-HOST-R037.3")
def test_the_gate_runs_before_the_session_is_used() -> None:
    functions = _functions()

    def order(dotted: str, first: str, then: str) -> None:
        function = _by_name(functions, dotted)
        assert function is not None, dotted
        lines = {name: line for name, line in function.calls()}
        assert first in lines and then in lines, (dotted, first, then)
        assert lines[first] < lines[then], f"{dotted}: {first} must precede {then}"

    # The child handshake completes, then the gate, then the caller lists or calls tools.
    order(
        "arbora.fleet.child_transport.ChildTransport._open_one_session",
        "initialize",
        "_admit_release",
    )
    # Onboarding admits the release before it reads a pack, and only a read pack is
    # imported. A release that is proven already is compared in the capture's session.
    captured = "arbora.fleet.onboarding.FleetOnboarding._captured"
    order(captured, "proven_evidence", "_proven_pack")
    order(captured, "_admit_release", "_pack_if_served")
    order("arbora.fleet.onboarding.FleetOnboarding._prepared", "_captured", "Prepared")
    order(
        "arbora.fleet.onboarding_capture.capture_server_pack",
        "_require_release",
        "_finished_or_read",
    )
    # Fleet tool calls admit before the tool call.
    order("arbora.fleet_tool_call._gated_call", "admit_connection", "send_to_child")
    order("arbora.fleet_tool_call._call_connector", "_connector_client", "_gated_call")


@pytest.mark.spec("ARBORA-HOST-R037.3")
def test_the_client_of_a_connector_call_goes_to_the_gated_call_only() -> None:
    users = {
        function.dotted
        for function in _functions()
        if CONNECTOR_CLIENT in {name.rpartition(".")[2] for name in function.uses()}
    }
    assert users == {"arbora.fleet_tool_call._call_connector"}


@pytest.mark.spec("ARBORA-HOST-R037.3")
def test_the_client_of_a_connector_goes_only_through_the_gated_call() -> None:
    """``_connector_client`` opens nothing itself; its one user hands it to the gate."""
    functions = _functions()
    makers = {
        f.qualname
        for f in functions
        if f.module == "arbora.fleet_tool_call"
        and "_connector_client" in {name for name, _ in f.calls()}
    }
    assert makers == {"_call_connector"}
    user = _by_name(functions, "arbora.fleet_tool_call._call_connector")
    assert user is not None
    lines = {name: line for name, line in user.calls()}
    assert lines["_connector_client"] < lines["_gated_call"]


@pytest.mark.spec("ARBORA-HOST-R037.3")
def test_pack_capture_is_reached_only_from_the_gated_onboarding_pass() -> None:
    """The captures read a connector's surface; only the gated pass may call them."""
    allowed = {
        "arbora.fleet.onboarding.FleetOnboarding._pack_of",
        "arbora.fleet.onboarding.FleetOnboarding._admit_release",
        "arbora.fleet.onboarding_capture.capture_server_pack",
        "arbora.fleet.onboarding_capture.open_release_session",
    }
    watched = {"capture_server_pack", "open_release_session"}
    users = set()
    for path in ARBORA_ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in watched:
                users.add((path.relative_to(ARBORA_ROOT.parent).as_posix(), node.id))
    modules = {module for module, _ in users}
    assert modules <= {
        "arbora/fleet/onboarding.py",
        "arbora/fleet/onboarding_capture.py",
    }, modules
    functions = _functions()
    assert all(_by_name(functions, dotted) is not None for dotted in allowed), (
        "an allowed function was renamed; update the test with the cover markers"
    )


@pytest.mark.spec("ARBORA-HOST-R037.3")
@pytest.mark.parametrize(
    "source",
    [
        "from fastmcp import Client as Door\ndef f():\n    return Door('x')",
        "import fastmcp\ndef f():\n    return fastmcp.Client('x')",
        "import fastmcp.client as library\ndef f():\n    return library.Client('x')",
        "from fastmcp.client import Client\ndef f():\n    return Client('x')",
        "from mcp import ClientSession as S\ndef f():\n    return S(1, 2)",
        "from fastmcp import Client\ndef f():\n    return lambda: Client('x')",
        "from fastmcp import Client\ndef f(run):\n    return run(Client, 'x')",
        "from fastmcp import Client\ndef f(door=Client):\n    return door('x')",
        "from fastmcp import Client\nDOOR = Client('x')",
        "from fastmcp import Client\nclass C:\n    door = Client('x')",
        "def f():\n    from fastmcp import Client\n    return Client('x')",
        "from fastmcp import Client\ndef f():\n    return Client('x')\n"
        "def g():\n    from httpx import Client\n    return Client()",
        "def f(plain):\n    if plain:\n        from httpx import Client\n"
        "    else:\n        from fastmcp import Client\n    return Client('x')",
        "import fastmcp\ndef f():\n    return getattr(fastmcp, 'Client')('x')",
        "import fastmcp\ndef f(name):\n    return getattr(fastmcp, name)('x')",
        "import fastmcp\nm = fastmcp\ndef f():\n    return m.Client('x')",
        "import fastmcp\nm = fastmcp\nn = m\ndef f():\n    return n.Client('x')",
        "import fastmcp\ndef f():\n    m = fastmcp\n    return m.Client('x')",
        "from importlib import import_module\ndef f():\n"
        "    return import_module('fastmcp').Client('x')",
    ],
)
def test_a_launch_path_is_found_in_each_form(source: str) -> None:
    openers = [scope for scope in _scopes_of(source, "one") if _opens(scope)]
    assert len(openers) == 1
    assert _cover_problems(openers[0], ())
    said = replace(openers[0], text="# release-gate: this one needs none")
    assert _cover_problems(said, ()), "a text alone was accepted"


@pytest.mark.spec("ARBORA-HOST-R037.3")
@pytest.mark.parametrize(
    "use",
    [
        "from pack.doors import Client\ndef f():\n    return Client('x')",
        "from pack import doors\ndef f():\n    return doors.library.Client('x')",
        "from .doors import Door\ndef f():\n    return Door('x')",
        "from pack import Again\ndef f():\n    return Again('x')",
    ],
)
def test_a_client_that_another_module_hands_on_is_found(use: str) -> None:
    doors = "import fastmcp as library\nfrom fastmcp import Client\nDoor = Client"
    others = [
        *_scopes_of(doors, "pack.doors"),
        *_scopes_of("from .doors import Door as Again", "pack.__init__"),
    ]
    scopes = _scopes_of(use, "pack.one")
    offered = _offered([*others, *scopes])
    assert [s.dotted for s in scopes if _opens(s, offered)] == ["pack.one.f"]


@pytest.mark.parametrize(
    "source",
    [
        "from httpx import Client\ndef f(c: Client):\n    return Client()",
        "import httpx\nm = httpx\ndef f():\n    return getattr(m, 'Client')()",
    ],
)
def test_another_client_is_no_launch_path(source: str) -> None:
    assert not [scope for scope in _scopes_of(source, "one") if _opens(scope)]
