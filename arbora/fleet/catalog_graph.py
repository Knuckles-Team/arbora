"""What the fleet reads out of a pack, and how it writes facts as N-Triples.

The engine derives the catalog of a connector from its pack (ARBORA-FLEET-R041.17). Arbora
only names what that catalog cannot hold.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from scion_sdk.ontology_namespaces import CORE_NAMESPACE

KG = CORE_NAMESPACE
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RESOURCES_URI = "connector://resources"
#: The name of a class, or its own IRI.
_CLASS = re.compile(r"https?://|urn:|[A-Z][A-Za-z0-9]*$")

Triple = tuple[str, str, str | tuple[str]]
"""``(subject, predicate, object)``; an IRI object is a str, a literal a 1-tuple."""


def _body(pack: Any, entry: Any) -> bytes:
    section = entry.body
    if isinstance(section, bytes | bytearray):
        return bytes(section)
    data = pack.archive.data
    return bytes(data[section.offset : section.offset + section.length])


def _json(body: bytes) -> Mapping[str, Any]:
    try:
        value = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return value if isinstance(value, Mapping) else {}


def _kind(entry: Any) -> str:
    kind = getattr(entry, "kind", "")
    return str(getattr(kind, "value", kind))


def _names_a_class(source: Mapping[str, Any], mappings: Any) -> bool:
    """Whether the records of ``source`` land as one class; the mapping counts first."""
    record_type = str(source.get("record_type") or "")
    mapping = mappings.get(record_type) if isinstance(mappings, Mapping) else None
    named = mapping.get("ontology_class") if isinstance(mapping, Mapping) else None
    return bool(_CLASS.match(str(named or record_type)))


def _data_sources(
    declaration: Mapping[str, Any],
) -> list[tuple[Mapping[str, Any], bool]]:
    """Each declared source with an id, and whether it names a class."""
    mappings = declaration.get("schema_mappings")
    return [
        (source, _names_a_class(source, mappings))
        for source in declaration.get("sources") or ()
        if isinstance(source, Mapping) and source.get("source_id")
    ]


def _mapped_fields(declaration: Mapping[str, Any], source: Mapping[str, Any]) -> Any:
    """The field mapping of the record type ``source`` returns."""
    mappings = declaration.get("schema_mappings") or {}
    mapping = mappings.get(str(source.get("record_type") or ""))
    return mapping.get("fields") if isinstance(mapping, Mapping) else None


def catalog_gaps(pack: Any) -> dict[str, Any]:
    """What the catalog cannot hold, named for the onboarding result.

    ``unmapped_fields`` names the fields of each source that have no ontology
    property. ``sources_without_class`` names each source that is no data resource,
    because it declares no single class for its records.
    """
    declaration = _declaration(pack)
    unmapped: dict[str, list[str]] = {}
    classless: list[str] = []
    for source, has_class in _data_sources(declaration):
        sid = str(source["source_id"])
        if not has_class:
            classless.append(sid)
            continue
        fields = _mapped_fields(declaration, source)
        if names := _unmapped(fields):
            unmapped[sid] = names
    gaps = {"unmapped_fields": unmapped, "sources_without_class": classless}
    return {key: value for key, value in gaps.items() if value}


def _unmapped(fields: Any) -> list[str]:
    """The fields of one mapping that name no ontology property, sorted."""
    if not isinstance(fields, Mapping):
        return []
    return sorted(str(n) for n, value in fields.items() if not _is_mapped(value))


#: What an IRI never holds: with one of these it could end its place in a triple.
_NOT_IN_AN_IRI = re.compile(r"[\x00-\x20\x7f-\x9f<>\"{}|^`\\]")


def is_iri(text: str) -> bool:
    """Whether the text can stand as an IRI in N-Triples and in a query."""
    return bool(text) and not _NOT_IN_AN_IRI.search(text)


def _iri(text: str) -> str:
    if not is_iri(text):
        raise ValueError(f"not an IRI: {text[:200]!r}")
    return f"<{text}>"


def _term(value: str | tuple[str]) -> str:
    if isinstance(value, tuple):
        text = value[0]
        escaped = (
            text.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
        )
        return f'"{escaped}"'
    return _iri(value)


def to_ntriples(triples: Iterable[Triple]) -> str:
    """N-Triples for ``triples``, each line once."""
    lines = dict.fromkeys(f"{_iri(s)} {_iri(p)} {_term(o)} ." for s, p, o in triples)
    return "\n".join(lines) + "\n"


def _declaration(pack: Any) -> Mapping[str, Any]:
    for entry in pack.archive.entries:
        if str(getattr(entry, "uri", "")) == RESOURCES_URI:
            return _json(_body(pack, entry))
    return {}


#: The name of an ontology property, or its own IRI.
_PROPERTY = re.compile(r"https?://|urn:|[A-Za-z][A-Za-z0-9_]*$")


def _is_mapped(value: Any) -> bool:
    """Whether a field mapping names an ontology property."""
    if isinstance(value, Mapping):
        names = (value.get(k) for k in ("property", "predicate", "ontology_property"))
        value = next(filter(None, names), None)
    return isinstance(value, str) and bool(_PROPERTY.match(value))
