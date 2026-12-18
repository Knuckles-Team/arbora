#!/usr/bin/env python
"""Generate the arbora verbose action manifest (CONCEPT:MERISTEM-ECO.mcp.tool-mode-standardization).

arbora is a thin action-routed MCP wrapper over the API gateway's action core
(``_execute_tool``). Unlike a connector it has no per-method client to introspect
and its tools use bespoke action dispatch, so there's no manifest for the shared
``register_verbose_tools`` to read. This script harvests one — statically — so the
verbose 1:1 surface (one tool per CRUD action, e.g. ``graph_write_add_node``) can
be generated like any other agent.

For each action-routed tool in ``ACTION_TOOL_ROUTES`` it collects a static
``Literal[...]`` action annotation plus action string literals from the tool's
source: comparisons, closed callable dispatch maps, ``resolve_action`` calls, and
focused helpers that receive the public action value. Module-level constants and
closure-owned dispatch maps are resolved from the registered callable itself;
descriptions are never action authority. A tool with no discoverable actions is a
single operation (``graph_query`` takes a query, not an action) and is emitted as
one verbose op with ``action=None``.

Output: ``arbora/mcp_server/backing/_arbora_action_manifest.py`` (``ARBORA_ACTIONS``).
Regenerate after changing the arbora tool surface. The emitted file is
formatted in place with ``ruff format``, so a no-change regeneration is a
byte-level no-op rather than a whole-file reformat diff (D-KCI-6).
"""

from __future__ import annotations

import ast
import inspect
import json
import shutil
import subprocess  # nosec B404 - only runs the repo formatter with a fixed argv, no shell
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, get_args, get_origin, get_type_hints

# Resolve ``arbora`` from THIS repo (the script's own tree), not the
# editable-installed copy that ``sys.path[0]`` would otherwise prefer when the
# script is run from a worktree — otherwise the regenerated manifest reflects the
# wrong checkout and silently misses newly-added actions.
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_DISCOVERY = {"list_actions", "help", "actions"}


def _resolve_const(name: str, namespace: dict) -> set[str]:
    val = namespace.get(name)
    if isinstance(val, (frozenset, set, list, tuple, dict)):
        return {v for v in val if isinstance(v, str)}
    return set()


def _literal_strings(node: ast.AST) -> set[str]:
    if not isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return set()
    return {
        item.value
        for item in node.elts
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }


def _literal_dispatch_keys(node: ast.AST) -> set[str]:
    if not isinstance(node, ast.Dict):
        return set()
    return {
        key.value
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Constant)
        and isinstance(key.value, str)
        and not isinstance(value, ast.Constant)
    }


def _dispatch_keys(value: object) -> set[str]:
    if not isinstance(value, dict) or not all(
        callable(item) for item in value.values()
    ):
        return set()
    return {key for key in value if isinstance(key, str)}


def _action_root_step(node: ast.AST, aliases: set[str]) -> tuple[bool, list[ast.AST]]:
    if isinstance(node, ast.Name):
        return node.id == "action" or node.id in aliases, []
    if isinstance(node, ast.Attribute):
        direct = (
            node.attr == "action"
            and isinstance(node.value, ast.Name)
            and node.value.id in aliases
        )
        return direct, [node.value]
    if isinstance(node, ast.Call):
        return False, [node.func, *node.args]
    if isinstance(node, ast.BoolOp):
        return False, list(node.values)
    if isinstance(node, ast.IfExp):
        return False, [node.body, node.orelse]
    return False, []


def _roots_at_action(node: ast.AST, aliases: set[str]) -> bool:
    """True if ``node`` is ``action``/a known alias, possibly wrapped in the
    common normalization idiom: ``(action or "default").strip().lower()``,
    ``str(action or "")``, attribute/method chains, or boolean-or fallbacks.
    Handles the ``action_key = ...`` / ``action_norm = ...`` pattern several
    action-routed tools use instead of comparing ``action`` directly — without
    this, ``harvest_actions`` silently sees zero actions for those tools and
    the generated manifest collapses them to a single ``action=None`` op.
    """
    seen: set[int] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        matched, children = _action_root_step(current, aliases)
        if matched:
            return True
        stack.extend(children)
    return False


def _callable_namespace(func: object) -> dict[str, object]:
    namespace = dict(getattr(func, "__globals__", {}))
    closure = getattr(func, "__closure__", None)
    code = getattr(func, "__code__", None)
    if closure and code:
        for name, cell in zip(code.co_freevars, closure, strict=True):
            try:
                namespace[name] = cell.cell_contents
            except ValueError:
                continue
    return namespace


