"""The one accessor of the process environment (ARBORA-HOST-R010.2).

Every environment read in ``arbora/`` goes through :func:`read_env`, :func:`read_text`
or :func:`read_reference`, and every environment write through :func:`write_env` or
:func:`unset_env`. This module is the only place of the package that touches
``os.environ``; ``tests/architecture/test_environment_reads_declared.py`` fails on any
other raw read. A read of a name the manifest does not declare refuses
``ENV_UNDECLARED_READ`` before it reads (``arbora.core.environment_manifest`` holds the
declarations, the census and the startup validation).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping
from functools import cache
from typing import TYPE_CHECKING, Any

from scion_sdk.utilities import to_boolean

if TYPE_CHECKING:
    from arbora.core.environment_manifest import EnvironmentDeclaration

__all__ = [
    "ENV_REFERENCE_FAMILY",
    "ProcessEnvironment",
    "copy_environment",
    "default_env",
    "environment_names",
    "environment_view",
    "inherited_environment",
    "process_environment",
    "project_environment",
    "read_env",
    "read_reference",
    "read_text",
    "read_tool_family_toggle",
    "template_covers",
    "unset_env",
    "write_env",
]

#: The declaration name of the ``env://NAME`` secret-reference family.
ENV_REFERENCE_FAMILY = "env://*"
_UNSET: Any = object()
_REFERENCE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_WRITE_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
_SLOT = re.compile(r"\{([A-Z]+)\}")
#: The shape of a registered platform id.
_FAMILY = re.compile(r"[A-Z][A-Z0-9_]*")


def _refuse(code: str, name: str) -> Exception:
    from arbora.core.environment_manifest import EnvironmentRefusal

    return EnvironmentRefusal(code, [name])


def _template(name: str) -> tuple[re.Pattern[str], str]:
    """The pattern and slot name of a declared name with one ``{SLOT}``."""
    parts = _SLOT.split(name)
    body = "".join(
        re.escape(p) if i % 2 == 0 else "([A-Z][A-Z0-9_]*)" for i, p in enumerate(parts)
    )
    return re.compile(f"^{body}$"), parts[1]


def template_covers(template: str, name: str) -> bool:
    """Whether ``name`` is one the ``{SLOT}`` declaration ``template`` enumerates."""
    pattern, slot = _template(template)
    match = pattern.match(name)
    if match is None:
        return False
    return _slot_value(slot, match.group(1))


@cache
def _index() -> tuple[dict[str, EnvironmentDeclaration], tuple[Any, ...]]:
    from arbora.core.environment_manifest import arbora_declarations

    exact: dict[str, EnvironmentDeclaration] = {}
    templates: list[tuple[re.Pattern[str], str, EnvironmentDeclaration]] = []
    for item in arbora_declarations():
        if "{" in item.name:
            templates.append((*_template(item.name), item))
        else:
            exact[item.name] = item
    return exact, tuple(templates)


@cache
def _installed_backends() -> frozenset[str]:
    """The ids of the messaging backends installed as entry points, upper-cased.

    Discovered once per process: an install does not change while a process
    runs (the registry's own discovery is one-time too), so every repeated
    ``{PLATFORM}`` family read reuses this set instead of rescanning every
    installed distribution (ARBORA-HOST-R010.2).
    """
    import importlib.metadata

    return frozenset(
        point.name.upper()
        for point in importlib.metadata.entry_points(group="arbora.messaging")
        if _FAMILY.fullmatch(point.name.upper())
    )


def _platforms() -> frozenset[str]:
    """The platform families: the capability matrix and the installed backends."""
    from arbora.core.messaging_capabilities import CAPABILITY_MATRIX

    return frozenset(key.upper() for key in CAPABILITY_MATRIX) | _installed_backends()


#: The environment prefixes the admitted connectors' dashboard cards name. Composition
#: binds the source (:func:`bind_connector_prefixes`); until then none is enumerated.
_connector_prefixes: Callable[[], Iterable[str]] = tuple


def bind_connector_prefixes(source: Callable[[], Iterable[str]]) -> None:
    """Set where the ``{CONNECTOR}`` slot reads the admitted connectors' prefixes."""
    global _connector_prefixes
    _connector_prefixes = source


def _slot_value(slot: str, value: str) -> bool:
    """Whether ``value`` is one the slot enumerates.

    ``PLATFORM`` is an installed messaging platform. ``CONNECTOR`` is an environment
    prefix that an admitted connector's declared dashboard card names
    (ARBORA-FLEET-R122): a prefix nobody declared is refused, and no connector name
    is held here.
    """
    enumerators: dict[str, Callable[[], bool]] = {
        "PLATFORM": lambda: value in _platforms(),
        "CONNECTOR": lambda: value in set(_connector_prefixes()),
    }
    check = enumerators.get(slot)
    return check is not None and check()


def _declaration(name: str) -> EnvironmentDeclaration:
    exact, templates = _index()
    found = exact.get(name)
    if found is not None:
        return found
    for pattern, slot, template in templates:
        match = pattern.match(name)
        if match and _slot_value(slot, match.group(1)):
            return template
    raise _refuse("ENV_UNDECLARED_READ", name)


def _typed(kind: str, raw: str) -> Any:
    if kind == "bool":
        return to_boolean(raw)
    if kind == "int":
        return int(raw)
    if kind == "float":
        return float(raw)
    return raw


def read_env(name: str, fallback: Any = _UNSET) -> Any:
    """The typed value of one declared name now, or its declared default.

    An unset or empty variable, and a value its declared type rejects, give the default.
    ``fallback`` replaces the default for a caller whose default is computed at the call
    (a host name, a path under the caller's home); the declaration then holds ``None``.
    An undeclared name refuses ``ENV_UNDECLARED_READ`` before any read.
    """
    declaration = _declaration(name)
    kind = declaration.type
    try:
        default = (
            _typed(kind, declaration.default)
            if fallback is _UNSET and declaration.default is not None
            else (None if fallback is _UNSET else fallback)
        )
        raw = os.environ.get(name)
        return default if raw is None or raw == "" else _typed(kind, raw)
    except (TypeError, ValueError):
        return default


def read_tool_family_toggle(name: str, families: Iterable[str]) -> bool:
    """The deployment toggle ``<FAMILY>TOOL`` of one tool family, on unless set false.

    ``families`` are the ``register_<family>_tools`` tags of the tools module being
    built; the toggle of any other family refuses ``ENV_UNDECLARED_READ`` before any read.
    """
    if name not in {f"{tag.upper()}TOOL" for tag in families}:
        raise _refuse("ENV_UNDECLARED_READ", name)
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return True
    try:
        return bool(to_boolean(raw))
    except (TypeError, ValueError):
        return True


def read_text(name: str) -> str | None:
    """The raw text of one declared name, or ``None`` when it is unset."""
    _declaration(name)
    return os.environ.get(name)


def read_reference(name: str, default: str | None = "") -> str | None:
    """The text of the variable an operator's ``env://NAME`` reference names.

    The family is declared once as :data:`ENV_REFERENCE_FAMILY`; the name comes from
    operator configuration, never from code, and must be a plain identifier. An unset
    or empty variable gives ``default``.
    """
    if not _REFERENCE_NAME.match(name):
        raise _refuse("ENV_UNDECLARED_READ", ENV_REFERENCE_FAMILY)
    raw = os.environ.get(name)
    return default if raw is None or raw == "" else raw


def inherited_environment() -> dict[str, str]:
    """A copy of the process environment, for a child process that inherits it."""
    return dict(os.environ)


def environment_names() -> frozenset[str]:
    """The names, never the values, present in the process environment now."""
    return frozenset(os.environ)


def _writable(name: str) -> None:
    if not _WRITE_NAME.match(name):
        raise _refuse("ENV_UNDECLARED_WRITE", name)


def write_env(name: str, value: str) -> None:
    """Project one configuration key into the process environment."""
    _writable(name)
    os.environ[name] = value


def project_environment(values: Mapping[str, str]) -> None:
    """Project every key of ``values`` into the process environment."""
    for name, value in values.items():
        write_env(name, value)


def default_env(name: str, value: str) -> None:
    """Project ``value`` into the process environment unless ``name`` is already set."""
    if name not in os.environ:
        write_env(name, value)


def unset_env(name: str) -> None:
    """Remove one configuration key from the process environment."""
    _writable(name)
    os.environ.pop(name, None)


class ProcessEnvironment(MutableMapping[str, str]):
    """The live process environment as a mapping that reads declared names only.

    A read of an undeclared name refuses ``ENV_UNDECLARED_READ`` (it is not a missing
    key); a write projects the key through :func:`write_env`. Callers that need a copy
    use :func:`copy_environment`.
    """

    def __getitem__(self, key: str) -> str:
        value = read_text(key)
        if value is None:
            raise KeyError(key)
        return value

    def __setitem__(self, key: str, value: str) -> None:
        write_env(key, value)

    def __delitem__(self, key: str) -> None:
        if key not in environment_names():
            raise KeyError(key)
        unset_env(key)

    def __iter__(self) -> Iterator[str]:
        return iter(sorted(environment_names()))

    def __len__(self) -> int:
        return len(environment_names())


def process_environment() -> ProcessEnvironment:
    """The live view of the process environment; each call is a view, not a copy."""
    return ProcessEnvironment()


def copy_environment(source: Mapping[str, str]) -> dict[str, str]:
    """A plain copy of ``source``; the process view copies without per-name checks."""
    if isinstance(source, ProcessEnvironment):
        return inherited_environment()
    return dict(source)


def environment_view(source: Mapping[str, str] | None = None) -> Mapping[str, str]:
    """``source``, or a copy of the process environment when it is ``None``."""
    return inherited_environment() if source is None else source
