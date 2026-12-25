"""The digests that arbora and the engine compute of a captured pack's entries."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

__all__ = ["catalog_content_digest", "entry_digests", "live_tool_fingerprints"]


def catalog_content_digest(pack: Any) -> str:
    """Digest of every served entry (tools, prompts, resources, templates)."""

    entries = sorted(
        (entry.model_dump(mode="json") for entry in pack.archive.entries),
        key=lambda entry: entry["uri"],
    )
    encoded = json.dumps(
        entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def entry_digests(entries: Iterable[Any]) -> dict[str, str]:
    """The engine's own digest of each entry, by its address."""
    from medulla.connector_pack import _entry_digest

    return {str(entry.uri): _entry_digest(entry).hex() for entry in entries}


def live_tool_fingerprints(entries: Iterable[Any]) -> dict[str, str]:
    """One fingerprint for each tool that a pack serves, by its address."""
    from medulla.generated.connector_pack import PackEntryKind

    return entry_digests(
        entry for entry in entries if getattr(entry, "kind", None) == PackEntryKind.TOOL
    )