def _resolve_callable(node: ast.AST, namespace: dict[str, object]) -> object | None:
    if isinstance(node, ast.Name):
        value = namespace.get(node.id)
        return value if callable(value) else None
    return None


def _source_tree(func: object) -> ast.Module | None:
    if not callable(func):
        return None
    try:
        import textwrap

        return ast.parse(textwrap.dedent(inspect.getsource(func)))
    except (OSError, TypeError, SyntaxError):
        return None


def _assignment_targets(node: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    return node.targets if isinstance(node, ast.Assign) else [node.target]


def _local_dispatch_mappings(tree: ast.Module) -> dict[str, set[str]]:
    local_mappings: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        keys = _literal_dispatch_keys(node.value) if node.value is not None else set()
        if not keys:
            continue
        local_mappings.update(
            (target.id, keys)
            for target in _assignment_targets(node)
            if isinstance(target, ast.Name)
        )
    return local_mappings


def _returned_mapping_keys(func: object) -> set[str]:
    """Return literal keys from a helper that owns an action dispatch mapping."""

    tree = _source_tree(func)
    if tree is None:
        return set()
    local_mappings = _local_dispatch_mappings(tree)
    result: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Return) or node.value is None:
            continue
        result |= _literal_dispatch_keys(node.value)
        if isinstance(node.value, ast.Name):
            result |= local_mappings.get(node.value.id, set())
    return result


def _parameter_names(func: object) -> list[str]:
    if not callable(func):
        return []
    try:
        return list(inspect.signature(func).parameters)
    except (TypeError, ValueError):
        return []


def _root_parameters_for_call(
    node: ast.Call,
    callee: object,
    roots: set[str],
    *,
    positional_offset: int = 0,
) -> set[str]:
    parameters = _parameter_names(callee)
    rooted: set[str] = set()
    for index, argument in enumerate(node.args[positional_offset:]):
        parameter_index = index
        if parameter_index < len(parameters) and _roots_at_action(argument, roots):
            rooted.add(parameters[parameter_index])
    for keyword in node.keywords:
        if keyword.arg in parameters and _roots_at_action(keyword.value, roots):
            rooted.add(keyword.arg)
    return rooted


def _hint_actions(func: object, roots: set[str]) -> tuple[set[str], bool]:
    try:
        hints = get_type_hints(func)
    except (NameError, TypeError):
        hints = {}
    actions: set[str] = set()
    for parameter in roots:
        action_type = hints.get(parameter)
        if get_origin(action_type) is Literal:
            actions.update(
                value for value in get_args(action_type) if isinstance(value, str)
            )
    return actions, bool(actions)


def _named_targets(node: ast.Assign | ast.AnnAssign) -> set[str]:
    return {
        target.id
        for target in _assignment_targets(node)
        if isinstance(target, ast.Name)
    }


def _record_call_assignment_facts(
    value: ast.Call,
    targets: set[str],
    namespace: dict[str, object],
    aliases: set[str],
    factories: dict[str, object],
    carriers: set[str],
) -> None:
    factory = _resolve_callable(value.func, namespace)
    if factory is not None:
        factories.update((target, factory) for target in targets)
    carries_action = any(
        keyword.arg == "action" and _roots_at_action(keyword.value, aliases)
        for keyword in value.keywords
    )
    if carries_action:
        carriers.update(targets)


def _record_assignment_facts(
    node: ast.Assign | ast.AnnAssign,
    namespace: dict[str, object],
    constants: dict[str, set[str]],
    factories: dict[str, object],
    aliases: set[str],
    carriers: set[str],
) -> None:
    value = node.value
    if value is None:
        return
    targets = _named_targets(node)
    values = _literal_strings(value) | _literal_dispatch_keys(value)
    if values:
        constants.update((target, values) for target in targets)
        return
    if _roots_at_action(value, aliases):
        aliases.update(targets)
        return
    if not isinstance(value, ast.Call):
        return
    _record_call_assignment_facts(
        value, targets, namespace, aliases, factories, carriers
    )


def _assignment_facts(
    tree: ast.Module,
    namespace: dict[str, object],
    roots: set[str],
) -> tuple[dict[str, set[str]], dict[str, object], set[str], set[str]]:
    constants: dict[str, set[str]] = {}
    factories: dict[str, object] = {}
    aliases = set(roots)
    carriers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            _record_assignment_facts(
                node, namespace, constants, factories, aliases, carriers
            )
    return constants, factories, aliases, carriers


