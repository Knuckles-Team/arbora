"""Fail when arbora product code names a connector (ARBORA-FLEET-R124).

A connector is reached by what it declares (capability, pack data, dashboard card),
never by the name it happens to ship under. The names this gate forbids are read
from the connector registry at run time: the ``connectors`` group of the workspace
manifest, through the one registry reader the fleet coverage gate already uses
(``arbora/fleet/coverage.py``). There is no list of names, and no exceptions file, in
this repository. A connector the registry gains is forbidden from the next run on.

Scanned: every string literal of every ``arbora/**/*.py`` module on disk, tracked or not
(``__pycache__`` excepted), except docstrings (comments are not literals). A literal
names a connector when it contains a registered server id as a whole token, or that id
with the family suffix the fleet adds when it has none. Product words that are not ids
(a platform name such as the identity provider or the observability backend) are not
connector names, and an id's shortened stem is not matched.

Not scanned: tests, skills and prompts (use-case text for a model, not behaviour).
A finding is fixed by reading the capability or the pack data instead.

    python3 scripts/check_connector_names.py            scan the working tree
    python3 scripts/check_connector_names.py PATH...    scan only those files

The registry is exactly ``$ARBORA_CONNECTOR_REGISTRY`` when that is set, else ``../workspace.yml``
of the checkout, else the runtime copy under ``$ARBORA_CONFIG_DIR`` or
``~/.config/arbora``. Without one the gate cannot run: it prints CANNOT RUN and exits 2.
Only inside a plain ``git commit`` on a developer's machine it prints NOT RUN and lets the
commit go on; git names its index to the hooks of a commit, and nothing else does.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

GATE = "connector-names"
_SUFFIXES = ("-mcp", "-agent", "-api")
ROOT = Path(__file__).resolve().parent.parent


def _in_a_plain_commit() -> bool:
    """Whether a developer's ``git commit`` runs this hook, and nobody asked for the gate."""
    hosted = os.environ.get("CI", "") not in ("", "0", "false", "no")
    return "GIT_INDEX_FILE" in os.environ and not hosted


def _unavailable(reason: str) -> int:
    if _in_a_plain_commit():
        print(f"{GATE}: NOT RUN, this commit is not checked: {reason}", file=sys.stderr)
        return 0
    print(f"{GATE}: CANNOT RUN: {reason}", file=sys.stderr)
    return 2


def registry_path() -> Path | None:
    """The workspace manifest that holds the connector registry, if one is found."""
    explicit = os.environ.get("ARBORA_CONNECTOR_REGISTRY")
    if explicit:
        path = Path(explicit)
        return path if path.is_file() else None
    candidates = [ROOT.parent / "workspace.yml"]
    config_dir = os.environ.get("ARBORA_CONFIG_DIR") or str(
        Path.home() / ".config" / "arbora"
    )
    candidates.append(Path(config_dir) / "workspace.yml")
    return next((path for path in candidates if path.is_file()), None)


def _coverage() -> object:
    """The fleet coverage module, loaded by path: the one registry reader."""
    spec = importlib.util.spec_from_file_location(
        "arbora_fleet_coverage", ROOT / "arbora" / "fleet" / "coverage.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("arbora/fleet/coverage.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def forbidden_names(servers: Iterable[str]) -> dict[str, str]:
    """Every name derived from the registry, mapped to its registered server id.

    A connector is registered under its repository name and is served under that name
    with the family suffix the fleet adds (``-mcp``, ``-agent``, ``-api``), so each
    id forbids itself and, when it carries no such suffix, the suffixed forms.
    """
    names: dict[str, str] = {}
    for server in servers:
        names[server] = server
        if not server.endswith(_SUFFIXES):
            for suffix in _SUFFIXES:
                names.setdefault(server + suffix, server)
    return names


def _matcher(names: Iterable[str]) -> re.Pattern[str]:
    ordered = sorted(names, key=len, reverse=True)
    body = "|".join(re.escape(name) for name in ordered)
    return re.compile(rf"(?<![A-Za-z0-9_-])(?:{body})(?![A-Za-z0-9_]|-[A-Za-z]|-\d)")


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


def findings(
    source: str, pattern: re.Pattern[str], names: dict[str, str]
) -> Iterator[tuple[int, str]]:
    """``(line, server)`` for each literal of ``source`` that names a connector."""
    tree = ast.parse(source)
    skip = _docstrings(tree)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skip
        ):
            for hit in pattern.finditer(node.value):
                yield node.lineno, names[hit.group(0)]


def product_files(paths: list[str]) -> list[Path]:
    if paths:
        chosen = [Path(p) for p in paths]
        return [
            p
            for p in chosen
            if p.suffix == ".py" and p.parts and "arbora" in p.parts[:1]
        ]
    return sorted(
        path.relative_to(ROOT)
        for path in (ROOT / "arbora").rglob("*.py")
        if "__pycache__" not in path.parts
    )


def main(argv: list[str]) -> int:
    registry = registry_path()
    if registry is None:
        return _unavailable("no connector registry (workspace.yml) was found")
    try:
        import yaml  # noqa: F401
    except ImportError:
        return _unavailable("PyYAML is not installed")
    coverage = _coverage()
    try:
        servers = [c.server for c in coverage.registered_connectors(registry)]  # type: ignore[attr-defined]
    except coverage.FleetCoverageError as exc:  # type: ignore[attr-defined]
        print(f"{GATE}: the registry cannot be read: {exc}", file=sys.stderr)
        return 1
    if not servers:
        print(f"{GATE}: the registry holds no connector", file=sys.stderr)
        return 1
    names = forbidden_names(servers)
    pattern = _matcher(names)
    failed = 0
    for path in product_files(argv):
        try:
            source = (ROOT / path).read_text(encoding="utf-8")
            hits = sorted(set(findings(source, pattern, names)))
        except (OSError, SyntaxError) as exc:
            print(f"{GATE}: {path}: cannot be scanned: {exc}", file=sys.stderr)
            failed += 1
            continue
        for line, server in hits:
            failed += 1
            print(
                f"{path}:{line}: names the connector {server!r}; read its declared "
                "capability or pack data instead (ARBORA-FLEET-R124)",
                file=sys.stderr,
            )
    if failed:
        print(f"{GATE}: {failed} finding(s)", file=sys.stderr)
        return 1
    print(f"{GATE}: ok ({len(servers)} registered connectors, {len(names)} names)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