def _is_action_reference(node: ast.AST, aliases: set[str]) -> bool:
    if isinstance(node, ast.Name):
        return node.id in aliases
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "action"
        and isinstance(node.value, ast.Name)
        and node.value.id in aliases
    )


def _equality_actions(node: ast.Compare, aliases: set[str]) -> set[str]:
    if len(node.comparators) != 1 or not isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
        return set()
    left, right = node.left, node.comparators[0]
    result: set[str] = set()
    if _is_action_reference(left, aliases) and isinstance(right, ast.Constant):
        if isinstance(right.value, str):
            result.add(right.value)
    if _is_action_reference(right, aliases) and isinstance(left, ast.Constant):
        if isinstance(left.value, str):
            result.add(left.value)
    return result


def _membership_actions(
    node: ast.Compare,
    aliases: set[str],
    constants: dict[str, set[str]],
    namespace: dict[str, object],
) -> tuple[set[str], bool]:
    if len(node.comparators) != 1 or not isinstance(node.ops[0], (ast.In, ast.NotIn)):
        return set(), False
    if not _is_action_reference(node.left, aliases):
        return set(), False
    candidate = node.comparators[0]
    if isinstance(candidate, (ast.Tuple, ast.List, ast.Set)):
        actions = _literal_strings(candidate)
    elif isinstance(candidate, ast.Name):
        actions = constants.get(candidate.id, set()) | _resolve_const(
            candidate.id, namespace
        )
    else:
        actions = set()
    return actions, isinstance(node.ops[0], ast.NotIn)


def _mapping_actions(
    node: ast.AST,
    aliases: set[str],
    constants: dict[str, set[str]],
    factories: dict[str, object],
    namespace: dict[str, object],
) -> tuple[set[str], bool]:
    if not (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and len(node.args) == 1
        and _roots_at_action(node.args[0], aliases)
    ):
        return set(), False
    owner = node.func.value
    if not isinstance(owner, ast.Name):
        return _literal_dispatch_keys(owner), True
    actions = constants.get(owner.id, set()) | _dispatch_keys(namespace.get(owner.id))
    factory = factories.get(owner.id)
    if factory is not None:
        actions |= _returned_mapping_keys(factory)
    return actions, True


def _resolver_actions(
    node: ast.AST,
    constants: dict[str, set[str]],
    namespace: dict[str, object],
) -> tuple[set[str], bool]:
    if not (
        isinstance(node, ast.Call)
        and getattr(node.func, "id", None) == "resolve_action"
        and len(node.args) >= 2
    ):
        return set(), False
    candidate = node.args[1]
    if isinstance(candidate, (ast.Tuple, ast.List, ast.Set)):
        return _literal_strings(candidate), True
    if isinstance(candidate, ast.Name):
        return (
            constants.get(candidate.id, set())
            | _resolve_const(candidate.id, namespace),
            True,
        )
    return set(), True


def _return_call_ids(tree: ast.Module) -> set[int]:
    return {
        id(call)
        for result in ast.walk(tree)
        if isinstance(result, ast.Return) and result.value is not None
        for call in ast.walk(result.value)
        if isinstance(call, ast.Call)
    }


def _loop_helpers(loop: ast.For, namespace: dict[str, object]) -> list[object]:
    if not isinstance(loop.iter, (ast.Tuple, ast.List)):
        return []
    return [
        helper
        for item in loop.iter.elts
        if (helper := _resolve_callable(item, namespace)) is not None
    ]


def _loop_action_calls(loop: ast.For) -> list[ast.Call]:
    if not isinstance(loop.target, ast.Name):
        return []
    return [
        node
        for statement in loop.body
        for node in ast.walk(statement)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == loop.target.id
    ]


def _harvest_helper_calls(
    helpers: list[object],
    calls: list[ast.Call],
    aliases: set[str],
    seen: set[tuple[int, tuple[str, ...]]],
) -> set[str]:
    actions: set[str] = set()
    for helper in helpers:
        for call in calls:
            roots = _root_parameters_for_call(call, helper, aliases)
            if roots:
                actions |= _harvest_actions(helper, roots, seen)
    return actions


def _iterated_helper_actions(
    tree: ast.Module,
    namespace: dict[str, object],
    aliases: set[str],
    seen: set[tuple[int, tuple[str, ...]]],
) -> set[str]:
    actions: set[str] = set()
    for loop in (node for node in ast.walk(tree) if isinstance(node, ast.For)):
        actions |= _harvest_helper_calls(
            _loop_helpers(loop, namespace), _loop_action_calls(loop), aliases, seen
        )
    return actions


def _follows_action_helper(
    call: ast.Call, callee: object, return_calls: set[int]
) -> bool:
    name = getattr(callee, "__name__", "")
    return (
        id(call) in return_calls
        or name.startswith("_resolve_")
        or name.endswith("_action_or_error")
    )


def _recursive_call_actions(
    node: ast.AST,
    func: object,
    namespace: dict[str, object],
    aliases: set[str],
    carriers: set[str],
    return_calls: set[int],
    seen: set[tuple[int, tuple[str, ...]]],
) -> set[str]:
    if not isinstance(node, ast.Call):
        return set()
    actions: set[str] = set()
    callee = _resolve_callable(node.func, namespace)
    if (
        callee is not None
        and callee is not func
        and _follows_action_helper(node, callee, return_calls)
    ):
        roots = _root_parameters_for_call(node, callee, aliases)
        if roots:
            actions |= _harvest_actions(callee, roots, seen)
    if not node.args:
        return actions
    delegated = _resolve_callable(node.args[0], namespace)
    if delegated is None:
        return actions
    roots = _root_parameters_for_call(
        node, delegated, aliases | carriers, positional_offset=1
    )
    if roots:
        actions |= _harvest_actions(delegated, roots, seen)
    return actions


def _harvest_actions(
    func: object,
    root_parameters: set[str],
    seen: set[tuple[int, tuple[str, ...]]],
) -> set[str]:
    """Harvest action authorities reachable from one callable.

    Current Arbora tools delegate through exact dispatch mappings and focused
    helper functions.  Follow only data flow rooted at the public action
    parameter; prose descriptions and unrelated string dictionaries are never
    treated as authority.
    """

    identity = (id(func), tuple(sorted(root_parameters)))
    if identity in seen:
        return set()
    seen.add(identity)
    parameters = set(_parameter_names(func))
    if not root_parameters & parameters:
        return set()
    actions, has_closed_authority = _hint_actions(func, root_parameters)
    tree = _source_tree(func)
    if tree is None:
        return actions
    ns = _callable_namespace(func)
    local_constants, mapping_factories, action_aliases, action_carriers = (
        _assignment_facts(tree, ns, root_parameters)
    )
    return_calls = _return_call_ids(tree)
    actions |= _iterated_helper_actions(tree, ns, action_aliases, seen)

    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            actions |= _equality_actions(node, action_aliases)
            found, closed = _membership_actions(
                node, action_aliases, local_constants, ns
            )
            actions |= found
            has_closed_authority |= closed
        found, closed = _mapping_actions(
            node, action_aliases, local_constants, mapping_factories, ns
        )
        actions |= found
        has_closed_authority |= closed
        found, closed = _resolver_actions(node, local_constants, ns)
        actions |= found
        has_closed_authority |= closed
        if not has_closed_authority:
            actions |= _recursive_call_actions(
                node,
                func,
                ns,
                action_aliases,
                action_carriers,
                return_calls,
                seen,
            )
    return actions - _DISCOVERY


def harvest_actions(func) -> set[str]:
    """Action literals reachable from one tool's canonical action parameter."""

    if func is None:
        return set()
    return _harvest_actions(func, {"action"}, set())


def _validate_operations(ops: list[dict]) -> None:
    """Reject duplicate identities or verbose names before generation."""

    identities: set[tuple[str, str | None]] = set()
    names: dict[str, tuple[str, str | None]] = {}
    for entry in ops:
        identity = (entry["tool"], entry["action"])
        if identity in identities:
            raise RuntimeError(f"duplicate Arbora operation identity: {identity!r}")
        identities.add(identity)
        previous = names.setdefault(entry["name"], identity)
        if previous != identity:
            raise RuntimeError(
                f"conflicting Arbora verbose name {entry['name']!r}: "
                f"{previous!r} vs {identity!r}"
            )


@contextmanager
def canonical_surface() -> Iterator[Any]:
    """Build the canonical action-routed surface in isolation; yield :mod:`arbora.mcp_server.runtime`.

    The host built for it is private to the build, route table included.
    """
    from arbora.mcp_server import runtime
    from arbora.mcp_server.host_context import build_host_context

    host = build_host_context()
    runtime._build_server(bootstrap=False, canonical_surface=True, host=host)
    yield runtime, host.caches.tools


def build_manifest() -> list[dict]:
    from arbora.mcp_server.backing.optional_tool_features import OPTIONAL_TOOL_ACTIONS

    # The low-level engine_<domain> tools (CONCEPT:MERISTEM-ECO.mcp.full-api-mcp-surface) are generic
    # client-introspection dispatchers — their actions are NOT string literals in
    # source (harvest_actions can't see them), so enumerate them from the engine
    # surface manifest instead (CONCEPT:MERISTEM-KG.compute.engine-surface-manifest).
    from arbora.mcp_server.backing.tools.engine_tools import ENGINE_DOMAINS

    if not ENGINE_DOMAINS:
        # ENGINE_DOMAINS is populated by introspecting the installed
        # `medulla` client (see engine_tools._discover_domains); an
        # empty dict here means that import failed and EVERY engine_<domain>
        # tool — and every engine_<domain>_<method> verbose op derived from it
        # — will be silently absent from this run's manifest. This is the
        # dominant known cause of a badly shrunken regen (a box missing the
        # medulla wheel/numeric-kernel extra); `main()` treats a net
        # entry-count regression as fatal, but this loud print fires even when
        # some other addition happens to offset the loss in the final count.
        raise RuntimeError(
            "ENGINE_DOMAINS is empty: the medulla client surface is "
            "unavailable, so authoritative manifest generation cannot proceed"
        )

    engine_actions: dict[str, set[str]] = {
        f"engine_{domain}": set(methods) for domain, methods in ENGINE_DOMAINS.items()
    }

    with canonical_surface() as (runtime, tools):
        ops: list[dict] = []
        for tool in sorted(tools.routes):
            func = tools.get(tool)
            if tool in engine_actions:
                actions = engine_actions[tool]
            else:
                actions = harvest_actions(func) if func else set()
            if actions:
                for action in sorted(actions):
                    ops.append(
                        {
                            "tool": tool,
                            "action": action,
                            "name": f"{tool}_{action}",
                        }
                    )
            else:
                # Single-operation tool (no action switch) — itself is the verbose op.
                ops.append({"tool": tool, "action": None, "name": tool})
        actions_by_tool: dict[str, set[str]] = {}
        for entry in ops:
            if entry["action"] is not None:
                actions_by_tool.setdefault(entry["tool"], set()).add(entry["action"])
        for tool, optional_actions in OPTIONAL_TOOL_ACTIONS.items():
            actual = actions_by_tool.get(tool)
            expected = set(optional_actions)
            if actual is not None and actual != expected:
                raise RuntimeError(
                    f"optional tool {tool!r} action declaration drift: "
                    f"runtime={sorted(actual)}, declared={sorted(expected)}"
                )
            if actual is None:
                ops.extend(
                    {
                        "tool": tool,
                        "action": action,
                        "name": f"{tool}_{action}",
                    }
                    for action in optional_actions
                )
        _validate_operations(ops)
        return sorted(ops, key=lambda entry: entry["name"])


def _format_in_place(path: Path) -> None:
    """Run the repo formatter over the emitted file.

    The generator writes one dict per line; `ruff format` then applies the repo's
    own line-length wrapping (`[tool.ruff] line-length = 88`), which explodes the
    longer entries across several lines. Deferring to the formatter — rather than
    reimplementing its wrapping — is what makes a no-change regeneration a
    byte-level no-op against the checked-in, formatter-owned file (D-KCI-6).

    A missing formatter is loud and fatal: emitting an unformatted manifest would
    silently reintroduce the very diff-noise this exists to remove, and the next
    `ruff-format` hook would rewrite the file anyway.
    """
    ruff = shutil.which("ruff")
    if ruff is None:
        raise RuntimeError(
            f"cannot format {path}: 'ruff' is not on PATH. The manifest must be "
            "emitted in the repo's formatted style or every regeneration shows "
            "as a spurious whole-file diff."
        )
    try:
        proc = subprocess.run(  # noqa: S603 # nosec B603 - fixed argv, resolved path, no shell
            [ruff, "format", "--quiet", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise RuntimeError(
            f"cannot format {path}: 'ruff' is not runnable ({exc}). The manifest "
            "must be emitted in the repo's formatted style or every regeneration "
            "shows as a spurious whole-file diff."
        ) from exc
    if proc.returncode != 0:
        raise RuntimeError(
            f"'ruff format' failed on {path} (exit {proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )


def _lit(value: str | None) -> str:
    # json.dumps gives the double-quoted, correctly-escaped form the formatter emits. A
    # blanket `repr(...).replace("'", '"')` would corrupt any value containing an
    # apostrophe, so quote per-value instead of per-line.
    return "None" if value is None else json.dumps(value)


def _rows(ops: list[dict[str, str | None]]) -> str:
    """One dict per line, matching the formatter, so a no-change regeneration is a no-op."""
    return "".join(
        f'    {{"tool": {_lit(op["tool"])}, "action": {_lit(op["action"])}, '
        f'"name": {_lit(op["name"])}}},\n'
        for op in ops
    )


def _table(name: str, what: str, ops: list[dict[str, str | None]]) -> str:
    return (
        f'"""The arbora verbose 1:1 tool surface: {what}.\n\n'
        "One entry per action over the API gateway action core (see "
        "``_arbora_action_manifest``).\n"
        'Generated by scripts/gen_arbora_manifest.py; do not edit by hand."""\n\n'
        "from arbora.mcp_server.backing._arbora_action_type import ArboraAction\n\n"
        f"{name}: tuple[ArboraAction, ...] = (\n{_rows(ops)})\n"
    )


def _is_engine(op: dict[str, str | None]) -> bool:
    return str(op["tool"]).startswith("engine_")


#: The most actions one engine part module holds, so no module nears the size bound.
_ENGINE_PART_MAX = 120


def _engine_parts(
    ops: list[dict[str, str | None]],
) -> list[list[dict[str, str | None]]]:
    """Group the engine actions by service (``engine_<domain>``) into bounded parts.

    A service is never split across parts; services are packed in name order.
    """
    by_service: dict[str, list[dict[str, str | None]]] = {}
    for op in ops:
        by_service.setdefault(str(op["tool"]), []).append(op)
    parts: list[list[dict[str, str | None]]] = [[]]
    for service in sorted(by_service):
        rows = by_service[service]
        if parts[-1] and len(parts[-1]) + len(rows) > _ENGINE_PART_MAX:
            parts.append([])
        parts[-1].extend(rows)
    return parts


def _engine_index(names: list[str]) -> str:
    """The one public index the manifest module imports; it only joins the parts."""
    imports = "".join(
        f"from arbora.mcp_server.backing.{name} import ENGINE_PART_{number}\n"
        for number, name in enumerate(names, 1)
    )
    joined = ", ".join(f"*ENGINE_PART_{number}" for number in range(1, len(names) + 1))
    return (
        '"""The arbora verbose 1:1 tool surface: the ``engine_<domain>`` tools.\n\n'
        "The entries live in one data module per group of services and are joined here;\n"
        "this index is the one public name (``ENGINE_ACTIONS``). Generated by\n"
        'scripts/gen_arbora_manifest.py; do not edit by hand."""\n\n'
        f"{imports}"
        "from arbora.mcp_server.backing._arbora_action_type import ArboraAction\n\n"
        f"ENGINE_ACTIONS: tuple[ArboraAction, ...] = ({joined},)\n"
    )


def _write_tables(backing: Path, ops: list[dict[str, str | None]]) -> None:
    """Write the engine part modules, their index, and the surface table."""
    tables: dict[str, str] = {}
    names: list[str] = []
    for number, part in enumerate(
        _engine_parts([op for op in ops if _is_engine(op)]), 1
    ):
        name = f"_arbora_action_engine_part{number}"
        names.append(name)
        services = sorted({str(op["tool"]) for op in part})
        tables[f"{name}.py"] = _table(
            f"ENGINE_PART_{number}",
            f"the ``engine_<domain>`` tools {services[0]} to {services[-1]}",
            part,
        )
    tables["_arbora_action_engine.py"] = _engine_index(names)
    tables["_arbora_action_surface.py"] = _table(
        "SURFACE_ACTIONS",
        "every tool that is not an ``engine_<domain>`` tool",
        [op for op in ops if not _is_engine(op)],
    )
    for stale in backing.glob("_arbora_action_engine_part*.py"):
        if stale.name not in tables:
            stale.unlink()
    for filename, text in tables.items():
        (backing / filename).write_text(text)
        _format_in_place(backing / filename)


def main() -> None:
    """Write the action table modules; the manifest module joins them."""
    backing = (
        Path(__file__).resolve().parent.parent / "arbora" / "mcp_server" / "backing"
    )
    ops = build_manifest()
    _write_tables(backing, ops)
    print(
        f"Wrote {len(ops)} verbose ops across "
        f"{len({o['tool'] for o in ops})} tools -> {backing}"
    )


if __name__ == "__main__":
    main()
